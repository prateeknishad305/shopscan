"""Storage layer.

SQLite (via aiosqlite) is the default so the service runs with zero
infrastructure; every statement is written to be portable to Postgres for
production deployments (see ``Dialect`` notes on the upsert helpers).

Search uses SQLite FTS5 with a BM25 ranking.  The FTS table is kept in sync
through triggers so writes never need to remember to update it.
"""
from __future__ import annotations

import asyncio
import json
import sqlite3
import time
import uuid
from typing import Any, Dict, Iterable, List, Optional, Sequence

import aiosqlite

SCHEMA = """
PRAGMA synchronous=NORMAL;
PRAGMA foreign_keys=ON;

CREATE TABLE IF NOT EXISTS probes (
    handle          TEXT PRIMARY KEY,
    outcome         TEXT,
    checked_at      REAL
);

CREATE TABLE IF NOT EXISTS stores (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    domain            TEXT NOT NULL UNIQUE,
    myshopify_domain  TEXT UNIQUE,
    shop_id           TEXT,
    name              TEXT,
    currency          TEXT,
    country           TEXT,
    city              TEXT,
    province          TEXT,
    description       TEXT,
    product_count     INTEGER DEFAULT 0,
    collection_count  INTEGER DEFAULT 0,
    status            TEXT DEFAULT 'discovered',
    has_catalogue     INTEGER DEFAULT 0,
    scan_status       TEXT DEFAULT 'pending',
    scan_error        TEXT,
    last_scan_at      REAL,
    created_at        REAL NOT NULL,
    updated_at        REAL NOT NULL,
    meta_json         TEXT
);
CREATE INDEX IF NOT EXISTS idx_stores_status ON stores(scan_status);
CREATE INDEX IF NOT EXISTS idx_stores_myshopify ON stores(myshopify_domain);

CREATE TABLE IF NOT EXISTS collections (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    store_id          INTEGER NOT NULL REFERENCES stores(id) ON DELETE CASCADE,
    handle            TEXT NOT NULL,
    title             TEXT,
    description       TEXT,
    products_count    INTEGER DEFAULT 0,
    global_category   TEXT,
    image             TEXT,
    url               TEXT,
    created_at        REAL NOT NULL,
    updated_at        REAL NOT NULL,
    UNIQUE(store_id, handle)
);
CREATE INDEX IF NOT EXISTS idx_collections_store ON collections(store_id);
CREATE INDEX IF NOT EXISTS idx_collections_cat ON collections(global_category);

CREATE TABLE IF NOT EXISTS products (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    store_id          INTEGER NOT NULL REFERENCES stores(id) ON DELETE CASCADE,
    shopify_id        TEXT,
    handle            TEXT NOT NULL,
    title             TEXT,
    description       TEXT,
    vendor            TEXT,
    product_type      TEXT,
    tags_json         TEXT,
    price_min         INTEGER,
    price_max         INTEGER,
    compare_at_min    INTEGER,
    compare_at_max    INTEGER,
    currency          TEXT,
    available         INTEGER DEFAULT 1,
    variant_count     INTEGER DEFAULT 0,
    image             TEXT,
    images_json       TEXT,
    options_json      TEXT,
    variants_json     TEXT,
    global_category   TEXT,
    product_url       TEXT,
    published_at      TEXT,
    created_at_src    TEXT,
    scanned_at        REAL NOT NULL,
    raw_json          TEXT,
    UNIQUE(store_id, handle)
);
CREATE INDEX IF NOT EXISTS idx_products_store ON products(store_id);
CREATE INDEX IF NOT EXISTS idx_products_category ON products(global_category);
CREATE INDEX IF NOT EXISTS idx_products_price ON products(price_min);
CREATE INDEX IF NOT EXISTS idx_products_price_both ON products(price_min, price_max);
CREATE INDEX IF NOT EXISTS idx_products_available ON products(available);
CREATE INDEX IF NOT EXISTS idx_products_vendor ON products(vendor);

CREATE VIRTUAL TABLE IF NOT EXISTS products_fts USING fts5(
    title, handle, vendor, product_type, tags,
    content='products', content_rowid='id', tokenize='porter unicode61'
);

CREATE TRIGGER IF NOT EXISTS products_ai AFTER INSERT ON products BEGIN
    INSERT INTO products_fts(rowid, title, handle, vendor, product_type, tags)
    VALUES (new.id, new.title, new.handle, new.vendor, new.product_type, new.tags_json);
END;
CREATE TRIGGER IF NOT EXISTS products_ad AFTER DELETE ON products BEGIN
    INSERT INTO products_fts(products_fts, rowid, title, handle, vendor, product_type, tags)
    VALUES ('delete', old.id, old.title, old.handle, old.vendor, old.product_type, old.tags_json);
END;
CREATE TRIGGER IF NOT EXISTS products_au AFTER UPDATE ON products BEGIN
    INSERT INTO products_fts(products_fts, rowid, title, handle, vendor, product_type, tags)
    VALUES ('delete', old.id, old.title, old.handle, old.vendor, old.product_type, old.tags_json);
    INSERT INTO products_fts(rowid, title, handle, vendor, product_type, tags)
    VALUES (new.id, new.title, new.handle, new.vendor, new.product_type, new.tags_json);
END;

CREATE TABLE IF NOT EXISTS scan_runs (
    id                TEXT PRIMARY KEY,
    status            TEXT DEFAULT 'running',
    scope             TEXT,
    target_stores     INTEGER DEFAULT 0,
    stores_total      INTEGER DEFAULT 0,
    stores_done       INTEGER DEFAULT 0,
    stores_failed     INTEGER DEFAULT 0,
    products_found    INTEGER DEFAULT 0,
    started_at        REAL NOT NULL,
    finished_at       REAL,
    error             TEXT,
    meta_json         TEXT
);

CREATE TABLE IF NOT EXISTS api_keys (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    key_hash          TEXT NOT NULL UNIQUE,
    key_prefix        TEXT,
    label             TEXT,
    email             TEXT,
    balance           INTEGER NOT NULL DEFAULT 0,
    lifetime_products INTEGER NOT NULL DEFAULT 0,
    rate_limit_per_min INTEGER NOT NULL DEFAULT 60,
    status            TEXT DEFAULT 'active',
    created_at        REAL NOT NULL,
    last_used_at      REAL,
    meta_json         TEXT
);

CREATE TABLE IF NOT EXISTS credit_events (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    api_key_id        INTEGER REFERENCES api_keys(id) ON DELETE CASCADE,
    amount            INTEGER NOT NULL,
    reason            TEXT,
    stripe_event_id   TEXT UNIQUE,
    created_at        REAL NOT NULL,
    meta_json         TEXT
);

CREATE TABLE IF NOT EXISTS purchases (
    id                TEXT PRIMARY KEY,
    api_key_id        INTEGER REFERENCES api_keys(id) ON DELETE CASCADE,
    credits           INTEGER NOT NULL,
    amount_cents      INTEGER NOT NULL,
    currency          TEXT DEFAULT 'usd',
    stripe_session_id TEXT,
    status            TEXT DEFAULT 'pending',
    created_at        REAL NOT NULL,
    updated_at        REAL NOT NULL
);
"""


class Database:
    """Thin async wrapper around aiosqlite with JSON helpers."""

    def __init__(self, path: str):
        self.path = path
        self._conn: Optional[aiosqlite.Connection] = None
        self._write_lock: Optional[asyncio.Lock] = None

    async def connect(self) -> None:
        if self._conn is not None:
            return
        self._conn = None
        # isolation_level=None puts the driver in autocommit mode: every
        # statement is its own transaction, so a writer never holds a write
        # transaction open across other statements.  That is what lets a
        # scan run and a discovery run write to the same corpus file at
        # the same time without deadlocking on the WAL write lock.
        conn = await aiosqlite.connect(self.path, timeout=60, isolation_level=None)
        conn.row_factory = aiosqlite.Row
        # busy_timeout first: it makes the schema script wait rather
        # than fail while a concurrent writer holds the lock.
        await conn.execute("PRAGMA busy_timeout=60000")
        await conn.executescript(SCHEMA)
        # journal_mode is set outside the schema script on purpose.  Changing
        # it needs a brief exclusive lock, which would block (or fail) when
        # a scan is already writing to the same file.
        try:
            await conn.execute("PRAGMA journal_mode=WAL")
        except sqlite3.OperationalError:
            pass
        await conn.execute("PRAGMA busy_timeout=60000")
        await self._migrate(conn)
        self._conn = conn
        # One write at a time per connection: the connection is shared, so
        # concurrent tasks would otherwise try to open overlapping
        # transactions on it.
        self._write_lock = asyncio.Lock()

    async def close(self) -> None:
        if self._conn is not None:
            await self._conn.close()
            self._conn = None

    @staticmethod
    async def _migrate(conn) -> None:
        """Add columns introduced after a corpus was first created."""
        cursor = await conn.execute("PRAGMA table_info(stores)")
        rows = await cursor.fetchall()
        await cursor.close()
        existing = {row[1] for row in rows}
        if "has_catalogue" not in existing:
            await conn.execute(
                "ALTER TABLE stores ADD COLUMN has_catalogue INTEGER DEFAULT 0")
        # Back-fill: a store that already scanned successfully obviously has
        # a catalogue, whatever discovery concluded at the time.
        await conn.execute(
            """UPDATE stores SET has_catalogue=1
               WHERE has_catalogue=0 AND scan_status IN ('scanned', 'partial')""")

    @property
    def conn(self) -> aiosqlite.Connection:
        if self._conn is None:
            raise RuntimeError("Database.connect() has not been awaited")
        return self._conn

    # -- low level helpers ---------------------------------------------
    async def execute(self, sql: str, params: Sequence[Any] = ()) -> aiosqlite.Cursor:
        return await self._retry(lambda: self.conn.execute(sql, params))

    async def executemany(self, sql: str, rows: Iterable[Sequence[Any]]) -> None:
        rows = list(rows)
        if not rows:
            return
        await self._retry(lambda: self.conn.executemany(sql, rows))

    async def fetchone(self, sql: str, params: Sequence[Any] = ()) -> Optional[sqlite3.Row]:
        cur = await self.conn.execute(sql, params)
        row = await cur.fetchone()
        await cur.close()
        return row

    async def fetchall(self, sql: str, params: Sequence[Any] = ()) -> List[sqlite3.Row]:
        cur = await self.conn.execute(sql, params)
        rows = await cur.fetchall()
        await cur.close()
        return rows

    async def scalar(self, sql: str, params: Sequence[Any] = ()) -> Any:
        row = await self.fetchone(sql, params)
        return row[0] if row else None

    async def _retry(self, fn, attempts: int = 20):
        """Run a write inside an explicit IMMEDIATE transaction, with retries.

        WAL mode has a sharp edge: a transaction that starts as a reader and
        later upgrades to a writer fails with SQLITE_BUSY_SNAPSHOT, which the
        busy handler does *not* retry.  Taking the write lock up front with
        BEGIN IMMEDIATE makes the busy handler apply, so concurrent writers
        (a discovery run and a scan run on the same corpus file) queue
        instead of deadlocking.
        """
        last: Optional[Exception] = None
        lock = self._write_lock or asyncio.Lock()
        for attempt in range(attempts):
            try:
                async with lock:
                    # Clear any transaction left behind by a failed attempt;
                    # a stray open transaction makes the next BEGIN fail
                    # with "cannot start a transaction within a transaction".
                    try:
                        await self.conn.execute("ROLLBACK")
                    except Exception:
                        pass
                    await self.conn.execute("BEGIN IMMEDIATE")
                    try:
                        result = await fn()
                    except BaseException:
                        try:
                            await self.conn.execute("ROLLBACK")
                        except Exception:
                            pass
                        raise
                    await self.conn.execute("COMMIT")
                return result
            except sqlite3.OperationalError as exc:
                message = str(exc).lower()
                if ("locked" not in message and "busy" not in message
                        and "transaction" not in message):
                    raise
                last = exc
                await asyncio.sleep(min(0.25 * (attempt + 1), 1.0))
        if last is not None:
            raise last

    # -- domain helpers -------------------------------------------------
    async def upsert_store(self, values: Dict[str, Any]) -> int:
        """Insert or update a store, merging on canonical identity.

        A store can be known by two names: its ``*.myshopify.com`` handle and
        the custom domain it serves.  They are the same store, so the row is
        keyed on ``myshopify_domain`` first and the custom domain is treated
        as an attribute that may be corrected as we learn it.
        """
        now = time.time()
        payload = dict(values)
        domain = payload.get("domain")
        myshopify = payload.get("myshopify_domain")
        payload["updated_at"] = now

        row = None
        if myshopify:
            row = await self.fetchone(
                "SELECT id, domain FROM stores WHERE myshopify_domain=?", (myshopify,))
        if row is None and domain:
            row = await self.fetchone(
                "SELECT id, domain FROM stores WHERE domain=?", (domain,))

        if row is not None:
            store_id = int(row["id"])
            payload.pop("domain", None)
            payload.pop("myshopify_domain", None)
            payload.pop("created_at", None)
            sets = ",".join(f"{c}=?" for c in payload)
            await self.conn.execute(
                f"UPDATE stores SET {sets} WHERE id=?",
                [*payload.values(), store_id],
            )
            # The custom domain may have changed since we last saw the store.
            if domain and row["domain"] != domain:
                await self.execute(
                    "UPDATE stores SET domain=? WHERE id=? AND domain NOT IN "
                    "(SELECT domain FROM stores WHERE id != ?)",
                    (domain, store_id, store_id),
                )
            return store_id

        payload.setdefault("created_at", now)
        cols = list(payload.keys())
        placeholders = ",".join("?" for _ in cols)
        await self.execute(
            f"INSERT INTO stores ({','.join(cols)}) VALUES ({placeholders})",
            [payload[c] for c in cols],
        )
        inserted = await self.fetchone(
            "SELECT id FROM stores WHERE domain=?", (domain,))
        if not inserted:
            raise RuntimeError(f"upsert_store failed for domain={domain}")
        return int(inserted["id"])

    async def store_id_for(self, domain: str) -> Optional[int]:
        row = await self.fetchone("SELECT id FROM stores WHERE domain=?", (domain,))
        return int(row["id"]) if row else None

    async def delete_store(self, store_id: int) -> None:
        """Remove a store row and everything that cascades from it."""
        await self.execute("DELETE FROM stores WHERE id=?", (store_id,))

    async def upsert_collection(self, store_id: int, values: Dict[str, Any]) -> None:
        now = time.time()
        payload = dict(values)
        payload["store_id"] = store_id
        payload.setdefault("created_at", now)
        payload["updated_at"] = now
        cols = list(payload.keys())
        placeholders = ",".join("?" for _ in cols)
        updates = ",".join(f"{c}=excluded.{c}" for c in cols if c != "created_at")
        sql = (
            f"INSERT INTO collections ({','.join(cols)}) VALUES ({placeholders}) "
            f"ON CONFLICT(store_id, handle) DO UPDATE SET {updates}"
        )
        await self.execute(sql, [payload[c] for c in cols])

    async def upsert_product(self, store_id: int, values: Dict[str, Any]) -> None:
        await self.upsert_products(store_id, [values])

    async def upsert_products(self, store_id: int, rows: List[Dict[str, Any]]) -> None:
        """Bulk product upsert - one transaction for the whole batch.

        Committing per product makes a large store take thousands of round
        trips and holds the write lock against any other process working on
        the same corpus file.
        """
        if not rows:
            return
        now = time.time()
        payloads = []
        cols: List[str] = []
        for values in rows:
            payload = dict(values)
            payload["store_id"] = store_id
            payload["scanned_at"] = now
            payloads.append(payload)
            for key in payload:
                if key not in cols:
                    cols.append(key)
        placeholders = ",".join("?" for _ in cols)
        updates = ",".join(f"{c}=excluded.{c}" for c in cols if c not in ("created_at", "scanned_at"))
        sql = (
            f"INSERT INTO products ({','.join(cols)}) VALUES ({placeholders}) "
            f"ON CONFLICT(store_id, handle) DO UPDATE SET {updates}"
        )
        # Chunked so the write lock is held for a short time at a time; a
        # single huge transaction would block a concurrent discovery run.
        chunk = 400
        for start in range(0, len(payloads), chunk):
            batch = payloads[start:start + chunk]
            await self.executemany(sql, [[p[c] for c in cols] for p in batch])

    async def counts(self) -> Dict[str, int]:
        return {
            "stores": int(await self.scalar("SELECT COUNT(*) FROM stores") or 0),
            "stores_scanned": int(await self.scalar(
                "SELECT COUNT(*) FROM stores WHERE scan_status='scanned'") or 0),
            "collections": int(await self.scalar("SELECT COUNT(*) FROM collections") or 0),
            "products": int(await self.scalar("SELECT COUNT(*) FROM products") or 0),
            "api_keys": int(await self.scalar("SELECT COUNT(*) FROM api_keys") or 0),
        }


def json_dumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def new_id() -> str:
    return uuid.uuid4().hex
