"""Pydantic request/response schemas for the public API."""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field


class Variant(BaseModel):
    id: Optional[Any] = None
    title: Optional[str] = None
    sku: Optional[str] = None
    barcode: Optional[str] = None
    price: Optional[int] = None
    compare_at_price: Optional[int] = None
    available: Optional[bool] = None
    inventory_quantity: Optional[int] = None
    options: List[str] = Field(default_factory=list)


class Product(BaseModel):
    id: int
    store: str
    shopify_id: Optional[str] = None
    handle: str
    title: Optional[str] = None
    description: Optional[str] = None
    vendor: Optional[str] = None
    product_type: Optional[str] = None
    tags: List[str] = Field(default_factory=list)
    category: str = "uncategorized"
    price_min: Optional[int] = None
    price_max: Optional[int] = None
    compare_at_min: Optional[int] = None
    compare_at_max: Optional[int] = None
    currency: Optional[str] = None
    available: bool = True
    variant_count: int = 0
    image: Optional[str] = None
    images: List[str] = Field(default_factory=list)
    options: List[Dict[str, Any]] = Field(default_factory=list)
    variants: List[Variant] = Field(default_factory=list)
    product_url: Optional[str] = None
    published_at: Optional[str] = None
    created_at: Optional[str] = None


class Store(BaseModel):
    id: int
    domain: str
    myshopify_domain: Optional[str] = None
    name: Optional[str] = None
    currency: Optional[str] = None
    country: Optional[str] = None
    city: Optional[str] = None
    province: Optional[str] = None
    product_count: int = 0
    collection_count: int = 0
    scan_status: Optional[str] = None
    last_scan_at: Optional[float] = None


class Meta(BaseModel):
    total: Optional[int] = None
    returned: int = 0
    limit: int = 0
    offset: int = 0
    credits_used: int = 0
    credits_remaining: Optional[int] = None
    query_ms: int = 0
    currency_note: Optional[str] = None


class ProductListResponse(BaseModel):
    data: List[Product] = Field(default_factory=list)
    meta: Meta = Field(default_factory=Meta)


class Category(BaseModel):
    slug: str
    name: str
    product_count: int = 0
    store_count: int = 0


class Account(BaseModel):
    key_prefix: Optional[str] = None
    label: Optional[str] = None
    email: Optional[str] = None
    balance: int = 0
    lifetime_products: int = 0
    rate_limit_per_min: int = 0
    status: str = "active"
    pricing_mode: str = "stripe"


class Plan(BaseModel):
    id: str
    name: str
    credits: int
    price_cents: int
    price_usd: float
    per_product_usd: float
    description: str


class Purchase(BaseModel):
    id: str
    credits: int
    amount_cents: int
    amount_usd: float
    status: str
    checkout_url: Optional[str] = None


class KeyCreated(BaseModel):
    key: str
    key_prefix: str
    balance: int
    warning: str = "Store this key securely - it is shown only once."
