"""Public API: auth, metering, filtering, search and billing."""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from shopscan import api
from shopscan.db import json_dumps


@pytest.fixture
async def client(db, settings, monkeypatch):
    # The app's startup handler opens the database at SHOPSCAN_DB, which the
    # `db` fixture points at the same file, so seeded rows are visible.
    with TestClient(api.app) as c:
        monkeypatch.setattr(api, "_settings", settings, raising=False)
        assert api._db is not None
        c.store_id = await db.upsert_store({
            "domain": "www.acme.com", "name": "Acme", "currency": "USD",
            "country": "US", "product_count": 3, "collection_count": 2,
            "scan_status": "scanned", "has_catalogue": 1,
        })
        await db.upsert_collection(c.store_id, {
            "handle": "shoes", "title": "Shoes", "products_count": 2,
            "global_category": "footwear",
        })
        products = [
            {"handle": "trail-shoe", "title": "Trail Running Shoe", "vendor": "Acme",
             "product_type": "Shoes", "global_category": "sneakers", "price_min": 8900,
             "price_max": 12900, "currency": "USD", "available": 1, "variant_count": 2,
             "tags_json": json_dumps(["footwear", "trail"]),
             "variants_json": json_dumps([{"id": 1, "sku": "A1", "price": 8900}]),
             "images_json": json_dumps(["https://cdn/x.jpg"]), "options_json": "[]",
             "product_url": "https://www.acme.com/products/trail-shoe"},
            {"handle": "leather-bag", "title": "Leather Handbag", "vendor": "Acme",
             "product_type": "Bags", "global_category": "handbags", "price_min": 19900,
             "price_max": 19900, "currency": "USD", "available": 1, "variant_count": 1,
             "tags_json": json_dumps(["leather"]), "variants_json": "[]",
             "images_json": "[]", "options_json": "[]"},
            {"handle": "wool-sock", "title": "Wool Socks", "vendor": "Acme",
             "product_type": "Socks", "global_category": "socks", "price_min": 1500,
             "price_max": 1500, "currency": "EUR", "available": 0, "variant_count": 1,
             "tags_json": "[]", "variants_json": "[]", "images_json": "[]",
             "options_json": "[]"},
        ]
        for product in products:
            await db.upsert_product(c.store_id, product)
        yield c


@pytest.fixture
def key(client):
    r = client.post("/v1/keys", params={"email": "dev@example.com"})
    assert r.status_code == 200
    return r.json()["key"]


def auth(key):
    return {"Authorization": f"Bearer {key}"}


# -- auth ------------------------------------------------------------------

def test_products_requires_a_key(client):
    assert client.get("/v1/products").status_code == 401


def test_invalid_key_is_rejected(client):
    assert client.get("/v1/products",
                      headers=auth("sk_sc_wrong")).status_code == 401


def test_x_api_key_header_also_works(client, key):
    r = client.get("/v1/products", headers={"X-API-Key": key})
    assert r.status_code == 200


def test_health_needs_no_key(client):
    r = client.get("/health")
    assert r.status_code == 200
    assert r.json()["status"] == "ok"


# -- catalogue -------------------------------------------------------------

def test_lists_products(client, key):
    r = client.get("/v1/products", headers=auth(key))
    assert r.status_code == 200
    body = r.json()
    assert body["meta"]["total"] == 3
    assert len(body["data"]) == 3


def test_pagination(client, key):
    r = client.get("/v1/products", headers=auth(key), params={"limit": 2, "offset": 0})
    assert len(r.json()["data"]) == 2
    r = client.get("/v1/products", headers=auth(key), params={"limit": 2, "offset": 2})
    assert len(r.json()["data"]) == 1


def test_full_text_search(client, key):
    r = client.get("/v1/products", headers=auth(key), params={"q": "trail"})
    assert r.json()["meta"]["total"] == 1
    assert r.json()["data"][0]["handle"] == "trail-shoe"


def test_search_tolerates_punctuation(client, key):
    r = client.get("/v1/products", headers=auth(key), params={"q": "handbag!"})
    assert r.status_code == 200


def test_filter_by_category(client, key):
    r = client.get("/v1/products", headers=auth(key), params={"category": "sneakers"})
    assert r.json()["meta"]["total"] == 1


def test_filter_by_parent_category(client, key):
    r = client.get("/v1/products", headers=auth(key),
                   params={"parent_category": "footwear"})
    assert r.json()["meta"]["total"] == 1


def test_filter_by_store(client, key):
    r = client.get("/v1/products", headers=auth(key), params={"store": "www.acme.com"})
    assert r.json()["meta"]["total"] == 3


def test_filter_by_price_and_currency(client, key):
    r = client.get("/v1/products", headers=auth(key),
                   params={"min_price": 100, "max_price": 150, "currency": "USD"})
    assert r.json()["meta"]["total"] == 1
    assert r.json()["data"][0]["handle"] == "trail-shoe"


def test_filter_by_availability(client, key):
    r = client.get("/v1/products", headers=auth(key), params={"available": False})
    assert r.json()["meta"]["total"] == 1
    assert r.json()["data"][0]["handle"] == "wool-sock"


def test_filter_by_tag(client, key):
    r = client.get("/v1/products", headers=auth(key), params={"tag": "trail"})
    assert r.json()["meta"]["total"] == 1


def test_sorting_by_price(client, key):
    r = client.get("/v1/products", headers=auth(key),
                   params={"sort": "price_asc", "limit": 3})
    prices = [p["price_min"] for p in r.json()["data"]]
    assert prices == sorted(prices)


def test_get_single_product(client, key):
    r = client.get("/v1/products/1", headers=auth(key))
    assert r.status_code == 200
    assert r.json()["title"] == "Trail Running Shoe"


def test_unknown_product_is_404(client, key):
    assert client.get("/v1/products/999999", headers=auth(key)).status_code == 404


def test_variants_can_be_excluded(client, key):
    r = client.get("/v1/products", headers=auth(key),
                   params={"include_variants": False, "limit": 1})
    assert r.json()["data"][0]["variants"] == []


# -- metering --------------------------------------------------------------

def test_each_product_costs_one_credit(client, key):
    client.get("/v1/products", headers=auth(key), params={"limit": 2})
    account = client.get("/v1/account", headers=auth(key)).json()
    assert account["lifetime_products"] == 2
    assert account["balance"] == 1000 - 2


async def test_exhausted_balance_returns_402(client, db):
    """A key with no balance left is refused with a 402 and a clear remedy."""
    from shopscan import billing
    raw, key_id = await billing.issue_key(db, email="poor@example.com",
                                          initial_credits=2)
    headers = auth(raw)
    r = client.get("/v1/products", headers=headers, params={"limit": 5})
    assert r.status_code == 402
    detail = r.json()["detail"]
    assert detail["error"] == "insufficient_credits"
    assert detail["minimum_charge_usd"] == 1.0
    assert detail["purchase"] == "POST /v1/billing/checkout"


async def test_balance_is_debited_one_credit_per_product(client, db):
    from shopscan import billing
    raw, key_id = await billing.issue_key(db, initial_credits=10)
    headers = auth(raw)
    r = client.get("/v1/products", headers=headers, params={"limit": 2})
    assert r.status_code == 200
    assert r.json()["meta"]["credits_used"] == 2
    account = client.get("/v1/account", headers=headers).json()
    assert account["balance"] == 8
    assert account["lifetime_products"] == 2


# -- billing ---------------------------------------------------------------

def test_pricing_plans_respect_the_floor(client):
    plans = client.get("/v1/pricing").json()
    assert plans
    for plan in plans:
        assert plan["price_cents"] >= 100


def test_checkout_applies_the_minimum(client, key):
    r = client.post("/v1/billing/checkout", headers=auth(key), params={"credits": 1})
    assert r.status_code == 200
    body = r.json()
    assert body["amount_cents"] == 100
    assert body["amount_usd"] == 1.0
    assert body["credits"] >= 200


def test_checkout_credits_the_balance(client, key):
    before = client.get("/v1/account", headers=auth(key)).json()["balance"]
    body = client.post("/v1/billing/checkout", headers=auth(key),
                        params={"credits": 200}).json()
    after = client.get("/v1/account", headers=auth(key)).json()["balance"]
    assert after == before + body["credits"]


def test_checkout_rejects_zero_credits(client, key):
    r = client.post("/v1/billing/checkout", headers=auth(key), params={"credits": 0})
    assert r.status_code == 422


# -- catalogue metadata ----------------------------------------------------

def test_stores_endpoint(client):
    stores = client.get("/v1/stores").json()
    assert len(stores) == 1
    assert stores[0]["domain"] == "www.acme.com"


async def test_stores_endpoint_can_include_empty_stores(client, db):
    """Storefronts with no catalogue are hidden by default but reachable."""
    await db.upsert_store({"domain": "empty.example.com", "name": "Empty",
                           "has_catalogue": 0})
    assert len(client.get("/v1/stores").json()) == 1
    both = client.get("/v1/stores", params={"with_catalogue": False}).json()
    assert len(both) == 2
    assert {s["domain"] for s in both} == {"www.acme.com", "empty.example.com"}


def test_store_detail_includes_collections(client):
    r = client.get("/v1/stores/www.acme.com")
    assert r.status_code == 200
    assert len(r.json()["collections"]) == 1


def test_unknown_store_is_404(client):
    assert client.get("/v1/stores/nope.example.com").status_code == 404


def test_categories_endpoint(client):
    cats = client.get("/v1/categories").json()
    slugs = {c["slug"] for c in cats}
    assert {"sneakers", "handbags", "socks"} <= slugs


def test_taxonomy_endpoint(client):
    tree = client.get("/v1/taxonomy").json()["tree"]
    assert len(tree) >= 10


def test_collections_endpoint(client):
    cols = client.get("/v1/collections").json()
    assert cols[0]["handle"] == "shoes"


# -- admin -----------------------------------------------------------------

def test_admin_requires_token(client):
    assert client.post("/admin/scan", params={"limit": 1}).status_code == 403


def test_admin_rejects_wrong_token(client):
    r = client.post("/admin/scan", params={"limit": 1},
                    headers={"X-Admin-Token": "nope"})
    assert r.status_code == 403


# -- price sets -----------------------------------------------------------

async def test_price_sets_endpoint_lists_bands(client):
    r = client.get("/v1/price-sets")
    assert r.status_code == 200
    bands = r.json()
    slugs = {b["slug"] for b in bands}
    assert "0.10-5.00" in slugs
    for band in bands:
        assert "product_count" in band


async def test_price_set_filter_extracts_the_band(client, db, key):
    """Only products whose price range overlaps the band are returned."""
    store_id = client.store_id
    await db.upsert_product(store_id, {
        "handle": "cheap-thing", "title": "Cheap Thing", "price_min": 250,
        "price_max": 250, "currency": "USD", "global_category": "tops",
        "tags_json": "[]", "variants_json": "[]", "images_json": "[]",
    })
    await db.upsert_product(store_id, {
        "handle": "dear-thing", "title": "Dear Thing", "price_min": 9900,
        "price_max": 9900, "currency": "USD", "global_category": "tops",
        "tags_json": "[]", "variants_json": "[]", "images_json": "[]",
    })
    r = client.get("/v1/products", headers=auth(key),
                   params={"price_set": "0.10-5.00", "limit": 100})
    assert r.status_code == 200
    handles = {p["handle"] for p in r.json()["data"]}
    assert "cheap-thing" in handles
    assert "dear-thing" not in handles


async def test_price_set_alias_works(client, key):
    r = client.get("/v1/products", headers=auth(key), params={"price_set": "under-5"})
    assert r.status_code == 200
    assert r.json()["meta"]["total"] >= 0


async def test_unknown_price_set_is_400(client, key):
    r = client.get("/v1/products", headers=auth(key), params={"price_set": "nope"})
    assert r.status_code == 400
    detail = r.json()["detail"]
    assert detail["error"] == "invalid_price_set"
    assert "0.10-5.00" in detail["available"]
