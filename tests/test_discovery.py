"""Discovery: candidate generation and catalogue verification."""
from __future__ import annotations

import asyncio

import pytest

from shopscan import discovery
from shopscan.discovery import Discovery, ProbeOutcome, has_catalogue, probe_handle
from shopscan.http import FetchResult


class FakeFetcher:
    """Minimal stand-in for the HTTP engine."""

    def __init__(self, responses):
        self.responses = responses
        self.calls = []

    async def get(self, url, expect="json", retries=None, endpoint_class=None, **kw):
        self.calls.append(url)
        for pattern, result in self.responses.items():
            if pattern in url:
                return result
        return FetchResult(url=url, ok=False, status=404, error="not found")


def make(status, body="", text=""):
    return FetchResult(url="", ok=200 <= status < 300, status=status, body=body, text=text)


async def test_probe_detects_a_live_store():
    fetcher = FakeFetcher({
        "meta.json": make(200, body={"domain": "acme.myshopify.com",
                                     "myshopify_domain": "acme.myshopify.com",
                                     "id": 1, "name": "Acme", "currency": "USD"}),
    })
    outcome, meta = await probe_handle(fetcher, "acme")
    assert outcome == ProbeOutcome.HIT
    assert meta["domain"] == "acme.myshopify.com"


async def test_probe_reports_a_miss():
    fetcher = FakeFetcher({"meta.json": make(404)})
    outcome, meta = await probe_handle(fetcher, "nope")
    assert outcome == ProbeOutcome.MISS
    assert meta is None


async def test_probe_treats_throttling_as_retryable():
    fetcher = FakeFetcher({"meta.json": make(429)})
    outcome, _ = await probe_handle(fetcher, "busy")
    assert outcome == ProbeOutcome.RETRY


async def test_invalid_handles_never_hit_the_network():
    fetcher = FakeFetcher({})
    for bad in ["", "ab", "has.dot", "x" * 70]:
        outcome, _ = await probe_handle(fetcher, bad)
        assert outcome == ProbeOutcome.MISS
    assert fetcher.calls == []


async def test_has_catalogue_true_from_sitemap():
    fetcher = FakeFetcher({
        "sitemap.xml": make(200, text="<sitemapindex><loc>sitemap_products_1.xml</loc></sitemapindex>"),
    })
    assert await has_catalogue(fetcher, "acme.com") is True


async def test_has_catalogue_true_from_feed():
    fetcher = FakeFetcher({
        "sitemap.xml": make(404),
        "products.json": make(200, body={"products": [{"id": 1}]}),
    })
    assert await has_catalogue(fetcher, "acme.com") is True


async def test_has_catalogue_false_for_empty_store():
    fetcher = FakeFetcher({
        "sitemap.xml": make(404),
        "products.json": make(200, body={"products": []}),
    })
    assert await has_catalogue(fetcher, "acme.com") is False


async def test_has_catalogue_false_when_gated():
    fetcher = FakeFetcher({"sitemap.xml": make(401)})
    assert await has_catalogue(fetcher, "acme.com") is False


def test_candidate_stream_is_ordered_by_expected_yield(settings):
    disc = Discovery.__new__(Discovery)
    disc._seen = set()
    from shopscan.words import base_words
    handles = list(disc.candidate_batches(limit=5000))
    curated = base_words()[:5]
    assert handles[:len(curated)] == curated, "curated vocabulary comes first"
    assert len(set(handles)) == len(handles), "no duplicate candidates"
    assert all(3 <= len(h) <= 63 for h in handles)
    assert all("." not in h for h in handles)


def test_candidate_limit_is_honoured(settings):
    disc = Discovery.__new__(Discovery)
    disc._seen = set()
    handles = list(disc.candidate_batches(limit=250))
    assert len(handles) == 250


def test_candidate_stream_skips_blocklist(settings):
    disc = Discovery.__new__(Discovery)
    disc._seen = set()
    handles = set(disc.candidate_batches(limit=5000))
    from shopscan.words import BLOCKLIST
    assert not (handles & BLOCKLIST)


async def test_discovery_records_only_verified_stores(db, settings):
    """Only stores that publish a catalogue are counted towards the target."""
    class Stub:
        """The first candidate is a live store with a catalogue."""
        seen = []

        async def get(self, url, expect="json", retries=None, endpoint_class=None, **kw):
            if "meta.json" in url:
                handle = url.split("//")[1].split(".myshopify")[0]
                if not self.seen:
                    self.seen.append(handle)
                    return make(200, body={"domain": f"{handle}.myshopify.com",
                                           "myshopify_domain": f"{handle}.myshopify.com",
                                           "id": 7, "name": "Good"})
                return make(404)
            if "sitemap.xml" in url:
                if Stub.seen and Stub.seen[0] in url:
                    return make(200, text="sitemap_products_1.xml")
                return make(404)
            return make(404)

    disc = Discovery(db, Stub(), settings)
    result = await disc.run(target=1, max_candidates=200, concurrency=4)
    assert result["stores"] >= 1
    row = await db.fetchone("SELECT * FROM stores WHERE domain LIKE '%myshopify.com'")
    assert row is not None
    assert row["has_catalogue"] == 1
    assert row["name"] == "Good"


async def test_discovery_skips_stores_without_a_catalogue(db, settings):
    """A registered handle that publishes nothing is recorded but not counted."""
    class Stub:
        async def get(self, url, expect="json", retries=None, endpoint_class=None, **kw):
            if "meta.json" in url:
                handle = url.split("//")[1].split(".myshopify")[0]
                return make(200, body={"domain": f"{handle}.myshopify.com",
                                       "myshopify_domain": f"{handle}.myshopify.com",
                                       "id": 8, "name": "Empty"})
            return make(404)

    disc = Discovery(db, Stub(), settings)
    result = await disc.run(target=1, max_candidates=40, concurrency=4)
    assert result["stores"] == 0, "empty stores must not count towards the target"
    row = await db.fetchone("SELECT * FROM stores LIMIT 1")
    assert row is not None
    assert row["has_catalogue"] == 0
    assert row["status"] == "empty"
