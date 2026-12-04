"""Price sets - named price bands a caller can extract from the catalogue.

A price set is a band of the price axis, expressed in minor units (cents)
so that filtering never suffers from floating point drift.  A product
belongs to a band when its own price *range* overlaps the band, which
means a multi-variant product spanning $3-$80 shows up in every band it
touches rather than only the band of its cheapest variant.

The ``0.10-5.00`` set is the one most callers ask for: cheap impulse
range across the whole corpus.
"""
from __future__ import annotations

from typing import Dict, List, Optional, Tuple


class Band:
    """One price band."""

    __slots__ = ("slug", "label", "min_cents", "max_cents")

    def __init__(self, slug: str, label: str,
                 min_cents: Optional[int], max_cents: Optional[int]):
        self.slug = slug
        self.label = label
        self.min_cents = min_cents
        self.max_cents = max_cents

    @property
    def min_usd(self) -> Optional[float]:
        return None if self.min_cents is None else self.min_cents / 100

    @property
    def max_usd(self) -> Optional[float]:
        return None if self.max_cents is None else self.max_cents / 100

    def as_dict(self) -> Dict:
        return {
            "slug": self.slug,
            "label": self.label,
            "min_price": self.min_usd,
            "max_price": self.max_usd,
            "min_cents": self.min_cents,
            "max_cents": self.max_cents,
        }


# The canonical ladder, plus the combined 10c-$5 set.
BANDS: List[Band] = [
    Band("0.10-1.00", "$0.10 - $1.00", 10, 100),
    Band("1.00-5.00", "$1.00 - $5.00", 100, 500),
    Band("0.10-5.00", "$0.10 - $5.00", 10, 500),
    Band("5.00-10.00", "$5.00 - $10.00", 500, 1000),
    Band("10.00-25.00", "$10.00 - $25.00", 1000, 2500),
    Band("25.00-50.00", "$25.00 - $50.00", 2500, 5000),
    Band("50.00-100.00", "$50.00 - $100.00", 5000, 10000),
    Band("100.00-250.00", "$100.00 - $250.00", 10000, 25000),
    Band("250.00+", "$250.00 and above", 25000, None),
]

BY_SLUG: Dict[str, Band] = {band.slug: band for band in BANDS}

# Convenience aliases so callers can say what they mean.
ALIASES: Dict[str, str] = {
    "under-1": "0.10-1.00",
    "under-5": "0.10-5.00",
    "under-5.00": "0.10-5.00",
    "0.1-5": "0.10-5.00",
    "0.1-5.00": "0.10-5.00",
    "0.1-5-usd": "0.10-5.00",
    "cheap": "0.10-5.00",
    "budget": "0.10-5.00",
    "impulse": "0.10-5.00",
    "sub-5": "0.10-5.00",
    "1-5": "1.00-5.00",
    "5-10": "5.00-10.00",
    "10-25": "10.00-25.00",
    "25-50": "25.00-50.00",
    "50-100": "50.00-100.00",
    "100-250": "100.00-250.00",
    "over-250": "250.00+",
    "premium": "250.00+",
}


def resolve(slug: str) -> Band:
    """Look up a band by slug or alias.  Raises ``ValueError`` if unknown."""
    if not slug:
        raise ValueError("price set slug is required")
    key = slug.strip().lower()
    key = ALIASES.get(key, key)
    band = BY_SLUG.get(key)
    if band is None:
        raise ValueError(f"unknown price set: {slug}")
    return band


def all_bands() -> List[Dict]:
    return [band.as_dict() for band in BANDS]


def sql_filter(band: Band) -> Tuple[str, List]:
    """Return a WHERE fragment and its parameters for a band.

    The fragment matches a product whose price range overlaps the band.
    """
    clauses: List[str] = []
    params: List[int] = []
    # Overlap, not containment: the product's own price range must intersect
    # the band.  A $2.50 product is inside [0.10, 5.00]; a product whose
    # variants span $3-$80 also belongs to every band it touches.
    if band.min_cents is not None:
        clauses.append("p.price_max >= ?")
        params.append(band.min_cents)
    if band.max_cents is not None:
        clauses.append("p.price_min <= ?")
        params.append(band.max_cents)
    if not clauses:
        return "1=1", []
    return " AND ".join(clauses), params
