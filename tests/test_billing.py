"""Billing: per-product metering and the $1 minimum charge."""
from __future__ import annotations

import pytest

from shopscan import billing


def test_unit_price_is_exact(settings):
    price_cents, granted = billing.price_for_credits(settings, 200)
    assert price_cents == 100          # $1.00 for 200 products
    assert granted == 200
    assert price_cents / 100 / granted == pytest.approx(settings.price_per_product)


def test_minimum_charge_is_one_dollar(settings):
    """Anything below $1 is raised to exactly $1."""
    for requested in (1, 2, 5, 10, 50, 199):
        price_cents, granted = billing.price_for_credits(settings, requested)
        assert price_cents >= 100, f"{requested} credits charged ${price_cents/100}"
        assert granted >= 200, "the $1 floor must buy at least the floor's worth of credits"


def test_minimum_charge_never_charges_less(settings):
    for requested in range(1, 400):
        price_cents, _ = billing.price_for_credits(settings, requested)
        assert price_cents >= 100


def test_larger_orders_price_linearly(settings):
    price_cents, granted = billing.price_for_credits(settings, 1000)
    assert price_cents == 500          # $5.00
    assert granted == 1000


def test_plans_respect_the_floor(settings):
    plans = billing.build_plans(settings)
    assert plans
    for plan in plans:
        assert plan.price_cents >= 100
    starter = next(p for p in plans if p.credits == 200)
    assert starter.price_cents == 100


def test_credits_must_be_positive(settings):
    with pytest.raises(ValueError):
        billing.price_for_credits(settings, 0)


async def test_key_issue_and_authenticate(db, settings):
    raw, key_id = await billing.issue_key(db, email="a@b.c", initial_credits=10)
    assert raw.startswith("sk_sc_")
    record = await billing.authenticate(db, raw)
    assert record is not None
    assert record["id"] == key_id
    assert record["balance"] == 10


async def test_authenticate_rejects_unknown_key(db):
    assert await billing.authenticate(db, "sk_sc_nope") is None


async def test_consume_debits_and_reports_balance(db):
    _, key_id = await billing.issue_key(db, initial_credits=5)
    ok, balance = await billing.consume_credits(db, key_id, 3)
    assert ok is True
    assert balance == 2
    ok, balance = await billing.consume_credits(db, key_id, 10)
    assert ok is False
    assert balance == 2
    # A failed debit must not have moved the balance.
    row = await db.fetchone("SELECT balance FROM api_keys WHERE id=?", (key_id,))
    assert row["balance"] == 2


async def test_add_credits_and_lifetime_counters(db):
    _, key_id = await billing.issue_key(db, initial_credits=0)
    await billing.add_credits(db, key_id, 100, reason="purchase")
    row = await db.fetchone("SELECT balance FROM api_keys WHERE id=?", (key_id,))
    assert row["balance"] == 100


async def test_dev_purchase_settles_immediately(db, settings):
    _, key_id = await billing.issue_key(db, initial_credits=0)
    purchase = await billing.create_purchase(db, key_id, 200, settings)
    assert purchase["status"] == "paid"
    assert purchase["amount_cents"] == 100
    row = await db.fetchone("SELECT balance FROM api_keys WHERE id=?", (key_id,))
    assert row["balance"] == 200


async def test_settle_purchase_is_idempotent(db, settings):
    _, key_id = await billing.issue_key(db, initial_credits=0)
    purchase = await billing.create_purchase(db, key_id, 200, settings)
    assert await billing.settle_purchase(db, purchase["id"], "evt_1") is True
    assert await billing.settle_purchase(db, purchase["id"], "evt_1") is True
    row = await db.fetchone("SELECT balance FROM api_keys WHERE id=?", (key_id,))
    assert row["balance"] == 200, "a replayed webhook must not double-credit"
