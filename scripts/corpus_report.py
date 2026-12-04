"""Emit a snapshot of the live corpus as JSON."""
import json, sqlite3, sys, time
sys.path.insert(0, "/workspace")
from shopscan import bands

DB = "data/shopscan.db"
c = sqlite3.connect(DB)
c.row_factory = sqlite3.Row
q = lambda s, p=(): c.execute(s, p).fetchone()[0]

report = {
    "generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    "totals": {
        "registered_stores": q("SELECT COUNT(*) FROM stores"),
        "stores_with_catalogue": q("SELECT COUNT(*) FROM stores WHERE has_catalogue=1"),
        "stores_scanned": q("SELECT COUNT(*) FROM stores WHERE scan_status='scanned'"),
        "products": q("SELECT COUNT(*) FROM products"),
        "collections": q("SELECT COUNT(*) FROM collections"),
        "variants": q("SELECT SUM(variant_count) FROM products") or 0,
        "countries": q("SELECT COUNT(DISTINCT country) FROM stores WHERE has_catalogue=1"),
        "currencies": q("SELECT COUNT(DISTINCT currency) FROM stores WHERE has_catalogue=1"),
        "categories_in_use": q("SELECT COUNT(DISTINCT global_category) FROM products"),
        "probes": q("SELECT COUNT(*) FROM probes"),
    },
    "price_sets": {},
    "top_categories": [],
    "top_stores": [],
}

for band in bands.BANDS:
    frag, params = bands.sql_filter(band)
    report["price_sets"][band.slug] = {
        "label": band.label,
        "products": q("SELECT COUNT(*) FROM products p WHERE " + frag, params),
    }

for r in c.execute(
        "SELECT global_category AS slug, COUNT(*) AS n, COUNT(DISTINCT store_id) AS stores "
        "FROM products WHERE global_category IS NOT NULL GROUP BY global_category "
        "ORDER BY n DESC LIMIT 25"):
    report["top_categories"].append(
        {"slug": r["slug"], "products": r["n"], "stores": r["stores"]})

for r in c.execute(
        "SELECT domain, name, country, currency, product_count, collection_count "
        "FROM stores WHERE scan_status='scanned' ORDER BY product_count DESC LIMIT 25"):
    report["top_stores"].append(dict(r))

out = sys.argv[1] if len(sys.argv) > 1 else "corpus_report.json"
with open(out, "w") as fh:
    json.dump(report, fh, indent=2)
print(json.dumps(report["totals"], indent=2))
print("wrote", out)
