"""Command line interface for ShopScan.

    python -m shopscan.cli discover --target 20000
    python -m shopscan.cli scan --limit 500
    python -m shopscan.cli serve
    python -m shopscan.cli stats
    python -m shopscan.cli key --email you@example.com
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import time
from typing import Optional

from .billing import build_plans, issue_key, price_for_credits
from .config import get_settings
from .db import Database


def _make_fetcher(settings, *, light_rate: Optional[float] = None,
                  bulk_rate: Optional[float] = None, per_host_delay: Optional[float] = None):
    from .http import Fetcher
    return Fetcher(
        concurrency=settings.concurrency,
        per_host_delay=settings.per_host_delay if per_host_delay is None else per_host_delay,
        bulk_rate=settings.bulk_rate if bulk_rate is None else bulk_rate,
        light_rate=settings.light_rate if light_rate is None else light_rate,
        timeout=settings.request_timeout,
        bulk_timeout=settings.bulk_timeout,
        max_retries=settings.max_retries,
        user_agent=settings.user_agent,
        proxies=settings.proxies,
    )


# --------------------------------------------------------------------------
# commands
# --------------------------------------------------------------------------

async def cmd_discover(args) -> int:
    from .discovery import Discovery

    settings = get_settings()
    db = Database(settings.db_path)
    await db.connect()

    # Discovery probes hit `meta.json`, which is the cheapest Shopify
    # endpoint and tolerates a much higher rate than the product feeds.
    async with _make_fetcher(settings, light_rate=args.rate, per_host_delay=0.0) as fetcher:
        disc = Discovery(db, fetcher, settings)

        async def progress(d, count, target, elapsed):
            rate = count / elapsed if elapsed else 0
            print(f"  [{d.probed:>7} probed] {count:>6} usable stores | {rate:.1f}/s | "
                  f"{d.hits} hits {d.misses} misses {d.empty} empty {d.errors} errors"
                  + (f" | {d.last_error}" if d.last_error else ""), flush=True)

        result = await disc.run(
            target=args.target,
            max_candidates=args.max_candidates,
            concurrency=args.concurrency,
            on_progress=progress,
        )
        print(json.dumps(result, indent=2))
        print("fetcher stats:", json.dumps(fetcher.stats.as_dict(), indent=2))
    await db.close()
    return 0


async def cmd_scan(args) -> int:
    from .scanner import Scanner

    settings = get_settings()
    db = Database(settings.db_path)
    await db.connect()

    # Each run should advance over *new* stores.  Re-attempting the
    # same failures every time would grind through the same empty
    # storefronts forever, so failed stores are only retried on request.
    if args.retry_failed:
        clause = "scan_status IS NULL OR scan_status IN ('pending', 'failed', 'partial')"
    else:
        clause = "scan_status IS NULL OR scan_status = 'pending'"
    stores = await db.fetchall(
        f"""SELECT id, domain, myshopify_domain, currency, name FROM stores
            WHERE {clause} ORDER BY id LIMIT ?""", (args.limit,))
    stores = [dict(r) for r in stores]
    print(f"scanning {len(stores)} stores (concurrency={args.concurrency})", flush=True)

    async with _make_fetcher(settings) as fetcher:
        scanner = Scanner(db, fetcher, settings)

        async def progress(res, totals):
            detail = f"{res.status}, {res.products}p, {res.source}, {res.elapsed:.1f}s"
            if res.error:
                detail += f", {res.error[:60]}"
            print(f"  {totals['done']:>5}/{len(stores)} stores | "
                  f"products={totals['products']} "
                  f"failed={totals['failed']} | last={res.domain} "
                  f"({detail})", flush=True)

        result = await scanner.scan_stores(stores, concurrency=args.concurrency,
                                           on_progress=progress)
        print(json.dumps(result, indent=2))
        print("fetcher stats:", json.dumps(fetcher.stats.as_dict(), indent=2))
    await db.close()
    return 0


async def cmd_stats(args) -> int:
    settings = get_settings()
    db = Database(settings.db_path)
    await db.connect()
    counts = await db.counts()
    cats = await db.fetchall(
        """SELECT global_category AS slug, COUNT(*) AS n FROM products
           WHERE global_category IS NOT NULL GROUP BY global_category
           ORDER BY n DESC LIMIT 25""")
    print("counts:", json.dumps(counts, indent=2))
    print("\ntop categories:")
    for row in cats:
        print(f"  {row['slug']:<22} {row['n']:>8}")

    print("\nprice sets:")
    from . import bands
    for band in bands.BANDS:
        fragment, params = bands.sql_filter(band)
        n = int(await db.scalar(
            f"SELECT COUNT(*) FROM products p WHERE {fragment}", params) or 0)
        print(f"  {band.slug:<18} {band.label:<22} {n:>8}")
    await db.close()
    return 0


async def cmd_key(args) -> int:
    settings = get_settings()
    db = Database(settings.db_path)
    await db.connect()
    raw, key_id = await issue_key(
        db(), email=args.email, label=args.label,
        initial_credits=args.credits if args.credits is not None else settings.free_tier_products)
    print(f"key: {raw}")
    print(f"balance: {args.credits if args.credits is not None else settings.free_tier_products} credits")
    await db.close()
    return 0


def cmd_pricing(args) -> int:
    settings = get_settings()
    for plan in build_plans(settings):
        print(f"  {plan.id:<20} {plan.credits:>7} credits  ${plan.price_cents/100:>8.2f}  "
              f"(${plan.price_cents/100/plan.credits:.5f}/product)")
    print(f"\nminimum charge: ${settings.min_charge:.2f}")
    print(f"unit price:     ${settings.price_per_product:.5f} per product")
    return 0


async def cmd_serve(args) -> int:
    import uvicorn
    settings = get_settings()
    uvicorn.run("shopscan.api:app", host=args.host or settings.api_host,
                port=args.port or settings.api_port, reload=False, log_level="info")
    return 0


def cmd_curl(args) -> int:
    """Show a ready-to-run curl for the catalogue endpoint."""
    settings = get_settings()
    print(f"curl -H 'Authorization: Bearer $SHOPSCAN_KEY' \\")
    print(f"  'http://localhost:{settings.api_port}/v1/products?q=sneakers&limit=5'")
    return 0


# --------------------------------------------------------------------------
# entry point
# --------------------------------------------------------------------------

def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="shopscan", description="ShopScan - Shopify catalogue fetcher API")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("discover", help="grow the store registry")
    p.add_argument("--target", type=int, default=20000)
    p.add_argument("--max-candidates", type=int, default=None)
    p.add_argument("--concurrency", type=int, default=48)
    p.add_argument("--rate", type=float, default=45.0, help="light-endpoint requests/second")
    p.set_defaults(func=cmd_discover)

    p = sub.add_parser("scan", help="scan stores in the registry")
    p.add_argument("--limit", type=int, default=100)
    p.add_argument("--concurrency", type=int, default=None)
    p.add_argument("--retry-failed", action="store_true",
                   help="also re-attempt stores that previously failed")
    p.set_defaults(func=cmd_scan)

    p = sub.add_parser("stats", help="show corpus statistics")
    p.set_defaults(func=cmd_stats)

    p = sub.add_parser("key", help="issue an API key")
    p.add_argument("--email", default=None)
    p.add_argument("--label", default="cli")
    p.add_argument("--credits", type=int, default=None)
    p.set_defaults(func=cmd_key)

    p = sub.add_parser("pricing", help="show pricing plans")
    p.set_defaults(func=cmd_pricing)

    p = sub.add_parser("serve", help="run the API server")
    p.add_argument("--host", default=None)
    p.add_argument("--port", type=int, default=None)
    p.set_defaults(func=cmd_serve)

    p = sub.add_parser("curl", help="print an example request")
    p.set_defaults(func=cmd_curl)

    return parser


def main(argv=None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command in ("discover", "scan", "stats", "key", "serve"):
        return asyncio.run(args.func(args))
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
