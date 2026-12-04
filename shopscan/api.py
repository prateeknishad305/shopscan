"""FastAPI application exposing the ShopScan catalogue.

Public surface
--------------
``GET  /v1/products``        search + filter the catalogue (metered)
``GET  /v1/products/{id}``   one product (metered)
``GET  /v1/stores``          the scanned storefront registry
``GET  /v1/stores/{domain}`` one storefront and its catalogue
``GET  /v1/categories``      global taxonomy with live counts
``GET  /v1/collections``     per-store collections
``GET  /v1/account``         key identity and credit balance
``GET  /v1/pricing``         credit packs
``POST /v1/billing/checkout``start a purchase
``POST /v1/billing/webhook`` Stripe settlement callback

Admin surface (guarded by ``SHOPSCAN_ADMIN_TOKEN``)
``POST /admin/discover``     grow the store registry
``POST /admin/scan``         run a scan over the registry
``GET  /admin/scans``        scan run history

Metering: every product returned debits one credit from the caller's key.
"""
from __future__ import annotations

import json
import os
import time
from typing import Any, Dict, List, Optional

from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from . import bands, billing, taxonomy
from .config import Settings, get_settings
from .db import Database, json_dumps
from .http import Fetcher
from .models import (Account, Category, KeyCreated, Plan, Product,
                     ProductListResponse, Purchase, Store)

app = FastAPI(
    title="ShopScan API",
    version="1.0.0",
    description=(
        "Catalogue API for Shopify storefronts. "
        "Pay per product served - $0.005 each, $1.00 minimum purchase."
    ),
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

_db: Optional[Database] = None
_settings: Optional[Settings] = None


def db() -> Database:
    if _db is None:
        raise HTTPException(status_code=503, detail="database not initialised")
    return _db


def settings() -> Settings:
    return _settings or get_settings()


@app.on_event("startup")
async def _startup() -> None:
    global _db, _settings
    _settings = get_settings()
    os.makedirs(os.path.dirname(os.path.abspath(_settings.db_path)) or ".", exist_ok=True)
    _db = Database(_settings.db_path)
    await _db.connect()


@app.on_event("shutdown")
async def _shutdown() -> None:
    if _db is not None:
        await _db.close()


# --------------------------------------------------------------------------
# auth
# --------------------------------------------------------------------------

async def require_key(
    authorization: Optional[str] = Header(default=None),
    x_api_key: Optional[str] = Header(default=None),
) -> Dict:
    raw = None
    if authorization and authorization.lower().startswith("bearer "):
        raw = authorization.split(" ", 1)[1].strip()
    elif x_api_key:
        raw = x_api_key.strip()
    if not raw:
        raise HTTPException(status_code=401, detail="missing API key",
                            headers={"WWW-Authenticate": "Bearer"})
    record = await billing.authenticate(db(), raw)
    if record is None:
        raise HTTPException(status_code=401, detail="invalid API key",
                            headers={"WWW-Authenticate": "Bearer"})
    return record


async def require_admin(
    authorization: Optional[str] = Header(default=None),
    x_admin_token: Optional[str] = Header(default=None),
) -> None:
    expected = settings().admin_token
    if not expected:
        raise HTTPException(status_code=403, detail="admin token not configured")
    provided = x_admin_token or (authorization or "").replace("Bearer ", "").strip()
    if provided != expected:
        raise HTTPException(status_code=403, detail="invalid admin token")


# --------------------------------------------------------------------------
# helpers
# --------------------------------------------------------------------------

def _loads(value: Optional[str], fallback):
    if not value:
        return fallback
    try:
        return json.loads(value)
    except (ValueError, TypeError):
        return fallback


def _row_to_product(row, include_variants: bool = True) -> Dict:
    return {
        "id": row["id"],
        "store": row["domain"],
        "shopify_id": row["shopify_id"],
        "handle": row["handle"],
        "title": row["title"],
        "description": row["description"],
        "vendor": row["vendor"],
        "product_type": row["product_type"],
        "tags": _loads(row["tags_json"], []),
        "category": row["global_category"] or "uncategorized",
        "price_min": row["price_min"],
        "price_max": row["price_max"],
        "compare_at_min": row["compare_at_min"],
        "compare_at_max": row["compare_at_max"],
        "currency": row["currency"],
        "available": bool(row["available"]),
        "variant_count": row["variant_count"] or 0,
        "image": row["image"],
        "images": _loads(row["images_json"], []),
        "options": _loads(row["options_json"], []),
        "variants": _loads(row["variants_json"], []) if include_variants else [],
        "product_url": row["product_url"],
        "published_at": row["published_at"],
        "created_at": row["created_at_src"],
    }


def _build_query(
    *,
    q: Optional[str],
    category: Optional[str],
    parent_category: Optional[str],
    store: Optional[str],
    vendor: Optional[str],
    currency: Optional[str],
    tag: Optional[str],
    min_price: Optional[float],
    max_price: Optional[float],
    available: Optional[bool],
    sort: str,
    price_set: Optional[str] = None,
) -> tuple:
    """Build the WHERE fragment, its parameters and the ORDER BY clause.

    Full-text search is applied through FTS5.  The ranked derived table is
    kept separate from the filter so the same MATCH expression can serve
    both the count query and the paged select without the two disagreeing.
    """
    where: List[str] = []
    params: List[Any] = []
    order = "p.id ASC"

    if category:
        where.append("p.global_category = ?")
        params.append(category)
    if parent_category:
        children = taxonomy.CATEGORY_TREE.get(parent_category, ("", []))[1]
        placeholders = ",".join("?" for _ in children)
        where.append(f"p.global_category IN ({placeholders})")
        params.extend(children)
    if store:
        where.append("s.domain = ?")
        params.append(store.lower())
    if vendor:
        where.append("p.vendor = ?")
        params.append(vendor)
    if currency:
        where.append("p.currency = ?")
        params.append(currency.upper())
    if tag:
        where.append("p.tags_json LIKE ?")
        params.append(f'%"{tag}"%')
    if price_set:
        band = bands.resolve(price_set)
        fragment, band_params = bands.sql_filter(band)
        where.append(fragment)
        params.extend(band_params)
    if min_price is not None:
        where.append("p.price_max >= ?")
        params.append(int(round(min_price * 100)))
    if max_price is not None:
        where.append("p.price_min <= ?")
        params.append(int(round(max_price * 100)))
    if available is not None:
        where.append("p.available = ?")
        params.append(1 if available else 0)

    if sort == "price_asc":
        order = "p.price_min IS NULL, p.price_min ASC, p.id ASC"
    elif sort == "price_desc":
        order = "p.price_min IS NULL, p.price_min DESC, p.id ASC"
    elif sort == "newest":
        order = "p.published_at DESC, p.id DESC"
    elif sort == "title":
        order = "p.title ASC, p.id ASC"

    sql_where = (" WHERE " + " AND ".join(where)) if where else ""
    match = _fts_query(q) if q else None
    return sql_where, params, order, match


def _fts_query(raw: str) -> str:
    """Turn free text into a safe FTS5 MATCH expression."""
    tokens = [t for t in raw.replace('"', " ").split() if t]
    if not tokens:
        return '""'
    parts = []
    for token in tokens:
        cleaned = "".join(ch for ch in token if ch.isalnum() or ch in "-_")
        if not cleaned:
            continue
        parts.append(f'"{cleaned}"*')
    return " AND ".join(parts) if parts else '""'


# --------------------------------------------------------------------------
# catalogue endpoints
# --------------------------------------------------------------------------

@app.get("/", tags=["meta"])
async def root() -> Dict:
    return {
        "service": "ShopScan API",
        "version": "1.0.0",
        "pricing": "pay per product - $0.005 each, $1.00 minimum purchase",
        "endpoints": [
            "GET /v1/products",
            "GET /v1/products/{id}",
            "GET /v1/stores",
            "GET /v1/stores/{domain}",
            "GET /v1/categories",
            "GET /v1/collections",
            "GET /v1/account",
            "GET /v1/pricing",
            "POST /v1/billing/checkout",
        ],
        "docs": "/docs",
    }


@app.get("/health", tags=["meta"])
async def health() -> Dict:
    counts = await db().counts()
    counts["stores_with_catalogue"] = int(await db().scalar(
        "SELECT COUNT(*) FROM stores WHERE has_catalogue=1") or 0)
    return {"status": "ok", "counts": counts}


@app.get("/v1/products", response_model=ProductListResponse, tags=["catalogue"])
async def list_products(
    q: Optional[str] = Query(None, description="Full-text search over title, vendor, type, tags"),
    category: Optional[str] = Query(None, description="Leaf category slug, e.g. 'sneakers'"),
    parent_category: Optional[str] = Query(None, description="Top-level category, e.g. 'footwear'"),
    store: Optional[str] = Query(None, description="Storefront domain"),
    vendor: Optional[str] = Query(None),
    currency: Optional[str] = Query(None),
    tag: Optional[str] = Query(None),
    min_price: Optional[float] = Query(None, description="Price floor in major currency units"),
    max_price: Optional[float] = Query(None, description="Price ceiling in major currency units"),
    price_set: Optional[str] = Query(None, description="Named price band, e.g. '0.10-5.00'"),
    available: Optional[bool] = Query(None),
    sort: str = Query("relevance", pattern="^(relevance|price_asc|price_desc|newest|title)$"),
    limit: int = Query(20, ge=1, le=100),
    offset: int = Query(0, ge=0),
    include_variants: bool = Query(True),
    key: Dict = Depends(require_key),
) -> ProductListResponse:
    started = time.time()
    try:
        sql_where, params, order, match = _build_query(
            q=q, category=category, parent_category=parent_category, store=store,
            vendor=vendor, currency=currency, tag=tag, min_price=min_price,
            max_price=max_price, available=available, sort=sort, price_set=price_set,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail={
            "error": "invalid_price_set",
            "message": str(exc),
            "available": [b.slug for b in bands.BANDS],
        })

    if match:
        # Count via the same MATCH filter the page query uses.
        count_sql = (
            "SELECT COUNT(*) FROM products p JOIN stores s ON s.id = p.store_id "
            "WHERE p.id IN (SELECT rowid FROM products_fts WHERE products_fts MATCH ?)"
            + (" AND " + sql_where[7:] if sql_where else "")
        )
        count_params = [match, *params]
        select_sql = (
            "SELECT p.*, s.domain FROM (SELECT rowid AS rid, rank AS rnk FROM products_fts "
            "WHERE products_fts MATCH ?) f "
            "JOIN products p ON p.id = f.rid JOIN stores s ON s.id = p.store_id"
            + sql_where
            + " ORDER BY " + ("f.rnk" if sort == "relevance" else order)
            + " LIMIT ? OFFSET ?"
        )
        select_params = [match, *params, limit, offset]
    else:
        count_sql = f"SELECT COUNT(*) FROM products p JOIN stores s ON s.id=p.store_id{sql_where}"
        count_params = params
        select_sql = (
            "SELECT p.*, s.domain FROM products p JOIN stores s ON s.id = p.store_id"
            + sql_where + " ORDER BY " + order + " LIMIT ? OFFSET ?"
        )
        select_params = [*params, limit, offset]

    total = int(await db().scalar(count_sql, count_params) or 0)
    rows = await db().fetchall(select_sql, select_params)

    products = [_row_to_product(r, include_variants) for r in rows]
    used = len(products)
    balance = None
    if used:
        ok, balance = await billing.consume_credits(db(), int(key["id"]), used)
        if not ok:
            raise HTTPException(
                status_code=402,
                detail={
                    "error": "insufficient_credits",
                    "balance": balance,
                    "required": used,
                    "message": "Buy more product credits to continue.",
                    "minimum_charge_usd": settings().min_charge,
                    "purchase": "POST /v1/billing/checkout",
                },
            )

    note = None
    if (min_price is not None or max_price is not None or price_set) and not currency:
        note = ("Price filters are applied to nominal amounts across stores; "
                "pass `currency` to filter within a single currency.")

    return ProductListResponse(
        data=[Product(**p) for p in products],
        meta={
            "total": total,
            "returned": len(products),
            "limit": limit,
            "offset": offset,
            "credits_used": used,
            "credits_remaining": balance,
            "query_ms": int((time.time() - started) * 1000),
            "currency_note": note,
        },
    )


@app.get("/v1/products/{product_id}", response_model=Product, tags=["catalogue"])
async def get_product(product_id: int, key: Dict = Depends(require_key)) -> Product:
    row = await db().fetchone(
        "SELECT p.*, s.domain FROM products p JOIN stores s ON s.id=p.store_id WHERE p.id=?",
        (product_id,))
    if not row:
        raise HTTPException(status_code=404, detail="product not found")
    ok, balance = await billing.consume_credits(db(), int(key["id"]), 1)
    if not ok:
        raise HTTPException(status_code=402, detail={
            "error": "insufficient_credits", "balance": balance, "required": 1,
            "minimum_charge_usd": settings().min_charge,
            "purchase": "POST /v1/billing/checkout",
        })
    return Product(**_row_to_product(row))


@app.get("/v1/stores", response_model=List[Store], tags=["catalogue"])
async def list_stores(
    q: Optional[str] = Query(None),
    country: Optional[str] = Query(None),
    currency: Optional[str] = Query(None),
    with_catalogue: Optional[bool] = Query(
        True, description="Only storefronts that publish products"),
    limit: int = Query(50, ge=1, le=500),
    offset: int = Query(0, ge=0),
) -> List[Store]:
    where, params = [], []
    if q:
        where.append("(s.domain LIKE ? OR s.name LIKE ?)")
        params.extend([f"%{q.lower()}%", f"%{q}%"])
    if country:
        where.append("s.country = ?")
        params.append(country.upper())
    if currency:
        where.append("s.currency = ?")
        params.append(currency.upper())
    if with_catalogue:
        where.append("s.has_catalogue = 1")
    sql_where = (" WHERE " + " AND ".join(where)) if where else ""
    rows = await db().fetchall(
        f"""SELECT s.* FROM stores s{sql_where}
            ORDER BY s.product_count DESC, s.id ASC LIMIT ? OFFSET ?""",
        [*params, limit, offset])
    return [Store(**{
        "id": r["id"], "domain": r["domain"], "myshopify_domain": r["myshopify_domain"],
        "name": r["name"], "currency": r["currency"], "country": r["country"],
        "city": r["city"], "province": r["province"],
        "product_count": r["product_count"] or 0,
        "collection_count": r["collection_count"] or 0,
        "scan_status": r["scan_status"], "last_scan_at": r["last_scan_at"],
    }) for r in rows]


@app.get("/v1/stores/{domain}", tags=["catalogue"])
async def get_store(domain: str, limit: int = Query(25, ge=1, le=100)) -> Dict:
    row = await db().fetchone("SELECT * FROM stores WHERE domain=?", (domain.lower(),))
    if not row:
        raise HTTPException(status_code=404, detail="store not found")
    cols = await db().fetchall(
        """SELECT c.*, s.domain FROM collections c JOIN stores s ON s.id=c.store_id
           WHERE c.store_id=? ORDER BY c.products_count DESC LIMIT ?""",
        (row["id"], limit))
    return {
        "store": {
            "id": row["id"], "domain": row["domain"],
            "myshopify_domain": row["myshopify_domain"], "name": row["name"],
            "currency": row["currency"], "country": row["country"],
            "city": row["city"], "province": row["province"],
            "description": row["description"],
            "product_count": row["product_count"] or 0,
            "collection_count": row["collection_count"] or 0,
            "scan_status": row["scan_status"], "last_scan_at": row["last_scan_at"],
        },
        "collections": [
            {"handle": c["handle"], "title": c["title"],
             "products_count": c["products_count"], "category": c["global_category"],
             "url": c["url"]}
            for c in cols
        ],
    }


@app.get("/v1/categories", response_model=List[Category], tags=["catalogue"])
async def list_categories() -> List[Category]:
    rows = await db().fetchall(
        """SELECT global_category AS slug, COUNT(*) AS n, COUNT(DISTINCT store_id) AS stores
           FROM products WHERE global_category IS NOT NULL
           GROUP BY global_category ORDER BY n DESC""")
    out = []
    for r in rows:
        slug = r["slug"]
        out.append(Category(
            slug=slug,
            name=taxonomy.display_name(slug),
            product_count=r["n"],
            store_count=r["stores"] or 0,
        ))
    return out


@app.get("/v1/taxonomy", tags=["catalogue"])
async def get_taxonomy() -> Dict:
    return {"tree": taxonomy.all_categories()}


@app.get("/v1/price-sets", tags=["catalogue"])
async def list_price_sets() -> List[Dict]:
    """Named price bands with live product counts."""
    out = []
    for band in bands.BANDS:
        fragment, params = bands.sql_filter(band)
        count = int(await db().scalar(
            f"SELECT COUNT(*) FROM products p WHERE {fragment}", params) or 0)
        entry = band.as_dict()
        entry["product_count"] = count
        out.append(entry)
    return out


@app.get("/v1/collections", tags=["catalogue"])
async def list_collections(
    store: Optional[str] = Query(None),
    category: Optional[str] = Query(None),
    limit: int = Query(50, ge=1, le=500),
    offset: int = Query(0, ge=0),
) -> List[Dict]:
    where, params = [], []
    if store:
        where.append("s.domain = ?")
        params.append(store.lower())
    if category:
        where.append("c.global_category = ?")
        params.append(category)
    sql_where = (" WHERE " + " AND ".join(where)) if where else ""
    rows = await db().fetchall(
        f"""SELECT c.*, s.domain FROM collections c JOIN stores s ON s.id=c.store_id
            {sql_where} ORDER BY c.products_count DESC LIMIT ? OFFSET ?""",
        [*params, limit, offset])
    return [
        {"store": r["domain"], "handle": r["handle"], "title": r["title"],
         "products_count": r["products_count"], "category": r["global_category"],
         "url": r["url"]}
        for r in rows
    ]


# --------------------------------------------------------------------------
# account + billing
# --------------------------------------------------------------------------

@app.get("/v1/account", response_model=Account, tags=["billing"])
async def account(key: Dict = Depends(require_key)) -> Account:
    return Account(
        key_prefix=key["key_prefix"], label=key["label"], email=key["email"],
        balance=key["balance"], lifetime_products=key["lifetime_products"],
        rate_limit_per_min=key["rate_limit_per_min"], status=key["status"],
        pricing_mode=settings().billing_mode,
    )


@app.get("/v1/pricing", response_model=List[Plan], tags=["billing"])
async def pricing() -> List[Plan]:
    return [Plan(**p.as_dict()) for p in billing.build_plans(settings())]


@app.post("/v1/keys", response_model=KeyCreated, tags=["billing"])
async def create_key(
    email: Optional[str] = Query(None),
    label: Optional[str] = Query(None),
) -> KeyCreated:
    """Self-serve key issuance (dev mode).  In production this is disabled."""
    if not settings().auto_provision_keys:
        raise HTTPException(status_code=403, detail="self-serve key issuance disabled")
    raw, key_id = await billing.issue_key(
        db(), email=email, label=label,
        initial_credits=settings().free_tier_products)
    return KeyCreated(key=raw, key_prefix=raw[:12], balance=settings().free_tier_products)


@app.post("/v1/billing/checkout", response_model=Purchase, tags=["billing"])
async def checkout(
    credits: int = Query(..., ge=1, description="Number of product credits to buy"),
    key: Dict = Depends(require_key),
) -> Purchase:
    """Start a purchase.  The amount is floored at the $1 minimum charge."""
    try:
        price_cents, granted = billing.price_for_credits(settings(), credits)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    purchase = await billing.create_purchase(db(), int(key["id"]), credits, settings())
    return Purchase(
        id=purchase["id"], credits=granted, amount_cents=purchase["amount_cents"],
        amount_usd=purchase["amount_usd"], status=purchase["status"],
        checkout_url=purchase.get("checkout_url"),
    )


@app.post("/v1/billing/webhook", tags=["billing"])
async def stripe_webhook(request: Request) -> Dict:
    payload = await request.body()
    signature = request.headers.get("stripe-signature", "")
    secret = settings().stripe_webhook_secret
    if secret and not billing.verify_stripe_signature(payload, signature, secret):
        raise HTTPException(status_code=400, detail="invalid signature")
    try:
        event = json.loads(payload or b"{}")
    except ValueError:
        raise HTTPException(status_code=400, detail="invalid payload")

    kind = event.get("type")
    obj = (event.get("data") or {}).get("object") or {}
    if kind == "checkout.session.completed":
        purchase_id = (obj.get("metadata") or {}).get("purchase_id")
        if purchase_id:
            await billing.settle_purchase(db(), purchase_id, event.get("id"))
    elif kind == "payment_intent.succeeded":
        purchase_id = (obj.get("metadata") or {}).get("purchase_id")
        if purchase_id:
            await billing.settle_purchase(db(), purchase_id, event.get("id"))
    return {"received": True, "type": kind}


# --------------------------------------------------------------------------
# admin
# --------------------------------------------------------------------------

@app.post("/admin/discover", tags=["admin"])
async def admin_discover(
    target: int = Query(20000, ge=1),
    max_candidates: Optional[int] = Query(None),
    _: None = Depends(require_admin),
) -> Dict:
    from .discovery import Discovery
    fetcher = Fetcher(
        concurrency=settings().concurrency, per_host_delay=0.0,
        bulk_rate=settings().bulk_rate, light_rate=settings().light_rate,
        timeout=settings().request_timeout, bulk_timeout=settings().bulk_timeout,
        user_agent=settings().user_agent,
        proxies=settings().proxies,
    )
    async with fetcher:
        disc = Discovery(db(), fetcher, settings())
        return await disc.run(target=target, max_candidates=max_candidates)


@app.post("/admin/scan", tags=["admin"])
async def admin_scan(
    limit: int = Query(100, ge=1, le=20000),
    concurrency: Optional[int] = Query(None),
    _: None = Depends(require_admin),
) -> Dict:
    from .scanner import Scanner
    fetcher = Fetcher(
        concurrency=settings().concurrency, per_host_delay=settings().per_host_delay,
        bulk_rate=settings().bulk_rate, light_rate=settings().light_rate,
        timeout=settings().request_timeout, bulk_timeout=settings().bulk_timeout,
        user_agent=settings().user_agent,
        proxies=settings().proxies,
    )
    async with fetcher:
        scanner = Scanner(db(), fetcher, settings())
        stores = await scanner.pending_stores(limit=limit)
        return await scanner.scan_stores(stores, concurrency=concurrency)


@app.get("/admin/scans", tags=["admin"])
async def admin_scans(_: None = Depends(require_admin)) -> List[Dict]:
    rows = await db().fetchall("SELECT * FROM scan_runs ORDER BY started_at DESC LIMIT 50")
    return [dict(r) for r in rows]
