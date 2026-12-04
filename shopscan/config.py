"""Central configuration for ShopScan.

All settings are environment-driven so the same code runs locally (SQLite, no
Stripe) and in production (Postgres, Stripe, proxy pool).
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import List


def _env_bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _env_float(name: str, default: float) -> float:
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    try:
        return float(raw)
    except ValueError:
        return default


def _env_int(name: str, default: int) -> int:
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    try:
        return int(raw)
    except ValueError:
        return default


def _env_list(name: str) -> List[str]:
    raw = os.getenv(name, "")
    return [item.strip() for item in raw.split(",") if item.strip()]


@dataclass
class Settings:
    # --- storage -------------------------------------------------------
    db_path: str = field(default_factory=lambda: os.getenv("SHOPSCAN_DB", "data/shopscan.db"))
    database_url: str = field(default_factory=lambda: os.getenv("SHOPSCAN_DATABASE_URL", ""))

    # --- crawler -------------------------------------------------------
    # Global ceiling on simultaneous in-flight HTTP requests.
    concurrency: int = field(default_factory=lambda: _env_int("SHOPSCAN_CONCURRENCY", 12))
    # Minimum seconds between two requests to the same host.
    per_host_delay: float = field(default_factory=lambda: _env_float("SHOPSCAN_PER_HOST_DELAY", 0.4))
    # Ceiling on requests/second across all hosts for "bulk" endpoints
    # (products.json / products/<handle>.js).  Measured ceiling on a single
    # residential-equivalent egress is ~6/s with no 429s.
    bulk_rate: float = field(default_factory=lambda: _env_float("SHOPSCAN_BULK_RATE", 6.0))
    # Ceiling on requests/second for "light" endpoints (meta.json, sitemaps).
    light_rate: float = field(default_factory=lambda: _env_float("SHOPSCAN_LIGHT_RATE", 35.0))
    request_timeout: float = field(default_factory=lambda: _env_float("SHOPSCAN_TIMEOUT", 20.0))
    # Bulk payloads (products.json pages) are multi-megabyte and need a
    # longer ceiling than a metadata request.
    bulk_timeout: float = field(default_factory=lambda: _env_float("SHOPSCAN_BULK_TIMEOUT", 30.0))
    # Hard ceiling on how long one storefront may occupy a scan worker.
    # Without it a single slow store blocks its slot for minutes and the
    # whole scan crawls.
    store_timeout: float = field(default_factory=lambda: _env_float("SHOPSCAN_STORE_TIMEOUT", 90.0))
    max_retries: int = field(default_factory=lambda: _env_int("SHOPSCAN_MAX_RETRIES", 4))
    # Cap on how many product detail pages we pull per store in one scan.
    max_products_per_store: int = field(default_factory=lambda: _env_int("SHOPSCAN_MAX_PRODUCTS_PER_STORE", 0))
    # Cap on the per-product fallback path (sitemap -> /products/<handle>.js).
    # Each product costs one request, so an uncapped fallback on a store with
    # thousands of products would occupy a worker for hours.
    max_fallback_products: int = field(default_factory=lambda: _env_int("SHOPSCAN_MAX_FALLBACK_PRODUCTS", 60))
    user_agent: str = field(
        default_factory=lambda: os.getenv(
            "SHOPSCAN_USER_AGENT",
            "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
        )
    )
    # Optional rotating egress proxies (comma separated http://user:pass@host:port).
    # One curl session is opened per proxy and requests are round-robined
    # across them, which multiplies throughput linearly.
    proxies: List[str] = field(default_factory=lambda: _env_list("SHOPSCAN_PROXIES"))
    # Path to a large English wordlist used to generate discovery candidates.
    wordlist: str = field(default_factory=lambda: os.getenv("SHOPSCAN_WORDLIST", ""))

    # --- discovery -----------------------------------------------------
    discovery_target: int = field(default_factory=lambda: _env_int("SHOPSCAN_DISCOVERY_TARGET", 20000))

    # --- billing -------------------------------------------------------
    stripe_secret_key: str = field(default_factory=lambda: os.getenv("STRIPE_SECRET_KEY", ""))
    stripe_webhook_secret: str = field(default_factory=lambda: os.getenv("STRIPE_WEBHOOK_SECRET", ""))
    stripe_price_id: str = field(default_factory=lambda: os.getenv("STRIPE_PRICE_ID", ""))
    # USD charged per product served.
    price_per_product: float = field(default_factory=lambda: _env_float("SHOPSCAN_PRICE_PER_PRODUCT", 0.005))
    # Minimum chargeable amount for any purchase (the "$1 floor").
    min_charge: float = field(default_factory=lambda: _env_float("SHOPSCAN_MIN_CHARGE", 1.00))
    # Credits granted per dollar paid (default 200 products per $1 at $0.005/product).
    credits_per_dollar: int = field(default_factory=lambda: _env_int("SHOPSCAN_CREDITS_PER_DOLLAR", 200))
    # When Stripe is not configured, keys still work but only up to the free tier.
    free_tier_products: int = field(default_factory=lambda: _env_int("SHOPSCAN_FREE_TIER_PRODUCTS", 1000))
    billing_mode: str = field(default_factory=lambda: os.getenv("SHOPSCAN_BILLING_MODE", "stripe"))

    # --- api -----------------------------------------------------------
    api_host: str = field(default_factory=lambda: os.getenv("SHOPSCAN_API_HOST", "0.0.0.0"))
    api_port: int = field(default_factory=lambda: _env_int("SHOPSCAN_API_PORT", 8080))
    api_title: str = "ShopScan API"
    admin_token: str = field(default_factory=lambda: os.getenv("SHOPSCAN_ADMIN_TOKEN", ""))
    # When true, keys are minted automatically for unknown callers (dev mode).
    auto_provision_keys: bool = field(default_factory=lambda: _env_bool("SHOPSCAN_AUTO_PROVISION", True))

    @property
    def is_sqlite(self) -> bool:
        return not self.database_url

    @property
    def dsn(self) -> str:
        return self.database_url or f"sqlite+aiosqlite:///{self.db_path}"


_settings: Settings | None = None


def get_settings() -> Settings:
    global _settings
    if _settings is None:
        _settings = Settings()
    return _settings


def reset_settings() -> None:
    """Used by tests that mutate the environment."""
    global _settings
    _settings = None
