"""HTTP engine for the Shopify fetcher.

Shopify throttles aggressively and unevenly: ``meta.json`` and the XML
sitemaps are cheap, while ``/products.json`` and ``/products/<handle>.js``
sit behind a much tighter budget.  This module encodes that reality:

*   **Endpoint classes** - each URL is classified as ``light`` or ``bulk``.
    Bulk endpoints share a global token bucket; light endpoints share a
    wider one.
*   **Adaptive concurrency** - a global semaphore grows when requests
    succeed and shrinks when the edge starts returning 429, so a scan
    slows itself down instead of burning its IP.
*   **Per-host pacing** - no two requests to the same host inside
    ``per_host_delay`` seconds.
*   **Retry-After aware backoff** - the edge's own retry hint is honoured
    before falling back to exponential backoff with jitter.
*   **Circuit breaker** - a host that keeps failing is skipped for a
    cooldown window rather than retried into oblivion.

Transport note
--------------
Shopify fronts its storefronts with a JS bot challenge that answers
``429 "Verifying your connection..."`` to clients whose TLS fingerprint
does not look like a browser.  A plain ``httpx``/``requests`` client is
rejected outright, no matter what headers it sends.  We therefore drive
``curl_cffi``, which impersonates a real browser's TLS and HTTP/2
signature.  Without it, every request fails.
"""
from __future__ import annotations

import asyncio
import random
import time
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple
from urllib.parse import urlparse

try:
    from curl_cffi.requests import AsyncSession
    CURL_CFFI_AVAILABLE = True
except ImportError:  # pragma: no cover - documented hard dependency
    AsyncSession = None  # type: ignore
    CURL_CFFI_AVAILABLE = False

# Browser signatures we impersonate.  Rotating between a few reduces the
# chance of any single fingerprint being flagged.
DEFAULT_IMPERSONATIONS = ["chrome", "chrome124", "safari17_0", "firefox133"]


class EndpointClass:
    LIGHT = "light"
    BULK = "bulk"


def classify_url(url: str) -> str:
    """Decide how expensive an endpoint is for Shopify's rate limiter."""
    path = urlparse(url).path
    if path.endswith("/products.json") or path.endswith(".js"):
        return EndpointClass.BULK
    if "/products/" in path and (".json" in path):
        return EndpointClass.BULK
    return EndpointClass.LIGHT


@dataclass
class HostState:
    last_request: float = 0.0
    consecutive_failures: int = 0
    blocked_until: float = 0.0
    total_requests: int = 0
    total_429: int = 0


@dataclass
class FetcherStats:
    requests: int = 0
    successes: int = 0
    throttled: int = 0
    failures: int = 0
    bytes: int = 0
    elapsed: float = 0.0

    def as_dict(self) -> Dict[str, float]:
        return {
            "requests": self.requests,
            "successes": self.successes,
            "throttled": self.throttled,
            "failures": self.failures,
            "bytes": self.bytes,
            "elapsed_seconds": round(self.elapsed, 2),
            "requests_per_second": round(self.requests / self.elapsed, 2) if self.elapsed else 0.0,
        }


class TokenBucket:
    """Simple async token bucket enforcing requests-per-second."""

    def __init__(self, rate: float):
        self.rate = max(rate, 0.01)
        self._tokens = self.rate
        self._updated = time.monotonic()
        self._lock = asyncio.Lock()

    async def acquire(self, amount: float = 1.0) -> None:
        while True:
            async with self._lock:
                now = time.monotonic()
                elapsed = now - self._updated
                self._updated = now
                self._tokens = min(self.rate, self._tokens + elapsed * self.rate)
                if self._tokens >= amount:
                    self._tokens -= amount
                    return
                deficit = amount - self._tokens
                wait = deficit / self.rate
            await asyncio.sleep(min(wait, 5.0))


class Fetcher:
    """Rate-aware async HTTP client tuned for Shopify storefronts."""

    def __init__(
        self,
        *,
        concurrency: int = 12,
        per_host_delay: float = 0.6,
        bulk_rate: float = 4.0,
        light_rate: float = 25.0,
        timeout: float = 20.0,
        max_retries: int = 4,
        bulk_timeout: float = 60.0,
        user_agent: str = "ShopScan/1.0",
        proxies: Optional[List[str]] = None,
        impersonations: Optional[List[str]] = None,
    ):
        if not CURL_CFFI_AVAILABLE:
            raise RuntimeError(
                "curl_cffi is required: Shopify's bot challenge rejects "
                "standard TLS fingerprints.  pip install curl_cffi"
            )
        self.concurrency = max(1, concurrency)
        self.max_concurrency = max(1, concurrency * 3)
        self.per_host_delay = per_host_delay
        self.max_retries = max_retries
        self.timeout = timeout
        # Bulk payloads (a full products.json page) are multi-megabyte, so
        # they need a longer ceiling than a metadata request.
        self.bulk_timeout = max(timeout, bulk_timeout)
        self.user_agent = user_agent
        self.proxies = proxies or []
        self.impersonations = impersonations or DEFAULT_IMPERSONATIONS

        self._sem = asyncio.Semaphore(self.concurrency)
        # Light endpoints (metadata, sitemaps) get a wider lane than the
        # budget-limited bulk endpoints, so discovery can fan out without
        # making the crawler any less polite to Shopify.
        self._light_sem = asyncio.Semaphore(max(self.concurrency * 4, self.concurrency))
        self._bulk_bucket = TokenBucket(bulk_rate)
        self._light_bucket = TokenBucket(light_rate)
        self._hosts: Dict[str, HostState] = {}
        self._host_locks: Dict[str, asyncio.Lock] = {}
        self.stats = FetcherStats()
        self._sessions: List[AsyncSession] = []
        self._session_idx = 0

    # -- lifecycle ------------------------------------------------------
    async def __aenter__(self) -> "Fetcher":
        await self.start()
        return self

    async def __aexit__(self, *exc) -> None:
        await self.close()

    async def start(self) -> None:
        if self._sessions:
            return
        # One session per egress proxy; a single session when direct.
        targets = self.proxies or [None]
        for proxy in targets:
            kwargs = {
                "impersonate": self.impersonations[0],
                "timeout": self.timeout,
                "headers": self._default_headers(),
                "max_clients": max(self.max_concurrency, 16),
            }
            if proxy:
                kwargs["proxy"] = proxy
            self._sessions.append(AsyncSession(**kwargs))

    async def close(self) -> None:
        for session in self._sessions:
            try:
                await session.close()
            except Exception:
                pass
        self._sessions = []

    def _default_headers(self) -> Dict[str, str]:
        return {
            "User-Agent": self.user_agent,
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "en-US,en;q=0.9",
        }

    # -- helpers --------------------------------------------------------
    def _host_state(self, host: str) -> HostState:
        state = self._hosts.get(host)
        if state is None:
            state = self._hosts[host] = HostState()
        return state

    def _host_lock(self, host: str) -> asyncio.Lock:
        lock = self._host_locks.get(host)
        if lock is None:
            lock = self._host_locks[host] = asyncio.Lock()
        return lock

    def _next_session(self) -> Tuple[AsyncSession, Optional[str]]:
        """Round-robin across egress sessions (one per configured proxy)."""
        idx = self._session_idx % len(self._sessions)
        self._session_idx += 1
        proxy = self.proxies[idx] if self.proxies else None
        return self._sessions[idx], proxy

    @staticmethod
    def _retry_after(response, attempt: int) -> float:
        header = None
        try:
            header = response.headers.get("retry-after")
        except Exception:
            header = None
        if header:
            try:
                return max(0.5, min(float(header), 120.0))
            except (TypeError, ValueError):
                pass
        # Exponential backoff with jitter, capped.
        return min(2 ** attempt, 8) * (0.5 + random.random() / 2)

    # -- main entry point ----------------------------------------------
    async def get(
        self,
        url: str,
        *,
        expect: str = "json",
        timeout: Optional[float] = None,
        allow_404: bool = True,
        retries: Optional[int] = None,
        endpoint_class: Optional[str] = None,
    ) -> "FetchResult":
        """GET a URL with retries, rate limiting and error tolerance.

        Never raises for HTTP-level problems: the returned
        :class:`FetchResult` carries the status so callers can implement
        endpoint-specific fallback chains.  ``retries`` overrides the
        client default - discovery probes use ``0`` because a miss is
        cheap and DNS failures should not be retried.
        """
        if not self._sessions:
            await self.start()

        max_attempts = self.max_retries if retries is None else max(0, retries)
        host = urlparse(url).hostname or ""
        is_bulk = classify_url(url) == EndpointClass.BULK
        if endpoint_class == EndpointClass.LIGHT:
            # A tiny probe (limit=1) does not deserve the bulk budget that
            # full product feeds are rationed from.
            is_bulk = False
        if is_bulk and retries is None:
            # One shot per bulk request: the scanner has a fallback path, and
            # a retry storm on a slow payload starves every other store.
            max_attempts = min(max_attempts, 1)
        bucket = self._bulk_bucket if is_bulk else self._light_bucket
        semaphore = self._sem if is_bulk else self._light_sem
        started = time.monotonic()
        last_response = None
        last_error: Optional[str] = None

        for attempt in range(max_attempts + 1):
            state = self._host_state(host)

            # Circuit breaker: skip hosts that are clearly unhealthy.
            if state.blocked_until > time.monotonic():
                await asyncio.sleep(min(state.blocked_until - time.monotonic(), 30))

            # Per-host pacing.
            lock = self._host_lock(host)
            async with lock:
                wait = self.per_host_delay - (time.monotonic() - state.last_request)
                if wait > 0:
                    await asyncio.sleep(wait)
                state.last_request = time.monotonic()
                state.total_requests += 1

            await bucket.acquire()

            session, proxy = self._next_session()
            async with semaphore:
                self.stats.requests += 1
                try:
                    kwargs = {
                        "headers": self._default_headers(),
                        "timeout": timeout or (self.bulk_timeout if is_bulk
                                               else self.timeout),
                    }
                    if proxy:
                        kwargs["proxy"] = proxy
                    response = await session.get(url, **kwargs)
                except Exception as exc:  # network-level failure
                    last_error = f"{type(exc).__name__}: {exc}"
                    self.stats.failures += 1
                    state.consecutive_failures += 1
                    if state.consecutive_failures >= 4:
                        state.blocked_until = time.monotonic() + 60
                    if attempt < max_attempts:
                        await asyncio.sleep(min(2 ** attempt, 8) * (0.6 + random.random() / 2))
                        continue
                    break

            last_response = response
            try:
                self.stats.bytes += len(response.content)
            except Exception:
                pass

            status = response.status_code
            if status == 429:
                self.stats.throttled += 1
                state.total_429 += 1
                state.consecutive_failures += 1
                # Shrink global concurrency: the edge is pushing back.
                self._decrease_concurrency()
                if attempt < max_attempts:
                    await asyncio.sleep(self._retry_after(response, attempt))
                    continue
                break

            if status >= 500:
                self.stats.failures += 1
                state.consecutive_failures += 1
                if attempt < max_attempts:
                    await asyncio.sleep(self._retry_after(response, attempt))
                    continue
                break

            # 2xx, 3xx, 401, 403, 404 are all "handled" outcomes.
            self.stats.successes += 1
            state.consecutive_failures = 0
            self._increase_concurrency()
            break

        self.stats.elapsed += time.monotonic() - started

        if last_response is None:
            return FetchResult(url=url, ok=False, status=0, error=last_error or "request failed")

        status = last_response.status_code
        ok = 200 <= status < 300
        body: Any = None
        text = ""
        if ok:
            text = last_response.text
            if expect == "json":
                try:
                    body = last_response.json()
                except Exception as exc:
                    ok = False
                    last_error = f"json decode failed: {exc}"
            elif expect == "text":
                body = text
        else:
            try:
                text = last_response.text[:500]
            except Exception:
                text = ""

        return FetchResult(
            url=url,
            ok=ok,
            status=status,
            body=body,
            text=text,
            error=None if ok else (last_error or f"HTTP {status}"),
        )

    # -- adaptive concurrency ------------------------------------------
    def _increase_concurrency(self) -> None:
        if self.concurrency < self.max_concurrency:
            self.concurrency += 1
            self._sem = asyncio.Semaphore(self.concurrency)

    def _decrease_concurrency(self) -> None:
        if self.concurrency > 1:
            self.concurrency -= 1
            self._sem = asyncio.Semaphore(self.concurrency)


@dataclass
class FetchResult:
    url: str
    ok: bool
    status: int
    body: Any = None
    text: str = ""
    error: Optional[str] = None

    @property
    def json(self) -> Any:
        return self.body if isinstance(self.body, (dict, list)) else None

    def __bool__(self) -> bool:
        return self.ok
