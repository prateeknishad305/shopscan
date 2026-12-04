"""Storage layer: schema, upsert semantics and search."""
from __future__ import annotations

import pytest

from shopscan.db import json_dumps


async def test_schema_creates_all_tables(db):
    tables = await db.fetchall(
        "SELECT name FROM sqlite_master WHERE type IN ('table','view')")
    names = {r["name"] for r in tables}
    for expected in ("stores", "collections", "products", "products_fts",
                     "api_keys", "credit_events", "purchases", "scan_runs"):
        assert expected in names


async def test_store_upsert_is_idempotent(db):
    first = await db.upsert_store({"domain": "shop.example.com", "name": "Shop"})
    second = await db.upsert_store({"domain": "shop.example.com", "name": "Shop Renamed"})
    assert first == second
    row = await db.fetchone("SELECT name FROM stores WHERE id=?", (first,))
    assert row["name"] == "Shop Renamed"


async def test_store_upsert_merges_on_myshopify_domain(db):
    """The myshopify handle and the custom domain are the same store."""
    handle_id = await db.upsert_store({
        "domain": "acme.myshopify.com",
        "myshopify_domain": "acme.myshopify.com",
        "name": "Acme",
    })
    canonical_id = await db.upsert_store({
        "domain": "www.acme.com",
        "myshopify_domain": "acme.myshopify.com",
        "name": "Acme Inc",
    })
    assert canonical_id == handle_id, "the two names must resolve to one row"
    rows = await db.fetchall("SELECT * FROM stores")
    assert len(rows) == 1
    assert rows[0]["name"] == "Acme Inc"


async def test_product_upsert_updates_in_place(db):
    store_id = await db.upsert_store({"domain": "shop.example.com"})
    values = {
        "handle": "widget", "title": "Widget", "price_min": 1000,
        "global_category": "tools", "tags_json": json_dumps(["a"]),
    }
    await db.upsert_product(store_id, values)
    values["title"] = "Widget v2"
    await db.upsert_product(store_id, values)
    rows = await db.fetchall("SELECT * FROM products")
    assert len(rows) == 1
    assert rows[0]["title"] == "Widget v2"


async def test_fts_index_tracks_products(db):
    store_id = await db.upsert_store({"domain": "shop.example.com"})
    await db.upsert_product(store_id, {
        "handle": "widget-a", "title": "Trail Running Shoe",
        "vendor": "Acme", "product_type": "Shoes",
        "tags_json": json_dumps(["athletic"]),
    })
    hit = await db.fetchall(
        "SELECT rowid FROM products_fts WHERE products_fts MATCH 'running'")
    assert len(hit) == 1

    await db.upsert_product(store_id, {
        "handle": "widget-a", "title": "Renamed Item",
        "vendor": "Acme", "product_type": "Shoes", "tags_json": json_dumps([]),
    })
    hit = await db.fetchall(
        "SELECT rowid FROM products_fts WHERE products_fts MATCH 'running'")
    assert len(hit) == 0, "stale text must not survive an update"
    hit = await db.fetchall(
        "SELECT rowid FROM products_fts WHERE products_fts MATCH 'renamed'")
    assert len(hit) == 1


async def test_fts_index_is_updated_on_delete(db):
    store_id = await db.upsert_store({"domain": "shop.example.com"})
    await db.upsert_product(store_id, {
        "handle": "gone", "title": "Disappearing Widget", "tags_json": json_dumps([]),
    })
    product_id = await db.scalar("SELECT id FROM products")
    await db.execute("DELETE FROM products WHERE id=?", (product_id,))
    hit = await db.fetchall(
        "SELECT rowid FROM products_fts WHERE products_fts MATCH 'disappearing'")
    assert len(hit) == 0


async def test_delete_store_cascades(db):
    store_id = await db.upsert_store({"domain": "shop.example.com"})
    await db.upsert_product(store_id, {"handle": "w", "title": "W"})
    await db.upsert_collection(store_id, {"handle": "c", "title": "C"})
    await db.delete_store(store_id)
    assert await db.scalar("SELECT COUNT(*) FROM products") == 0
    assert await db.scalar("SELECT COUNT(*) FROM collections") == 0


async def test_counts(db):
    store_id = await db.upsert_store({"domain": "shop.example.com"})
    await db.upsert_product(store_id, {"handle": "w", "title": "W"})
    counts = await db.counts()
    assert counts["stores"] == 1
    assert counts["products"] == 1
