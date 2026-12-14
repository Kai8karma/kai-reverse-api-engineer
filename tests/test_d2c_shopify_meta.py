"""Shopify inline `var meta` catalog beats a junk JSON widget in the same HAR."""
import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import d2c  # noqa: E402

META = {"products": [
    {"id": 1, "handle": "wool-runner", "variants": [
        {"id": 11, "price": 11000, "name": "Wool Runner - Black - 8", "public_title": "8"},
        {"id": 12, "price": 9500, "name": "Wool Runner - Black - 9", "public_title": "9"}]},
    {"id": 2, "handle": "tree-dasher", "variants": [
        {"id": 21, "price": 14000, "name": "Tree Dasher", "public_title": None}]}], "page": {}}
HTML = ('<html><script>Shopify.currency = {"active":"EUR","rate":"1.0"};'
        f'var meta = {json.dumps(META)};\nfor (var attr in meta) {{}}</script></html>')
WIDGET = json.dumps({"items": [{"name": "Shipping protection", "price": 2.5}, {"name": "Fee", "price": 1}]})


def entry(url, mime, text):
    return {"request": {"url": url, "headers": []}, "response": {"status": 200, "content": {"mimeType": mime, "text": text}}}


HAR = {"log": {"entries": [entry("https://cdn.widget.test/fees?x=1", "application/json", WIDGET),
                           entry("https://store.test/collections/all", "text/html; charset=utf-8", HTML)]}}


class TestShopifyMeta(unittest.TestCase):
    def test_meta_wins_over_widget_and_normalizes(self):
        rows, src = d2c.products_from_har(HAR)
        self.assertEqual(src, "https://store.test/collections/all")
        self.assertEqual([r["title"] for r in rows], ["Wool Runner - Black", "Tree Dasher"])
        self.assertEqual(rows[0]["price"], 95.0)          # cheapest variant, cents -> units
        self.assertEqual(rows[0]["variants_count"], 2)
        self.assertEqual(rows[0]["currency"], "EUR")      # from Shopify.currency
        self.assertEqual(rows[1]["product_url"], "https://store.test/products/tree-dasher")
        self.assertIsNone(rows[0]["available"])           # meta has no availability: never fake a sold-out

    def test_no_meta_falls_back_to_api_ranking(self):
        har = {"log": {"entries": [HAR["log"]["entries"][0]]}}
        rows, src = d2c.products_from_har(har)
        self.assertTrue(src.startswith("https://cdn.widget.test"))


class TestUnknownAvailability(unittest.TestCase):
    def test_unknown_to_known_is_not_a_stock_change(self):
        import diff
        old = [{"id": "1", "title": "A", "price": "10", "available": ""},
               {"id": "2", "title": "B", "price": "10", "available": "true"}]
        new = [{"id": "1", "title": "A", "price": "10", "available": "true"},
               {"id": "2", "title": "B", "price": "10", "available": "false"}]
        ch = diff.diff_products(old, new)
        self.assertEqual(ch["BACK IN STOCK"], [])      # blank (unknown) -> true: no signal
        self.assertEqual(ch["SOLD OUT"], ["B"])        # true -> false: real signal


if __name__ == "__main__":
    unittest.main()
