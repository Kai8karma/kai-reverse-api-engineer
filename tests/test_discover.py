"""Discovery, D2C extraction, D2C diff and client generation tests.

Run: python -m unittest discover -s tests   (or: pytest)
"""
import py_compile
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import d2c  # noqa: E402
import diff  # noqa: E402
from api_discover import discover_apis, is_noise  # noqa: E402
from client_gen import generate_client, har_request_headers  # noqa: E402
from export import D2C_COLUMNS, read_csv, write_csv  # noqa: E402

HAR = str(ROOT / "tests" / "sample-d2c.har")


class TestDiscover(unittest.TestCase):
    def test_product_api_ranked_first(self):
        ranked = discover_apis(HAR)
        self.assertIn("/products.json", ranked[0]["url"])
        self.assertEqual(ranked[0]["items"], 3)

    def test_analytics_and_assets_filtered(self):
        urls = [r["url"] for r in discover_apis(HAR)]
        for bad in ("google-analytics", "sentry", "facebook"):
            self.assertFalse(any(bad in u for u in urls), bad)
        self.assertFalse(any(u.split("?")[0].endswith((".png", ".js")) for u in urls))
        self.assertTrue(is_noise("https://www.googletagmanager.com/gtm.js"))
        self.assertTrue(is_noise("https://x.test/a.woff2"))
        self.assertFalse(is_noise("https://x.test/api/pricing", "application/json"))


class TestD2C(unittest.TestCase):
    def test_three_products_correct_columns(self):
        rows, src = d2c.products_from_har(HAR)
        self.assertEqual(len(rows), 3)
        with tempfile.TemporaryDirectory() as tmp:
            out = write_csv(rows, f"{tmp}/p.csv", D2C_COLUMNS)
            back = read_csv(out)
        self.assertEqual(list(back[0].keys()), D2C_COLUMNS)
        tee = next(r for r in back if r["handle"] == "merino-crew-tee")
        self.assertEqual((tee["price"], tee["compare_at_price"], tee["variants_count"], tee["stock"]),
                         ("39", "49", "2", "20"))
        bag = next(r for r in back if r["handle"] == "canvas-weekender-bag")
        self.assertEqual(bag["available"], "false")

    def test_custom_api_mapping(self):
        rows = d2c.normalize_products([{"sku": "A1", "name": "Mug", "price": {"amount": "12.50", "currency": "EUR"},
                                        "url": "/p/mug", "in_stock": True}], "https://x.test")
        self.assertEqual((rows[0]["title"], rows[0]["price"], rows[0]["currency"]), ("Mug", 12.5, "EUR"))
        self.assertEqual(rows[0]["product_url"], "https://x.test/p/mug")

    def test_d2c_diff(self):
        old = [{"id": "1", "title": "Tee", "price": "39", "stock": "20", "available": "true", "currency": "USD"},
               {"id": "2", "title": "Bag", "price": "89", "stock": "4", "available": "true", "currency": "USD"}]
        new = [{"id": "1", "title": "Tee", "price": "45", "stock": "12", "available": "true", "currency": "USD"},
               {"id": "3", "title": "Cap", "price": "25", "stock": "9", "available": "true", "currency": "USD"}]
        ch = diff.diff_products(old, new)
        self.assertEqual(ch["PRICE CHANGED"], ["Tee: $39 -> $45 (+15%)"])
        self.assertEqual(ch["STOCK CHANGED"], ["Tee: 20 -> 12"])
        self.assertEqual(ch["REMOVED"], ["Bag"])
        self.assertTrue(ch["NEW"][0].startswith("Cap"))
        ch2 = diff.diff_products([{**old[0]}], [{**old[0], "available": "false"}])
        self.assertEqual(ch2["SOLD OUT"], ["Tee"])


class TestClientGen(unittest.TestCase):
    def test_generates_valid_client_and_strips_cookie(self):
        top = discover_apis(HAR)[0]
        headers = har_request_headers(HAR, top["url"])
        self.assertIn("Cookie", headers)
        with tempfile.TemporaryDirectory() as tmp:
            out = generate_client(top["url"], top["data"], f"{tmp}/client.py", headers)
            py_compile.compile(out, doraise=True)
            code = Path(out).read_text()
        self.assertNotIn("_shopify_y", code)
        self.assertIn("'style': 'page'", code)
        self.assertIn("ITEMS_PATH = 'products'", code)


if __name__ == "__main__":
    unittest.main()
