# ShopScan

A catalogue API for Shopify storefronts, billed **per product served** with a
**$1.00 minimum purchase**.

The system does three things:

1. **Discovers** Shopify storefronts (20k+ target) by probing reserved
   `*.myshopify.com` subdomains and verifying each hit against Shopify's own
   `meta.json`.
2. **Scans** each storefront across **all of its categories**, extracting every
   product it publicly exposes - title, description, vendor, type, tags,
   variants, SKUs, prices, images and collection membership.
3. **Serves** the resulting catalogue over a metered REST API where each
   product returned debits one credit from the caller's balance.

---

## Quick start

```bash
pip install -r requirements.txt
sh scripts/fetch_wordlists.sh   # wordlists that drive discovery (git-ignored)

# 1. Grow the store registry (resumable - safe to re-run)
python -m shopscan.cli discover --target 20000

# 2. Scan the registry into products
python -m shopscan.cli scan --limit 500

# 3. Serve the API
python -m shopscan.cli serve            # http://localhost:8080/docs

# 4. Get a key and make a call
python -m shopscan.cli key --email you@example.com
curl -H "Authorization: Bearer sk_sc_..." \
  "http://localhost:8080/v1/products?price_set=0.10-5.00&limit=5"
```

---

## Pricing

| | |
|---|---|
| Unit price | **$0.005 per product** returned |
| Minimum purchase | **$1.00** (hard floor - no purchase is ever smaller) |
| Credits per $1 | 200 |

Credits are bought up front and consumed as products are served. The $1 floor
is enforced in `billing.price_for_credits()`: asking for fewer credits than
the floor buys raises the charge to exactly $1.00 **and** grants the credits
that $1.00 buys - you are never charged less than $1, and never short-changed.

```
ask      1 -> charge $1.00  grant    200 credits
ask    100 -> charge $1.00  grant    200 credits
ask    200 -> charge $1.00  grant    200 credits
ask    201 -> charge $1.01  grant    202 credits
ask  1,000 -> charge $5.00  grant  1,000 credits
```

---

## API

### Catalogue

| Endpoint | Description |
|---|---|
| `GET /v1/products` | Search + filter the catalogue (metered) |
| `GET /v1/products/{id}` | One product (metered) |
| `GET /v1/stores` | The scanned storefront registry |
| `GET /v1/stores/{domain}` | One storefront and its collections |
| `GET /v1/categories` | Global taxonomy with live counts |
| `GET /v1/taxonomy` | The full category tree |
| `GET /v1/collections` | Per-store collections |
| `GET /v1/price-sets` | Named price bands with live counts |

`GET /v1/products` parameters:

```
q                full-text search (title, vendor, type, tags)
category         leaf category slug, e.g. "sneakers"
parent_category  top-level category, e.g. "footwear"
price_set        named price band, e.g. "0.10-5.00"
min_price        price floor in major currency units
max_price        price ceiling in major currency units
currency         ISO currency, e.g. "USD"
store            storefront domain
vendor           brand name
tag              exact tag
available        true/false
sort             relevance | price_asc | price_desc | newest | title
limit            1-100 (default 20)
offset           pagination offset
include_variants embed full variant arrays (default true)
```

Every response carries metering metadata:

```json
{
  "data": [ ... ],
  "meta": {
    "total": 1258, "returned": 5, "limit": 5, "offset": 0,
    "credits_used": 5, "credits_remaining": 995, "query_ms": 68
  }
}
```

### Price sets

Named bands for extracting a price slice out of the whole corpus:

| slug | band |
|---|---|
| `0.10-1.00` | $0.10 - $1.00 |
| `1.00-5.00` | $1.00 - $5.00 |
| **`0.10-5.00`** | **$0.10 - $5.00** |
| `5.00-10.00` | $5.00 - $10.00 |
| `10.00-25.00` | $10.00 - $25.00 |
| `25.00-50.00` | $25.00 - $50.00 |
| `50.00-100.00` | $50.00 - $100.00 |
| `100.00-250.00` | $100.00 - $250.00 |
| `250.00+` | $250.00 and above |

Aliases are accepted too: `under-5`, `0.1-5`, `cheap`, `budget`,
`impulse`, `sub-5`.

A product belongs to a band when its **price range overlaps** the band, so a
product whose variants span $3-$80 appears in every band it touches.

### Account & billing

| Endpoint | Description |
|---|---|
| `GET /v1/account` | Key identity, balance, lifetime usage |
| `GET /v1/pricing` | Credit packs |
| `POST /v1/keys` | Self-serve key issuance (dev mode) |
| `POST /v1/billing/checkout` | Start a purchase (floored at $1) |
| `POST /v1/billing/webhook` | Stripe settlement callback |

### Admin (requires `X-Admin-Token`)

| Endpoint | Description |
|---|---|
| `POST /admin/discover` | Grow the store registry |
| `POST /admin/scan` | Scan the registry |
| `GET /admin/scans` | Scan run history |

---

## How the fetcher works

### Endpoint contract

For each storefront the scanner walks:

1. `GET {domain}/meta.json` - canonical domain + shop metadata (name,
   currency, country).  The canonical domain matters: the same shop answers
   differently on `*.myshopify.com` than on its custom domain.
2. `GET {domain}/collections.json?limit=250&page=N` - the store's own
   category structure.
3. `GET {domain}/products.json?limit=250&page=N` - **fast path**, up to 250
   fully-hydrated products per request.
4. **Fallback:** `GET {domain}/sitemap.xml` -> `sitemap_products_*.xml` ->
   `GET {domain}/products/{handle}.js` - one request per product, same
   fields.  Used when the feed endpoint is unavailable.

### Transport (important)

Shopify fronts storefronts with a JavaScript bot challenge that answers
`429 "Verifying your connection..."` to clients whose TLS fingerprint does
not look like a browser's.  A standard `httpx` client is rejected outright -
**every** request fails, no matter what headers it sends.

ShopScan therefore drives `curl_cffi`, which impersonates a real browser's
TLS and HTTP/2 signature.  With it, `/products.json` sustains ~6 req/s with
zero 429s.  This is a hard dependency, not an optimisation.

### Rate limiting

The HTTP engine classifies each URL as `light` (metadata, sitemaps) or
`bulk` (product feeds) and gives each its own token bucket.  It also:

- paces requests per host (`per_host_delay`);
- honours `Retry-After` before falling back to jittered exponential backoff;
- shrinks global concurrency on 429 and grows it back on success;
- trips a per-host circuit breaker after repeated failures;
- round-robins across a pool of egress proxies when `SHOPSCAN_PROXIES` is
  set, multiplying throughput linearly.

### Categories

Storefronts each organise their catalogue differently.  Every product is
normalised onto one global taxonomy (18 top-level categories, ~100 leaves).
Classification uses product-level signals first - `product_type`, then tags,
then title - and falls back to the store's collection titles last, because a
collection title describes the *store*, not the product.

---

## Configuration

All settings are environment variables (see `.env.example`).

| Variable | Default | Purpose |
|---|---|---|
| `SHOPSCAN_DB` | `data/shopscan.db` | SQLite path (or use `SHOPSCAN_DATABASE_URL`) |
| `SHOPSCAN_CONCURRENCY` | `12` | Global in-flight request ceiling |
| `SHOPSCAN_PER_HOST_DELAY` | `0.4` | Seconds between requests to one host |
| `SHOPSCAN_BULK_RATE` | `6.0` | Bulk endpoint requests/second |
| `SHOPSCAN_LIGHT_RATE` | `35.0` | Light endpoint requests/second |
| `SHOPSCAN_PROXIES` | - | Comma-separated egress proxies |
| `SHOPSCAN_WORDLIST` | `data/freq_words.txt` | Candidate wordlist for discovery |
| `SHOPSCAN_PRICE_PER_PRODUCT` | `0.005` | USD per product served |
| `SHOPSCAN_MIN_CHARGE` | `1.00` | Minimum purchase (the $1 floor) |
| `STRIPE_SECRET_KEY` | - | Enables live Stripe checkout |
| `STRIPE_WEBHOOK_SECRET` | - | Verifies Stripe webhooks |
| `SHOPSCAN_ADMIN_TOKEN` | - | Protects the admin endpoints |

Without `STRIPE_SECRET_KEY` the service runs in dev billing mode: keys are
still issued and metered, and purchases settle immediately against the local
balance table, so the whole purchase -> credit -> consume path stays
exercisable without a Stripe account.

---

## Layout

```
shopscan/
  api.py        FastAPI app: catalogue, billing, admin
  bands.py      Named price sets
  billing.py    Credit accounting, $1 floor, Stripe
  brands.py     Real brand names used to seed discovery
  cli.py        discover / scan / serve / stats / key / pricing
  config.py     Environment-driven settings
  db.py         Schema + async data access (SQLite, Postgres-portable)
  discovery.py  Candidate generation and store verification
  http.py       Rate-aware HTTP engine on a browser-impersonating transport
  models.py     Pydantic schemas
  scanner.py    Store -> collections -> products pipeline
  taxonomy.py   Global category tree and classifier
  words.py      Discovery vocabulary + wordlist loader
tests/          108 tests
```

## Tests

```bash
python -m pytest tests/ -q
```

Covers the taxonomy classifier, the $1 pricing floor and credit accounting,
store upsert/merge semantics, FTS index maintenance, product normalisation,
and every public API endpoint including metering and the 402 path.

---

## Scale and throughput (measured)

Throughput is bounded by the edge, not by the code.  Measured on a single
egress IP against live Shopify storefronts:

| Stage | Rate | Notes |
|---|---|---|
| `meta.json` probes | ~70 req/s | cheapest endpoint, `~20 bytes` per miss |
| Catalogue verification | 1 extra request per hit | sitemap lookup |
| `products.json` pages | ~6 req/s | multi-MB payloads |
| Usable stores discovered | ~1.4 /s | after verification |
| Stores scanned | ~0.9 /s | ~45 products per store |

Discovery therefore needs **~3.5 hours of wall-clock to reach 20,000 verified
storefronts from a single IP**, and the scan keeps pace at ~3,000 products
per minute.  Both jobs are **resumable** - the `probes` table records every
handle checked, so re-running `discover` only expends effort on new ground.

### Scaling out

`SHOPSCAN_PROXIES` takes a comma-separated list of egress proxies.  The
fetcher opens one curl session per proxy and round-robins requests across
them, so throughput scales close to linearly with the pool size.  This is
the standard way to push a 20k-store build down to minutes rather than
hours.

```bash
SHOPSCAN_PROXIES=http://user:pass@proxy1:8080,http://user:pass@proxy2:8080 \
  python -m shopscan.cli discover --target 20000 --concurrency 120 --rate 240
```

### Why an empty store is not a store

Probing `meta.json` finds *registered* `*.myshopify.com` handles, and a
large minority of those are parked, coming-soon or password protected -
they can never yield a product.  Discovery therefore verifies that a
storefront publishes a product sitemap before counting it towards the
target, and marks the rest `status='empty'`.  The registry only ever
contains stores worth scanning.
