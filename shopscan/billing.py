"""Billing: pay-per-product metering, credit balances and Stripe payments.

Pricing model
--------------
The API is metered per *product served*.  A caller buys a credit pack; each
product returned by ``GET /v1/products`` debits one credit from the key's
balance.

The one hard rule: **no purchase is ever smaller than $1.00**.  A caller who
asks for fewer credits than the floor allows has the order raised to the
floor (which buys them the corresponding extra credits) - never silently
charged less, and never charged less than $1 for the credits they asked for.

When ``STRIPE_SECRET_KEY`` is not configured the service runs in
``dev`` billing mode: keys are still issued and metered, purchases settle
immediately against the local balance table, and a free allowance of
``SHOPSCAN_FREE_TIER_PRODUCTS`` products is granted.  That keeps the whole
purchase -> credit -> consume path exercisable without a Stripe account.
"""
from __future__ import annotations

import hashlib
import hmac
import os
import secrets
import time
from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple

from .db import Database, json_dumps, new_id

KEY_PREFIX = "sk_sc"
STRIPE_WEBHOOK_TOLERANCE = 300


# --------------------------------------------------------------------------
# pricing
# --------------------------------------------------------------------------

# Prices are computed in micro-cents (1 cent = 10_000 micro-cents) so that
# a sub-cent unit price such as $0.005 is exact rather than rounded away.
MICRO_PER_CENT = 10_000


@dataclass
class Plan:
    id: str
    name: str
    credits: int
    price_cents: int
    description: str

    def as_dict(self) -> Dict:
        return {
            "id": self.id,
            "name": self.name,
            "credits": self.credits,
            "price_cents": self.price_cents,
            "price_usd": round(self.price_cents / 100, 2),
            "per_product_usd": round(self.price_cents / 100 / self.credits, 6),
            "description": self.description,
        }


def unit_micro_cents(settings) -> int:
    """Unit price of one product, in micro-cents."""
    return max(1, int(round(settings.price_per_product * 1_000_000)))


def min_charge_cents(settings) -> int:
    """The $1 floor, in cents."""
    return max(100, int(round(settings.min_charge * 100)))


def build_plans(settings) -> List[Plan]:
    """Credit packs derived from the per-product unit price, floored at $1."""
    unit = unit_micro_cents(settings)
    floor_cents = min_charge_cents(settings)

    packs = [(200, "Starter"), (1_000, "Growth"), (5_000, "Scale"), (25_000, "Enterprise")]
    plans: List[Plan] = []
    for credits, name in packs:
        price_micro = unit * credits
        price_cents = max(-(-price_micro // MICRO_PER_CENT), floor_cents)
        plans.append(Plan(
            id=f"pack_{credits}",
            name=f"{name} - {credits:,} products",
            credits=credits,
            price_cents=price_cents,
            description=f"{credits:,} product fetches",
        ))
    return plans


def price_for_credits(settings, credits: int) -> Tuple[int, int]:
    """Return (price_cents, credits_granted) honouring the $1 minimum charge.

    If the requested credit count costs less than the floor, the price is
    raised to the floor and the caller receives the extra credits that the
    floor buys.  No purchase is ever smaller than the minimum charge.
    """
    if credits <= 0:
        raise ValueError("credits must be positive")
    unit = unit_micro_cents(settings)
    floor_cents = min_charge_cents(settings)

    price_cents = max(-(-(unit * credits) // MICRO_PER_CENT), floor_cents)
    granted = (price_cents * MICRO_PER_CENT) // unit
    return price_cents, granted


# --------------------------------------------------------------------------
# API keys
# --------------------------------------------------------------------------

def hash_key(raw_key: str) -> str:
    return hashlib.sha256(raw_key.encode("utf-8")).hexdigest()


def generate_key() -> str:
    return f"{KEY_PREFIX}_{secrets.token_urlsafe(32)}"


async def issue_key(db: Database, *, email: Optional[str] = None,
                    label: Optional[str] = None,
                    initial_credits: int = 0,
                    rate_limit_per_min: int = 60) -> Tuple[str, int]:
    """Create an API key.  The plaintext is returned once and never stored."""
    raw = generate_key()
    key_id = await db.execute(
        """INSERT INTO api_keys (key_hash, key_prefix, label, email, balance,
           rate_limit_per_min, status, created_at)
           VALUES (?,?,?,?,?,?,?,?)""",
        (hash_key(raw), raw[:12], label or "default", email, initial_credits,
         rate_limit_per_min, "active", time.time()),
    )
    await db.execute(
        """INSERT INTO credit_events (api_key_id, amount, reason, created_at)
           VALUES (?,?,?,?)""",
        (key_id.lastrowid, initial_credits, "initial_grant", time.time()),
    )
    return raw, key_id.lastrowid


async def authenticate(db: Database, raw_key: str) -> Optional[Dict]:
    if not raw_key:
        return None
    row = await db.fetchone(
        """SELECT * FROM api_keys WHERE key_hash=? AND status='active'""",
        (hash_key(raw_key),),
    )
    if not row:
        return None
    await db.execute("UPDATE api_keys SET last_used_at=? WHERE id=?",
                     (time.time(), row["id"]))
    return dict(row)


async def consume_credits(db: Database, key_id: int, amount: int) -> Tuple[bool, int]:
    """Debit ``amount`` credits.  Returns (success, remaining_balance)."""
    if amount <= 0:
        return True, int(await db.scalar(
            "SELECT balance FROM api_keys WHERE id=?", (key_id,)) or 0)
    row = await db.fetchone("SELECT balance FROM api_keys WHERE id=?", (key_id,))
    if not row:
        return False, 0
    balance = int(row["balance"] or 0)
    if balance < amount:
        return False, balance
    new_balance = balance - amount
    await db.execute(
        "UPDATE api_keys SET balance=?, lifetime_products=lifetime_products+? WHERE id=?",
        (new_balance, amount, key_id),
    )
    await db.execute(
        """INSERT INTO credit_events (api_key_id, amount, reason, created_at)
           VALUES (?,?,?,?)""",
        (key_id, -amount, "api_usage", time.time()),
    )
    return True, new_balance


async def add_credits(db: Database, key_id: int, amount: int,
                      reason: str = "purchase",
                      stripe_event_id: Optional[str] = None) -> None:
    await db.execute(
        "UPDATE api_keys SET balance=balance+? WHERE id=?", (amount, key_id))
    await db.execute(
        """INSERT INTO credit_events (api_key_id, amount, reason, stripe_event_id, created_at)
           VALUES (?,?,?,?,?)""",
        (key_id, amount, reason, stripe_event_id, time.time()),
    )


# --------------------------------------------------------------------------
# purchases
# --------------------------------------------------------------------------

async def create_purchase(db: Database, key_id: int, credits: int,
                          settings) -> Dict:
    """Create a purchase and return it (plus a Stripe checkout URL if live)."""
    price_cents, credits = price_for_credits(settings, credits)
    purchase_id = new_id()
    now = time.time()
    await db.execute(
        """INSERT INTO purchases (id, api_key_id, credits, amount_cents, currency,
           status, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?)""",
        (purchase_id, key_id, credits, price_cents, "usd", "pending", now, now),
    )

    purchase = {
        "id": purchase_id,
        "credits": credits,
        "amount_cents": price_cents,
        "amount_usd": round(price_cents / 100, 2),
        "status": "pending",
        "checkout_url": None,
    }

    if settings.billing_mode == "stripe" and settings.stripe_secret_key:
        import stripe
        stripe.api_key = settings.stripe_secret_key
        session = stripe.checkout.Session.create(
            mode="payment",
            line_items=[{
                "quantity": 1,
                "price_data": {
                    "currency": "usd",
                    "unit_amount": price_cents,
                    "product_data": {
                        "name": f"ShopScan — {credits:,} product fetches",
                        "description": "API credit pack for pay-per-product access",
                    },
                },
            }],
            metadata={"purchase_id": purchase_id, "api_key_id": str(key_id),
                      "credits": str(credits)},
            success_url="https://example.com/billing/success?session_id={CHECKOUT_SESSION_ID}",
            cancel_url="https://example.com/billing/cancel",
        )
        await db.execute("UPDATE purchases SET stripe_session_id=?, updated_at=? WHERE id=?",
                         (session.id, time.time(), purchase_id))
        purchase["checkout_url"] = session.url
        purchase["stripe_session_id"] = session.id
        return purchase

    # Dev mode: settle locally and grant credits immediately.
    await db.execute("UPDATE purchases SET status='paid', updated_at=? WHERE id=?",
                     (time.time(), purchase_id))
    await add_credits(db, key_id, credits, reason="purchase_dev")
    purchase["status"] = "paid"
    purchase["settled"] = True
    return purchase


async def settle_purchase(db: Database, purchase_id: str,
                          stripe_event_id: Optional[str] = None) -> bool:
    """Apply a paid purchase's credits.  Idempotent per purchase id."""
    row = await db.fetchone("SELECT * FROM purchases WHERE id=?", (purchase_id,))
    if not row:
        return False
    if row["status"] == "paid":
        return True
    await db.execute("UPDATE purchases SET status='paid', updated_at=? WHERE id=?",
                     (time.time(), purchase_id))
    await add_credits(db, int(row["api_key_id"]), int(row["credits"]),
                      reason="purchase", stripe_event_id=stripe_event_id)
    return True


def verify_stripe_signature(payload: bytes, signature: str,
                             secret: str) -> bool:
    if not secret:
        return False
    import stripe
    try:
        stripe.Webhook.construct_event(payload, signature, secret)
        return True
    except Exception:
        return False
