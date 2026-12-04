"""Price sets: named price bands and their extraction semantics."""
from __future__ import annotations

import pytest

from shopscan import bands


def test_the_requested_band_exists():
    band = bands.resolve("0.10-5.00")
    assert band.min_cents == 10
    assert band.max_cents == 500
    assert band.min_usd == 0.10
    assert band.max_usd == 5.00


def test_aliases_resolve_to_the_requested_band():
    for alias in ["under-5", "0.1-5", "cheap", "budget", "impulse", "sub-5"]:
        assert bands.resolve(alias).slug == "0.10-5.00"


def test_unknown_slug_raises():
    with pytest.raises(ValueError):
        bands.resolve("not-a-band")
    with pytest.raises(ValueError):
        bands.resolve("")


def test_ladder_is_contiguous():
    """Each band's floor matches the previous band's ceiling."""
    ladder = [b for b in bands.BANDS if b.slug != "0.10-5.00"]
    for previous, current in zip(ladder, ladder[1:]):
        if current.max_cents is None:
            continue
        assert current.min_cents == previous.max_cents


def test_sql_filter_uses_overlap_semantics():
    """A product's price range must overlap the band, not sit inside it."""
    fragment, params = bands.sql_filter(bands.resolve("0.10-5.00"))
    assert "p.price_max >= ?" in fragment
    assert "p.price_min <= ?" in fragment
    assert params == [10, 500]


def test_open_ended_band_has_no_upper_bound():
    fragment, params = bands.sql_filter(bands.resolve("250.00+"))
    assert "p.price_min" not in fragment
    assert params == [25000]


def test_all_bands_serialise():
    for band in bands.all_bands():
        assert band["slug"] and band["label"]
        assert band["min_cents"] is not None
