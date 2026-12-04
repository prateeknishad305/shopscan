"""Scan engine.

Walks a registry of Shopify storefronts and extracts every product the
storefront publicly exposes, across every category it publishes.

For each store the pipeline is:

``meta.json``
    Canonical storefront domain plus shop metadata (name, currency,
    country).  The canonical domain matters: the same shop answers
    differently on ``*.myshopify.com`` and on its custom domain.

``collections.json``
    The store's own category structure.  Titles feed the global taxonomy.

``products.json``
    The fast path - up to 250 fully-hydrated products per request,
    including variants, prices and images.

``sitemap.xml`` -> ``sitemap_products_*.xml`` -> ``/products/<handle>.js``
    The fallback path.  Sitemaps are not throttled as hard as
    ``products.json``, and the per-product ``.js`` document carries the
    same fields, so a store that throttles the feed is still fully
    recoverable one product at a time.

The engine is resumable: every store records its own scan status, and a
re-run picks up exactly where the previous one stopped.
"""
from __future__ import annotations

import asyncio
import json
import re
import time
from dataclasses import dataclass, field
from typing import Dict, Iterable, List, Optional, Sequence, Tuple
from urllib.parse import urljoin, urlparse

from .db import Database, json_dumps, new_id
from .http import Fetcher
from .taxonomy import classify

PRODUCTS_PAGE_SIZE = 250
COLLECTIONS_PAGE_SIZE = 250
# 250 * 12 = 3k products per store.  A handful of mega-stores would
# otherwise dominate the shared request budget and stall the whole scan.
MAX_PRODUCT_PAGES = 12
MAX_COLLECTION_PAGES = 12
SITEMAP_LOC = re.compile(r"<loc>\s*([^<\s]+)\s*</loc>")
XML_URL_LOC = re.compile(r"<loc>([^<]+)</loc>")


@dataclass
class StoreScanResult:
    domain: str
    status: str = "pending"          # scanned | partial | failed | skipped
    products: int = 0
    collections: int = 0
    variants: int = 0
    source: str = ""                 # products_json | sitemap | mixed
    error: Optional[str] = None
    elapsed: float = 0.0

    def as_dict(self) -> Dict:
        return {
            "domain": self.domain,
            "status": self.status,
            "products": self.products,
            "collections": self.collections,
            "variants": self.variants,
            "source": self.source,
            "error": self.error,
            "elapsed_seconds": round(self.elapsed, 2),
        }


# --------------------------------------------------------------------------
# normalisation
# --------------------------------------------------------------------------

def _absolute_url(url: Optional[str], root: str) -> Optional[str]:
    """Resolve a Shopify image/url field to an absolute https URL.

    Shopify is inconsistent here: the same field may be a string, a
    protocol-relative ``//cdn...`` path, or an object with ``src``/``url``.
    """
    if isinstance(url, dict):
        url = url.get("src") or url.get("url") or url.get("original_src")
    if not isinstance(url, str) or not url:
        return None
    if url.startswith("//"):
        return "https:" + url
    if url.startswith("http://") or url.startswith("https://"):
        return url
    if not url.startswith("/"):
        return None
    return urljoin(root + "/", url)


def _as_cents(value) -> Optional[int]:
    if value is None:
        return None
    try:
        return int(round(float(value)))
    except (TypeError, ValueError):
        return None


def _price_of(product: Dict) -> Tuple[Optional[int], Optional[int]]:
    """Return (min_cents, max_cents) for a product across all its variants."""
    variants = product.get("variants") or []
    prices = [_as_cents(v.get("price")) for v in variants if isinstance(v, dict)]
    prices = [p for p in prices if p is not None]
    if prices:
        return min(prices), max(prices)
    lo = _as_cents(product.get("price_min"))
    hi = _as_cents(product.get("price_max"))
    if lo is None:
        lo = _as_cents(product.get("price"))
    if hi is None:
        hi = lo
    return lo, hi


def _compare_at_of(product: Dict) -> Tuple[Optional[int], Optional[int]]:
    variants = product.get("variants") or []
    prices = [_as_cents(v.get("compare_at_price")) for v in variants if isinstance(v, dict)]
    prices = [p for p in prices if p is not None]
    if prices:
        return min(prices), max(prices)
    lo = _as_cents(product.get("compare_at_price_min"))
    hi = _as_cents(product.get("compare_at_price_max"))
    if lo is None:
        lo = _as_cents(product.get("compare_at_price"))
    if hi is None:
        hi = lo
    return lo, hi


def normalize_product(product: Dict, root: str, currency: Optional[str],
                      collection_titles: Sequence[str]) -> Dict:
    """Convert a raw Shopify product document into our storage shape."""
    if not isinstance(product, dict):
        return {}

    tags = product.get("tags") or []
    if isinstance(tags, str):
        tags = [t.strip() for t in tags.split(",") if t.strip()]
    tags = [str(t) for t in tags][:80]

    product_type = product.get("product_type") or product.get("type") or ""
    title = product.get("title") or ""

    # Product-level signals come first: a store's collection titles describe
    # the *store*, not the product, so using them as the primary source
    # would file an entire catalogue under one category.
    category = classify(
        product_type,
        " ".join(tags[:25]),
        title,
        *collection_titles[:3],
    )

    price_min, price_max = _price_of(product)
    compare_min, compare_max = _compare_at_of(product)

    images = []
    for img in product.get("images") or []:
        if isinstance(img, str):
            images.append(_absolute_url(img, root))
        elif isinstance(img, dict):
            images.append(_absolute_url(img.get("src") or img.get("url"), root))
    images = [i for i in images if i]

    featured = product.get("featured_image") or product.get("image")
    if isinstance(featured, dict):
        featured = featured.get("src")
    featured = _absolute_url(featured, root)

    options = []
    for opt in product.get("options") or []:
        if isinstance(opt, dict):
            options.append({
                "name": opt.get("name"),
                "position": opt.get("position"),
                "values": opt.get("values") or [],
            })

    variants = []
    for var in product.get("variants") or []:
        if not isinstance(var, dict):
            continue
        variants.append({
            "id": var.get("id"),
            "title": var.get("title"),
            "sku": var.get("sku"),
            "barcode": var.get("barcode"),
            "price": _as_cents(var.get("price")),
            "compare_at_price": _as_cents(var.get("compare_at_price")),
            "available": bool(var.get("available")),
            "inventory_quantity": var.get("inventory_quantity"),
            "weight": var.get("weight"),
            "options": var.get("options") or [],
            "option1": var.get("option1"),
            "option2": var.get("option2"),
            "option3": var.get("option3"),
            "image": _absolute_url(var.get("featured_image"), root),
        })

    handle = product.get("handle") or ""
    product_url = _absolute_url(product.get("url"), root) or f"{root}/products/{handle}"

    return {
        "shopify_id": str(product.get("id")) if product.get("id") is not None else None,
        "handle": handle,
        "title": title,
        "description": product.get("description") or "",
        "vendor": product.get("vendor") or None,
        "product_type": product_type or None,
        "tags_json": json_dumps(tags),
        "price_min": price_min,
        "price_max": price_max,
        "compare_at_min": compare_min,
        "compare_at_max": compare_max,
        "currency": currency,
        "available": 1 if product.get("available", True) else 0,
        "variant_count": len(variants),
        "image": featured or (images[0] if images else None),
        "images_json": json_dumps(images[:40]),
        "options_json": json_dumps(options),
        "variants_json": json_dumps(variants),
        "global_category": category,
        "product_url": product_url,
        "published_at": product.get("published_at"),
        "created_at_src": product.get("created_at"),
        "raw_json": json_dumps(product)[:200000],
    }


# --------------------------------------------------------------------------
# scanner
# --------------------------------------------------------------------------

class Scanner:
    def __init__(self, db: Database, fetcher: Fetcher, settings):
        self.db = db
        self.fetcher = fetcher
        self.settings = settings

    # -- step 1: metadata ------------------------------------------------
    async def fetch_meta(self, root: str) -> Dict:
        result = await self.fetcher.get(f"{root}/meta.json", expect="json")
        if result.ok and isinstance(result.body, dict):
            return result.body
        return {}

    # -- step 2: collections ---------------------------------------------
    async def fetch_collections(self, root: str) -> List[Dict]:
        collections: List[Dict] = []
        for page in range(1, MAX_COLLECTION_PAGES + 1):
            result = await self.fetcher.get(
                f"{root}/collections.json?limit={COLLECTIONS_PAGE_SIZE}&page={page}",
                expect="json")
            if not result.ok or not isinstance(result.body, dict):
                break
            batch = result.body.get("collections") or []
            if not batch:
                break
            for col in batch:
                if isinstance(col, dict):
                    collections.append(col)
            if len(batch) < COLLECTIONS_PAGE_SIZE:
                break
        return collections

    # -- step 3a: products.json fast path --------------------------------
    async def fetch_products_json(self, root: str) -> Tuple[List[Dict], bool]:
        """Returns (products, exhausted_cleanly)."""
        products: List[Dict] = []
        for page in range(1, MAX_PRODUCT_PAGES + 1):
            result = await self.fetcher.get(
                f"{root}/products.json?limit={PRODUCTS_PAGE_SIZE}&page={page}",
                expect="json")
            if not result.ok or not isinstance(result.body, dict):
                break
            batch = result.body.get("products") or []
            if not batch:
                break
            products.extend([p for p in batch if isinstance(p, dict)])
            if len(batch) < PRODUCTS_PAGE_SIZE:
                break
        return products, True

    # -- step 3b: sitemap fallback ---------------------------------------
    async def fetch_sitemap_handles(self, root: str) -> Tuple[List[str], List[Dict]]:
        """Enumerate product handles + collection handles via XML sitemaps."""
        handles: List[str] = []
        collections: List[Dict] = []
        index = await self.fetcher.get(f"{root}/sitemap.xml", expect="text")
        if not index.ok:
            return handles, collections
        locs = SITEMAP_LOC.findall(index.text or "")
        product_sitemaps = [u.replace("&amp;", "&") for u in locs if "sitemap_products" in u]
        collection_sitemaps = [u.replace("&amp;", "&") for u in locs if "sitemap_collections" in u]

        for url in product_sitemaps:
            page = await self.fetcher.get(url, expect="text")
            if not page.ok:
                continue
            for loc in XML_URL_LOC.findall(page.text or ""):
                loc = loc.replace("&amp;", "&")
                if "/products/" in loc:
                    handle = loc.rstrip("/").rsplit("/products/", 1)[-1]
                    if handle:
                        handles.append(handle)

        for url in collection_sitemaps:
            page = await self.fetcher.get(url, expect="text")
            if not page.ok:
                continue
            for loc in XML_URL_LOC.findall(page.text or ""):
                loc = loc.replace("&amp;", "&")
                if "/collections/" in loc:
                    handle = loc.rstrip("/").rsplit("/collections/", 1)[-1]
                    if handle:
                        collections.append({
                            "handle": handle,
                            "title": handle.replace("-", " ").title(),
                            "products_count": 0,
                            "description": "",
                        })
        return handles, collections

    async def fetch_product_js(self, root: str, handle: str) -> Optional[Dict]:
        result = await self.fetcher.get(f"{root}/products/{handle}.js", expect="json")
        if result.ok and isinstance(result.body, dict):
            return result.body
        return None

    # -- orchestration ---------------------------------------------------
    async def scan_store(self, store: Dict, run_id: Optional[str] = None) -> StoreScanResult:
        """Scan one storefront under a hard time budget.

        A handful of storefronts are pathologically slow - a multi-megabyte
        feed that times out, then a sitemap fallback with hundreds of
        products.  Left unbounded they occupy a worker for minutes and
        starve every other store, so the whole scan is given a deadline.
        """
        try:
            return await asyncio.wait_for(
                self._scan_store(store, run_id),
                timeout=self.settings.store_timeout)
        except asyncio.TimeoutError:
            domain = store.get("domain", "")
            try:
                await self.db.execute(
                    """UPDATE stores SET scan_status='failed', scan_error=?,
                       updated_at=? WHERE domain=?""",
                    (f"store scan exceeded {self.settings.store_timeout:.0f}s",
                     time.time(), domain))
            except Exception:
                pass
            return StoreScanResult(domain=domain, status="failed",
                                   error=f"timeout after {self.settings.store_timeout:.0f}s")

    async def _scan_store(self, store: Dict, run_id: Optional[str] = None) -> StoreScanResult:
        started = time.time()
        domain = store["domain"]
        root = f"https://{domain}"
        result = StoreScanResult(domain=domain)

        meta = await self.fetch_meta(root)
        canonical = domain
        if meta.get("domain"):
            canonical = meta["domain"].lower()
            if canonical.endswith(".myshopify.com"):
                canonical = f"{domain.split('.')[0]}.myshopify.com"
            root = f"https://{canonical}"
            domain = canonical
            result.domain = domain

        currency = meta.get("currency") or store.get("currency")
        shop_id = meta.get("id")

        store_values = {
            "domain": domain,
            "myshopify_domain": meta.get("myshopify_domain") or store.get("myshopify_domain"),
            "shop_id": str(shop_id) if shop_id is not None else store.get("shop_id"),
            "name": meta.get("name") or store.get("name"),
            "currency": currency,
            "country": meta.get("country") or store.get("country"),
            "city": meta.get("city") or store.get("city"),
            "province": meta.get("province") or store.get("province"),
            "description": (meta.get("description") or store.get("description") or "")[:2000] or None,
            "status": "active",
            "last_scan_at": time.time(),
        }
        store_id = await self.db.upsert_store(store_values)

        # A seed row for the *.myshopify.com handle is now redundant: the
        # canonical domain is what we actually scan and index.
        original_id = store.get("id")
        if original_id and original_id != store_id:
            orphans = await self.db.fetchone(
                "SELECT (SELECT COUNT(*) FROM products WHERE store_id=?) AS p,"
                " (SELECT COUNT(*) FROM collections WHERE store_id=?) AS c",
                (original_id, original_id))
            if orphans and (orphans["p"] or 0) == 0 and (orphans["c"] or 0) == 0:
                await self.db.delete_store(int(original_id))

        # --- collections -------------------------------------------------
        collections = await self.fetch_collections(root)
        sitemap_collections: List[Dict] = []
        if not collections:
            _, sitemap_collections = await self.fetch_sitemap_handles(root)
            collections = sitemap_collections

        collection_titles: List[str] = []
        for col in collections:
            title = col.get("title") or col.get("handle") or ""
            if title:
                collection_titles.append(str(title))
            category = classify(str(col.get("title") or ""), str(col.get("handle") or ""))
            await self.db.upsert_collection(store_id, {
                "handle": col.get("handle") or "",
                "title": col.get("title"),
                "description": (col.get("description") or "")[:2000] or None,
                "products_count": int(col.get("products_count") or 0),
                "global_category": category,
                "image": _absolute_url(col.get("image"), root) if isinstance(col.get("image"), str) else None,
                "url": f"{root}/collections/{col.get('handle')}",
            })
        result.collections = len(collections)

        # --- products ----------------------------------------------------
        products, ok = await self.fetch_products_json(root)
        source = "products_json"
        if not products:
            products = []
            handles, _ = await self.fetch_sitemap_handles(root)
            source = "sitemap"
            # One request per product on this path, so cap it.
            limit = self.settings.max_fallback_products or len(handles)
            if self.settings.max_products_per_store:
                limit = min(limit, self.settings.max_products_per_store)
            handles = handles[:limit]
            # Modest parallelism: the .js endpoint shares a global budget.
            semaphore = asyncio.Semaphore(4)
            tasks = []

            async def pull(handle: str):
                async with semaphore:
                    return await self.fetch_product_js(root, handle)

            tasks = [pull(h) for h in handles]
            if tasks:
                gathered = await asyncio.gather(*tasks)
                products = [p for p in gathered if p]

        limit = self.settings.max_products_per_store or 0
        if limit:
            products = products[:limit]

        variant_total = 0
        batch: List[Dict] = []
        for product in products:
            normalized = normalize_product(product, root, currency, collection_titles)
            if not normalized or not normalized.get("handle"):
                continue
            batch.append(normalized)
            variant_total += normalized.get("variant_count") or 0
        await self.db.upsert_products(store_id, batch)

        result.products = len(products)
        result.variants = variant_total
        result.source = source

        if result.products == 0 and result.collections == 0:
            result.status = "failed"
            result.error = "no products or collections reachable"
        elif result.products == 0:
            result.status = "partial"
            result.error = "collections only"
        else:
            result.status = "scanned"

        await self.db.execute(
            """UPDATE stores SET scan_status=?, scan_error=?, product_count=?,
               collection_count=?, has_catalogue=?, last_scan_at=?, updated_at=?
               WHERE id=?""",
            (result.status, result.error, result.products, result.collections,
             1 if result.products else 0, time.time(), time.time(), store_id),
        )
        result.elapsed = time.time() - started
        return result

    # -- bulk run --------------------------------------------------------
    async def scan_stores(
        self,
        stores: Sequence[Dict],
        run_id: Optional[str] = None,
        concurrency: Optional[int] = None,
        on_progress=None,
    ) -> Dict:
        if run_id is None:
            run_id = new_id()
            await self.db.execute(
                """INSERT INTO scan_runs (id, status, scope, target_stores, started_at)
                   VALUES (?,?,?,?,?)""",
                (run_id, "running", "stores", len(stores), time.time()),
            )
        semaphore = asyncio.Semaphore(concurrency or self.settings.concurrency)
        totals = {"done": 0, "failed": 0, "products": 0, "collections": 0}
        lock = asyncio.Lock()

        async def one(store: Dict):
            async with semaphore:
                try:
                    res = await self.scan_store(store, run_id)
                except Exception as exc:
                    res = StoreScanResult(domain=store.get("domain", ""),
                                          status="failed", error=f"{type(exc).__name__}: {exc}")
                    # Record the failure so it is visible, retryable and
                    # does not silently vanish from the registry.
                    try:
                        await self.db.execute(
                            """UPDATE stores SET scan_status='failed', scan_error=?,
                               updated_at=? WHERE domain=?""",
                            (res.error, time.time(), store.get("domain", "")),
                        )
                    except Exception:
                        pass
                async with lock:
                    totals["done"] += 1
                    if res.status == "failed":
                        totals["failed"] += 1
                    totals["products"] += res.products
                    totals["collections"] += res.collections
                    if on_progress and totals["done"] % 25 == 0:
                        await on_progress(res, totals)
                return res

        results = await asyncio.gather(*[one(s) for s in stores])
        await self.db.execute(
            """UPDATE scan_runs SET status=?, stores_done=?, stores_failed=?,
               products_found=?, finished_at=? WHERE id=?""",
            ("completed", totals["done"], totals["failed"], totals["products"],
             time.time(), run_id),
        )
        return {"run_id": run_id, **totals,
                "stores": len(stores),
                "elapsed_seconds": round(time.time() - (await self.db.scalar(
                    "SELECT started_at FROM scan_runs WHERE id=?", (run_id,))) or time.time(), 2)}

    async def pending_stores(self, limit: int = 100,
                           include_failed: bool = True) -> List[Dict]:
        """Stores still awaiting a successful scan, newest work first.

        Already-scanned stores are skipped so a scan run always makes
        forward progress instead of re-crawling the same head of the list.
        """
        clause = "scan_status IS NULL OR scan_status = 'pending'"
        if include_failed:
            clause = f"(scan_status IS NULL OR scan_status IN ('pending', 'failed', 'partial'))"
        rows = await self.db.fetchall(
            f"""SELECT id, domain, myshopify_domain, currency, name, scan_status
                FROM stores WHERE {clause} ORDER BY id LIMIT ?""",
            (limit,),
        )
        return [dict(r) for r in rows]
