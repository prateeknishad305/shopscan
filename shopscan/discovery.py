"""Store discovery.

Turns a large candidate space into a registry of *verified* Shopify stores.

Verification happens in two steps, because the two answer different
questions:

1. **Is it a store?**  ``https://<handle>.myshopify.com/meta.json`` returns
   ``200`` with a JSON shop descriptor for a live store and ``404``
   (``{"errors":"Not Found"}``) for a handle that does not exist.  Because
   the response body is ~20 bytes for a miss, tens of thousands of probes
   cost very little traffic.

2. **Does it have a catalogue?**  Plenty of ``*.myshopify.com`` handles are
   registered but empty - coming-soon pages, parked domains, password
   protected shops.  Probing them finds "stores" that can never yield a
   product.  We therefore check the storefront's sitemap (cheap, and a
   ``404`` versus a product sitemap is decisive) before counting a store
   towards the target.

Candidate generation is staged so the cheapest, highest-yield forms are
always exhausted first.  Measured hit rates:

    bare word (curated / frequency list)   ~29%
    bare brand name                        ~23%
    word + suffix                           ~3-7%
    brand + brand pair                       ~0%

so the bulk of the registry comes from bare words, and suffix expansion is
used only to widen the tail.

Every probe outcome is persisted to the ``probes`` table, which makes
discovery resumable: a re-run skips handles already checked and only
expends effort on new ground.
"""
from __future__ import annotations

import asyncio
import random
import time
from typing import Dict, Iterable, List, Optional, Sequence, Set, Tuple

from .db import Database, json_dumps
from .words import ADJECTIVES, _load_wordlist
from . import words as W

PROBE_URL = "https://{handle}.myshopify.com/meta.json"

# Suffixes used to widen the tail of the candidate space.
TAIL_SUFFIXES = [
    "shop", "store", "co", "supply", "goods", "market", "trading",
    "collective", "boutique", "works", "studio", "depot", "outfitters",
    "official", "direct", "brand", "group", "house", "home", "club",
    "world", "global", "online", "shopify", "sale", "deals", "outlet",
]

SITEMAP_PRODUCT_MARKER = "sitemap_products"


class ProbeOutcome:
    HIT = "hit"
    MISS = "miss"
    RETRY = "retry"     # transient (402/429/5xx) - worth probing again later


async def probe_handle(fetcher, handle: str) -> Tuple[str, Optional[Dict]]:
    """Probe one candidate handle.  Returns ``(outcome, meta_or_None)``."""
    handle = handle.strip().lower()
    # Same guard as the candidate generator, so a direct probe of a
    # two-character handle never wastes a request.
    if not handle or not (3 <= len(handle) <= 63) or "." in handle:
        return ProbeOutcome.MISS, None
    # ``retries=0``: a miss is cheap and DNS failures must not trigger a
    # multi-second backoff, otherwise discovery crawls.
    result = await fetcher.get(PROBE_URL.format(handle=handle), expect="json", retries=0)
    if result.ok and isinstance(result.body, dict) and result.body.get("domain"):
        return ProbeOutcome.HIT, result.body
    if result.status in (404, 0):
        return ProbeOutcome.MISS, None
    if result.status in (401, 402, 403, 429) or result.status >= 500:
        return ProbeOutcome.RETRY, None
    return ProbeOutcome.MISS, None


async def has_catalogue(fetcher, domain: str) -> bool:
    """Does this storefront actually publish products?

    The sitemap is the cheapest decisive signal: a Shopify store with
    products publishes ``sitemap_products_N.xml`` and lists it in
    ``sitemap.xml``.  A store that answers 404 there has no catalogue.
    """
    root = f"https://{domain}"
    result = await fetcher.get(f"{root}/sitemap.xml", expect="text", retries=1)
    if result.ok and SITEMAP_PRODUCT_MARKER in (result.text or ""):
        return True
    if result.status in (401, 403):
        # Password protected or gated - nothing public to catalogue.
        return False
    if result.status == 404:
        # No sitemap; fall back to the product feed itself.
        feed = await fetcher.get(f"{root}/products.json?limit=1", expect="json",
                                 retries=1, endpoint_class="light")
        if feed.ok and isinstance(feed.body, dict) and feed.body.get("products"):
            return True
        return False
    return False


class Discovery:
    """Populates the ``stores`` table with verified Shopify storefronts."""

    def __init__(self, db: Database, fetcher, settings):
        self.db = db
        self.fetcher = fetcher
        self.settings = settings
        self.hits = 0
        self.misses = 0
        self.retries = 0
        self.probed = 0
        self.skipped = 0
        self.empty = 0
        self.errors = 0
        self.last_error: Optional[str] = None
        self._seen: Set[str] = set()

    # -- candidate generation ------------------------------------------
    def _valid(self, handle: str) -> Optional[str]:
        handle = handle.strip().lower()
        if not handle or handle in self._seen:
            return None
        if not handle.isascii() or not all(c.isalnum() or c in "-" for c in handle):
            return None
        if not (3 <= len(handle) <= 63):
            return None
        self._seen.add(handle)
        return handle

    def candidate_batches(self, limit: Optional[int] = None) -> Iterable[str]:
        """Yield candidate handles, capped at ``limit``.

        The cap is applied here rather than per stage so a bounded run
        always terminates, whatever stage it would otherwise reach.
        """
        produced = 0
        for handle in self._candidate_stream():
            if limit and produced >= limit:
                return
            produced += 1
            yield handle

    def _candidate_stream(self) -> Iterable[str]:
        """Yield candidate handles in descending order of expected yield."""
        def emit(handle: str) -> Optional[str]:
            clean = self._valid(handle)
            if clean is None:
                return None
            return clean

        # Stage 1 - curated vocabulary and brands, bare.  Highest yield.
        for word in W.base_words():
            handle = emit(word)
            if handle:
                yield handle
        from .brands import brand_names
        for brand in brand_names():
            if brand in W.BLOCKLIST:
                continue
            handle = emit(brand)
            if handle:
                yield handle

        # Stage 2 - the full frequency-ordered wordlist, bare.  This is the
        # bulk of the registry.
        wordlist = _load_wordlist()
        for word in wordlist:
            if word in W.BLOCKLIST:
                continue
            handle = emit(word)
            if handle:
                yield handle

        # Stage 3 - suffix expansion to widen the tail.
        for word in wordlist:
            if word in W.BLOCKLIST:
                continue
            for suffix in TAIL_SUFFIXES:
                handle = emit(f"{word}{suffix}")
            if handle:
                yield handle

        # Stage 4 - adjective x noun compounds, sampled.
        nouns = [w for w in W.base_words() if w not in set(ADJECTIVES)]
        adjs = [w for w in ADJECTIVES if w not in set(W.BLOCKLIST)]
        rng = random.Random(1337)
        for adj in adjs:
            for noun in nouns:
                handle = emit(f"{adj}{noun}")
            if handle:
                yield handle
                if rng.random() < 0.08:
                    handle = emit(f"{adj}-{noun}")
            if handle:
                yield handle

    # -- persistence ----------------------------------------------------
    async def _record_hit(self, handle: str, meta: Dict) -> Optional[int]:
        domain = (meta.get("domain") or "").strip().lower()
        if not domain:
            return None
        # Shopify sometimes reports the myshopify domain as ``domain``; normalise.
        if domain.endswith(".myshopify.com"):
            domain = f"{handle}.myshopify.com"
        myshopify = meta.get("myshopify_domain") or f"{handle}.myshopify.com"
        values = {
            "domain": domain,
            "myshopify_domain": myshopify,
            "shop_id": str(meta.get("id")) if meta.get("id") is not None else None,
            "name": meta.get("name"),
            "currency": meta.get("currency"),
            "country": meta.get("country"),
            "city": meta.get("city"),
            "province": meta.get("province"),
            "description": (meta.get("description") or "")[:2000] or None,
            "status": "active",
            "meta_json": json_dumps({
                "description": meta.get("description"),
                "shop_id": meta.get("id"),
                "source": "discovery",
            }),
        }
        store_id = await self.db.upsert_store(values)
        self.hits += 1
        return store_id

    async def _known_handles(self) -> Set[str]:
        """Handles already probed in a previous run."""
        known: Set[str] = set()
        rows = await self.db.fetchall(
            "SELECT handle FROM probes WHERE outcome IN ('hit','miss')")
        for row in rows:
            known.add(row["handle"])
        return known

    # -- main loop ------------------------------------------------------
    async def run(
        self,
        target: Optional[int] = None,
        max_candidates: Optional[int] = None,
        concurrency: Optional[int] = None,
        progress_every: int = 250,
        require_catalogue: bool = True,
        on_progress=None,
    ) -> Dict[str, int]:
        """Probe candidates until ``target`` stores with a catalogue exist."""
        target = target or self.settings.discovery_target
        existing = int(await self.db.scalar(
            "SELECT COUNT(*) FROM stores WHERE has_catalogue=1") or 0)
        if existing >= target:
            return {"stores": existing, "probed": 0, "hits": 0, "misses": 0,
                    "complete": 1, "elapsed_seconds": 0.0}

        known = await self._known_handles()
        self.skipped = len(known)

        started = time.time()
        window = max(1, concurrency or self.settings.concurrency * 4)
        sem = asyncio.Semaphore(window)
        lock = asyncio.Lock()
        results_buffer: List[Tuple[str, str]] = []
        counter = {"n": 0}

        async def worker(handle: str) -> None:
            # One bad candidate must never abort a run that may span hours.
            try:
                await _probe_one(handle, lock, results_buffer, counter)
            except Exception as exc:
                async with lock:
                    self.probed += 1
                    counter["n"] += 1
                    self.retries += 1
                    self.errors += 1
                    if self.last_error is None:
                        self.last_error = f"{type(exc).__name__}: {exc}"

        async def _probe_one(handle, lock, results_buffer, counter) -> None:
            async with sem:
                outcome, meta = await probe_handle(self.fetcher, handle)
                if outcome != ProbeOutcome.HIT:
                    async with lock:
                        self.probed += 1
                        counter["n"] += 1
                        if outcome == ProbeOutcome.MISS:
                            self.misses += 1
                            results_buffer.append((handle, outcome))
                        else:
                            self.retries += 1
                    return

                store_id = await self._record_hit(handle, meta or {})
                catalogue = False
                if store_id is not None:
                    domain = (meta or {}).get("domain") or f"{handle}.myshopify.com"
                    catalogue = await has_catalogue(self.fetcher, domain.lower())
                    await self.db.execute(
                        "UPDATE stores SET has_catalogue=?, status=? WHERE id=?",
                        (1 if catalogue else 0,
                         "active" if catalogue else "empty", store_id))
                async with lock:
                    self.probed += 1
                    counter["n"] += 1
                    if catalogue:
                        results_buffer.append((handle, ProbeOutcome.HIT))
                    else:
                        self.empty += 1
                        results_buffer.append((handle, "empty"))

        async def flush() -> None:
            async with lock:
                rows = list(results_buffer)
                results_buffer.clear()
            if rows:
                now = time.time()
                await self.db.executemany(
                    "INSERT OR REPLACE INTO probes (handle, outcome, checked_at) VALUES (?,?,?)",
                    [(h, o, now) for h, o in rows],
                )

        def candidate_stream() -> Iterable[str]:
            for handle in self.candidate_batches(limit=max_candidates):
                if handle not in known:
                    yield handle

        candidate_iter = candidate_stream()
        exhausted = False
        while True:
            batch: List[str] = []
            for _ in range(window):
                try:
                    batch.append(next(candidate_iter))
                except StopIteration:
                    exhausted = True
                    break

            if not batch:
                break

            await asyncio.gather(*[worker(h) for h in batch])

            if counter["n"] % progress_every < window:
                await flush()

            count = int(await self.db.scalar(
                "SELECT COUNT(*) FROM stores WHERE has_catalogue=1") or 0)
            if count >= target:
                break
            if max_candidates and self.probed >= max_candidates:
                break
            if exhausted and not batch:
                break
            if on_progress and counter["n"] % progress_every < window:
                await on_progress(self, count, target, time.time() - started)

        await flush()
        final = int(await self.db.scalar(
            "SELECT COUNT(*) FROM stores WHERE has_catalogue=1") or 0)
        return {
            "stores": final,
            "probed": self.probed,
            "skipped": self.skipped,
            "hits": self.hits,
            "misses": self.misses,
            "empty": self.empty,
            "retries": self.retries,
            "elapsed_seconds": round(time.time() - started, 1),
            "complete": 1 if final >= target else 0,
        }


async def seed_from_list(db: Database, domains: Sequence[str]) -> int:
    """Insert an explicit list of storefront domains (no probing required)."""
    now = time.time()
    count = 0
    for domain in domains:
        domain = domain.strip().lower()
        if not domain:
            continue
        await db.upsert_store({
            "domain": domain,
            "status": "discovered",
            "created_at": now,
            "meta_json": json_dumps({"source": "seed"}),
        })
        count += 1
    return count
