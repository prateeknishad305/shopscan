"""Live end-to-end check of the API against the real corpus."""
import os, sys
sys.path.insert(0, "/workspace")
os.environ.setdefault("SHOPSCAN_DB", "data/shopscan.db")

from fastapi.testclient import TestClient
from shopscan.api import app


def run():
    with TestClient(app) as client:
        print("== health ==")
        print(" ", client.get("/health").json())

        r = client.post("/v1/keys", params={"email": "verify@example.com", "label": "verify"})
        key = r.json()["key"]
        H = {"Authorization": "Bearer " + key}
        print("\n== key issued, balance=" + str(r.json()["balance"]) + " ==")

        print("\n== price sets (live counts) ==")
        for band in client.get("/v1/price-sets").json():
            print("   %-18s %-22s products=%7d" % (
                band["slug"], band["label"], band["product_count"]))

        print("\n== EXTRACT the 0.10-5.00 price set ==")
        r = client.get("/v1/products", headers=H,
                       params={"price_set": "0.10-5.00", "limit": 8, "sort": "price_asc"})
        body = r.json()
        m = body["meta"]
        print("   total=%s  returned=%s  credits_used=%s  remaining=%s  %sms" % (
            m["total"], m["returned"], m["credits_used"], m["credits_remaining"], m["query_ms"]))
        for p in body["data"]:
            lo = (p["price_min"] or 0) / 100
            hi = (p["price_max"] or 0) / 100
            print("   [%-16s] %-38s %s %8.2f-%-8.2f %s" % (
                p["category"], str(p["title"])[:36], p["currency"], lo, hi, p["store"][:26]))

        print("\n== alias check ==")
        for alias in ["under-5", "cheap", "budget", "0.1-5"]:
            r = client.get("/v1/products", headers=H, params={"price_set": alias, "limit": 1})
            print("   %-10s -> %s total=%s" % (alias, r.status_code, r.json()["meta"]["total"]))

        print("\n== band + currency combined ==")
        r = client.get("/v1/products", headers=H,
                       params={"price_set": "0.10-5.00", "currency": "USD", "limit": 5})
        print("   USD only -> total=%s" % r.json()["meta"]["total"])
        for p in r.json()["data"][:5]:
            print("      %-46s %.2f %s" % (str(p["title"])[:44], (p["price_min"] or 0)/100, p["currency"]))

        print("\n== invalid band ==")
        r = client.get("/v1/products", headers=H, params={"price_set": "bogus"})
        print("  ", r.status_code, r.json()["detail"]["error"])

        print("\n== catalogue scale ==")
        h = client.get("/health").json()["counts"]
        print("  ", h)
        cats = client.get("/v1/categories").json()
        print("   %d categories with products; top 8:" % len(cats))
        for c in cats[:8]:
            print("      %-22s %7d products, %d stores" % (
                c["slug"], c["product_count"], c["store_count"]))

        print("\n== search ==")
        for q in ["sneaker", "coffee", "yoga mat", "wallpaper"]:
            r = client.get("/v1/products", headers=H, params={"q": q, "limit": 3})
            data = r.json()["data"]
            first = data[0]["title"][:38] if data else "-"
            print("   q=%-12s -> total=%5s first=%s" % (q, r.json()["meta"]["total"], first))

        print("\n== metering ==")
        acct = client.get("/v1/account", headers=H).json()
        print("   balance=%s  lifetime_products=%s" % (acct["balance"], acct["lifetime_products"]))

        print("\n== purchase (the $1 floor) ==")
        for c in [1, 50, 200]:
            p = client.post("/v1/billing/checkout", headers=H, params={"credits": c}).json()
            print("   ask %4d -> $%.2f  granted %s  %s" % (
                c, p["amount_usd"], p["credits"], p["status"]))
        acct = client.get("/v1/account", headers=H).json()
        print("   balance after purchases = %s" % acct["balance"])


run()
