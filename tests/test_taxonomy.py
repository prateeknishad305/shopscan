"""Taxonomy: every product must land in exactly one known category."""
from __future__ import annotations

import pytest

from shopscan import taxonomy


@pytest.mark.parametrize("text,expected", [
    ("Classic Leather Sneakers", "sneakers"),
    ("Women's Running Shoes", "sneakers"),
    ("Oversized Hoodie", "tops"),
    ("Floral Summer Dress", "dresses"),
    ("Espresso Beans 1kg", "coffee-tea"),
    ("Ceramic Mug", "kitchen-cookware"),
    ("Cast Iron Skillet", "kitchen-cookware"),
    ("Wireless Headphones", "audio"),
    ("Leather Handbag", "handbags"),
    ("Travel Backpack 40L", "backpacks"),
    ("Yoga Mat Pro", "yoga-pilates"),
    ("Vitamin C Serum", "vitamins"),
    ("Sunscreen SPF 50", "skincare"),
    ("Leather Belt", "belts"),
    ("Sunglasses Aviator", "eyewear"),
    ("Wool Socks 3 Pack", "socks"),
    ("Notebook Journal A5", "notebooks-journals"),
    ("Dog Leash", "dog"),
    ("Cat Scratching Post", "cat"),
    ("Cast Iron Plant Pot", "kitchen-cookware"),
    ("Garden Tool Set", "garden"),
    ("Smartphone Case", "mobile-accessories"),
    ("Garden Tool Set", "garden"),
    ("USB-C Charging Cable", "power-charging"),
    ("Down Winter Jacket", "outerwear"),
    ("Camping Tent 4 Person", "camping-hiking"),
    ("Wool Scarf", "gloves-scarves"),
    ("Stainless Steel Watch", "watches"),
])
def test_classification(text, expected):
    assert taxonomy.classify(text) == expected


def test_unknown_falls_back_to_uncategorized():
    assert taxonomy.classify("qwertyuiop zxcvbnm") == "uncategorized"


def test_every_result_is_a_valid_leaf():
    samples = ["sneakers", "hoodie", "coffee", "tent", "serum", "zzzunknown"]
    for text in samples:
        assert taxonomy.classify(text) in taxonomy.VALID_CATEGORIES


def test_source_priority_is_respected():
    """Product-level signals beat store-level collection titles."""
    category = taxonomy.classify("Shoes", "Luggage Collection", "Running")
    assert category == "sneakers"


def test_parent_and_display_helpers():
    assert taxonomy.parent_of("sneakers") == "footwear"
    assert taxonomy.display_name("sneakers") == "Sneakers"
    assert taxonomy.category_path("sneakers") == ["footwear", "sneakers"]


def test_taxonomy_tree_is_wellformed():
    tree = taxonomy.all_categories()
    assert len(tree) >= 10
    for parent in tree:
        assert parent["name"]
        assert isinstance(parent["children"], list)
        for child in parent["children"]:
            assert child["slug"] in taxonomy.LEAF_TO_PARENT
            assert taxonomy.LEAF_TO_PARENT[child["slug"]] == parent["slug"]
