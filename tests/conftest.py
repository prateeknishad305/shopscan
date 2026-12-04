"""Shared pytest fixtures."""
from __future__ import annotations

import asyncio
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

os.environ.setdefault("SHOPSCAN_DB", ":memory:")
os.environ.setdefault("SHOPSCAN_AUTO_PROVISION", "1")
os.environ.setdefault("SHOPSCAN_BILLING_MODE", "dev")


@pytest.fixture
def settings():
    from shopscan.config import get_settings, reset_settings
    reset_settings()
    return get_settings()


@pytest.fixture
async def db(tmp_path, monkeypatch):
    """A real on-disk SQLite database wired into the app's settings."""
    from shopscan.db import Database
    path = str(tmp_path / "test.db")
    monkeypatch.setenv("SHOPSCAN_DB", path)
    database = Database(path)
    await database.connect()
    yield database
    await database.close()


@pytest.fixture
def sample_product():
    """A product document shaped like Shopify's own output."""
    return {
        "id": 12345,
        "title": "Classic Leather Sneakers",
        "handle": "classic-leather-sneakers",
        "description": "<p>Handmade.</p>",
        "vendor": "Acme",
        "type": "Shoes",
        "tags": ["footwear", "leather", "sale"],
        "published_at": "2024-01-01T00:00:00-08:00",
        "created_at": "2023-12-01T00:00:00-08:00",
        "price": 12900,
        "price_min": 11900,
        "price_max": 14900,
        "available": True,
        "url": "/products/classic-leather-sneakers",
        "images": [
            {"src": "//cdn.shopify.com/s/files/1/a.jpg", "alt": "sneaker"},
            "//cdn.shopify.com/s/files/1/b.jpg",
        ],
        "featured_image": {"src": "//cdn.shopify.com/s/files/1/a.jpg"},
        "options": [{"name": "Size", "position": 1, "values": ["8", "9"]}],
        "variants": [
            {"id": 1, "title": "8", "sku": "SNE-8", "price": 11900,
             "compare_at_price": 14900, "available": True, "inventory_quantity": 4,
             "options": ["8"], "featured_image": {"src": "//cdn.shopify.com/s/files/1/a.jpg"}},
            {"id": 2, "title": "9", "sku": "SNE-9", "price": 12900,
             "compare_at_price": None, "available": False, "inventory_quantity": 0,
             "options": ["9"], "featured_image": None},
        ],
    }
