"""Scanner normalisation: Shopify payloads in, storage rows out."""
from __future__ import annotations

from shopscan.scanner import normalize_product, _absolute_url

ROOT = "https://www.example.com"


def test_absolute_url_handles_every_shape():
    assert _absolute_url("//cdn.shopify.com/a.jpg", ROOT) == "https://cdn.shopify.com/a.jpg"
    assert _absolute_url("https://x.com/a.jpg", ROOT) == "https://x.com/a.jpg"
    assert _absolute_url("/media/a.jpg", ROOT) == "https://www.example.com/media/a.jpg"
    assert _absolute_url({"src": "//cdn.shopify.com/b.jpg"}, ROOT) == "https://cdn.shopify.com/b.jpg"
    assert _absolute_url(None, ROOT) is None
    assert _absolute_url({"src": None}, ROOT) is None
    assert _absolute_url(12345, ROOT) is None


def test_normalize_extracts_price_range(sample_product):
    out = normalize_product(sample_product, ROOT, "USD", [])
    assert out["price_min"] == 11900
    assert out["price_max"] == 12900
    assert out["compare_at_min"] == 14900
    assert out["compare_at_max"] == 14900
    assert out["currency"] == "USD"


def test_normalize_extracts_variants(sample_product):
    out = normalize_product(sample_product, ROOT, "USD", [])
    assert out["variant_count"] == 2
    variants = out["variants_json"]
    assert '"sku":"SNE-8"' in variants.replace(" ", "")
    assert out["options_json"].count("Size") == 1


def test_normalize_images_are_absolute(sample_product):
    out = normalize_product(sample_product, ROOT, "USD", [])
    assert out["image"] == "https://cdn.shopify.com/s/files/1/a.jpg"
    assert out["images_json"].count("https://cdn.shopify.com") == 2


def test_normalize_assigns_category(sample_product):
    out = normalize_product(sample_product, ROOT, "USD", [])
    assert out["global_category"] == "sneakers"


def test_product_type_beats_collection_titles(sample_product):
    """A store-wide collection title must not overrule the product type."""
    out = normalize_product(sample_product, ROOT, "USD", ["Luggage", "Bags"])
    assert out["global_category"] == "sneakers"


def test_collection_titles_are_the_last_resort():
    product = {"id": 1, "handle": "mystery", "title": "Thing", "tags": [],
               "type": "", "variants": [], "images": []}
    out = normalize_product(product, ROOT, "USD", ["Camping Gear"])
    assert out["global_category"] == "camping-hiking"


def test_uncategorized_is_never_dropped():
    product = {"id": 1, "handle": "mystery", "title": "qwerty zxcv", "tags": [],
               "type": "", "variants": [], "images": []}
    out = normalize_product(product, ROOT, "USD", [])
    assert out["global_category"] == "uncategorized"
    assert out["handle"] == "mystery"


def test_tags_string_is_split(sample_product):
    product = dict(sample_product)
    product["tags"] = "one, two , three"
    out = normalize_product(product, ROOT, "USD", [])
    assert '"one"' in out["tags_json"]


def test_product_url_is_absolute(sample_product):
    out = normalize_product(sample_product, ROOT, "USD", [])
    assert out["product_url"] == "https://www.example.com/products/classic-leather-sneakers"


def test_missing_fields_do_not_crash():
    out = normalize_product({}, ROOT, "USD", [])
    assert out["handle"] == ""
    assert out["price_min"] is None
