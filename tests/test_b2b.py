"""B2B extraction, source fallbacks, signals, weekly diff and config tests."""
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import b2b  # noqa: E402
import b2b_diff  # noqa: E402
from export import read_csv, read_json  # noqa: E402
from main import load_config  # noqa: E402

HAR = str(ROOT / "tests" / "sample-b2b.har")
EX = ROOT / "examples"


def html_har(url: str, html: str) -> dict:
    return {"log": {"entries": [{"request": {"url": url, "headers": []},
                                 "response": {"content": {"mimeType": "text/html", "text": html}}}]}}


class TestB2BExtract(unittest.TestCase):
    def setUp(self):
        self.rows, self.signals = b2b.extract_from_har(HAR, company="AcmeCRM")
        self.by = {r["plan_name"]: r for r in self.rows}

    def test_three_plans_with_prices(self):
        self.assertEqual(list(self.by), ["Starter", "Growth", "Enterprise"])
        self.assertEqual(self.by["Starter"]["monthly_price"], 49)
        self.assertEqual(self.by["Growth"]["monthly_price"], 99)
        self.assertEqual(self.by["Enterprise"]["monthly_price"], "Custom")

    def test_fields(self):
        g = self.by["Growth"]
        self.assertIn("Salesforce sync", g["features_list"])
        self.assertEqual((g["annual_price_per_month"], g["seats_included"], g["currency"]), (79, 10, "USD"))
        self.assertIn("contacts=10000", g["limits"])
        self.assertTrue(g["has_free_trial"])
        self.assertFalse(self.by["Enterprise"]["has_free_trial"])
        self.assertEqual(self.by["Enterprise"]["cta_text"], "Talk to sales")
        self.assertFalse(g["has_free_plan"])

    def test_signals(self):
        self.assertEqual(self.signals["careers_count"], 4)
        self.assertEqual(len(self.signals["changelog_items"]), 5)
        self.assertEqual(self.signals["changelog_items"][0]["title"], "AI email writer GA")
        self.assertFalse(self.signals["pricing_page_changed"])
        _, again = b2b.extract_from_har(HAR, previous_signals={"pricing_hash": "different"})
        self.assertTrue(again["pricing_page_changed"])


class TestB2BFallbacks(unittest.TestCase):
    def test_next_data(self):
        blob = {"props": {"pageProps": {"tiers": [
            {"name": "Free", "price": 0, "features": ["1 user"]},
            {"name": "Pro", "price": {"monthly": 20, "annual": 16}, "features": [{"name": "SSO"}]}]}}}
        html = f'<script id="__NEXT_DATA__" type="application/json">{json.dumps(blob)}</script>'
        rows, sig = b2b.extract_from_har(html_har("https://x.test/pricing", html))
        self.assertEqual(sig["pricing_source"], "__NEXT_DATA__")
        self.assertEqual([r["monthly_price"] for r in rows], [0, 20])
        self.assertEqual(rows[1]["annual_price_per_month"], 16)
        self.assertTrue(rows[0]["has_free_plan"])

    def test_jsonld(self):
        ld = {"@type": "Product", "name": "X", "offers": [{"@type": "Offer", "name": "Team", "price": "15",
                                                            "priceCurrency": "EUR"}]}
        html = f'<script type="application/ld+json">{json.dumps(ld)}</script>'
        rows, sig = b2b.extract_from_har(html_har("https://x.test/pricing", html))
        self.assertEqual(sig["pricing_source"], "JSON-LD")
        self.assertEqual((rows[0]["plan_name"], rows[0]["monthly_price"], rows[0]["currency"]), ("Team", 15, "EUR"))


class TestHtmlFallbacks(unittest.TestCase):
    CARDS = """<main>
      <div class="pricing_card" data-card="Free"><h3>Free</h3><div>Free</div>
        <ul><li>Unlimited seats</li><li>100 credits/mo</li></ul><a href="/s">Start for free</a></div>
      <div class="pricing_card"><h3>Pro</h3><div class="price_tag">Monthly only</div><div>$50/mo</div>
        <select><option>$999/mo</option></select><ul><li>Webhooks</li></ul><a href="/t">Start 14-day trial</a></div>
      <div class="pricing_card"><h3>Enterprise</h3><div>Custom</div><ul><li>SSO / SAML</li></ul>
        <a href="/d">Get a demo</a></div></main>"""

    def test_pricing_cards(self):
        rows, sig = b2b.extract_from_har(html_har("https://x.test/pricing", self.CARDS))
        self.assertEqual(sig["pricing_source"], "html-cards")
        by = {r["plan_name"]: r for r in rows}
        self.assertEqual((by["Free"]["monthly_price"], by["Pro"]["monthly_price"], by["Enterprise"]["monthly_price"]),
                         (0, 50, "Custom"))
        self.assertEqual(by["Pro"]["billing_cycle"], "monthly")
        self.assertTrue(by["Pro"]["has_free_trial"])
        self.assertTrue(by["Free"]["has_free_plan"])
        self.assertEqual(by["Enterprise"]["features_list"], "SSO / SAML")

    def test_single_card_is_not_a_pricing_table(self):
        html = '<div class="plan-card"><h3>Pro</h3><div>$9/mo</div></div>'
        self.assertEqual(b2b.extract_from_har(html_har("https://x.test/", html))[0], [])

    def test_html_changelog(self):
        page = ("<main><div><p>Dec 07, 2026</p><h3>Roundup week of November 30, 2026</h3></div>"
                "<div><p>2026-11-30</p><h2>Agent plugin</h2></div></main>")
        items = b2b.changelog_from_html(page)
        self.assertEqual(items, [{"date": "2026-12-07", "title": "Roundup week of November 30, 2026"},
                                 {"date": "2026-11-30", "title": "Agent plugin"}])


class TestB2BDiff(unittest.TestCase):
    def test_example_weeks(self):
        ch = b2b_diff.diff_b2b(read_csv(EX / "week1-b2b.csv"), read_csv(EX / "week2-b2b.csv"),
                               read_json(EX / "week1-b2b.signals.json"), read_json(EX / "week2-b2b.signals.json"))
        self.assertIn("Growth: $99 -> $129 (+30%)", ch["PRICE CHANGED"])
        self.assertIn('Growth added "SSO / SAML"', ch["FEATURE ADDED"])
        self.assertIn("Starter: 3 seats -> 2 seats", ch["LIMIT CHANGED"])
        self.assertEqual(len(ch["NEW CHANGELOG"]), 2)
        self.assertEqual(ch["HIRING SPIKE"], ["Open roles: 4 -> 11 (+7)"])

    def test_plan_added_removed(self):
        a = [{"plan_name": "Pro", "monthly_price": "20"}]
        b = [{"plan_name": "Team", "monthly_price": "30"}]
        ch = b2b_diff.diff_b2b(a, b)
        self.assertEqual(ch["PLAN REMOVED"], ["Pro"])
        self.assertTrue(ch["NEW PLAN ADDED"][0].startswith("Team"))


class TestConfig(unittest.TestCase):
    def test_example_configs_parse(self):
        cfg = load_config(str(ROOT / "config.example-b2b.yaml"))
        self.assertEqual(cfg["mode"], "b2b")
        self.assertTrue(cfg["urls"]["pricing"].endswith("/pricing"))
        self.assertEqual(load_config(str(ROOT / "config.example-d2c.yaml"))["mode"], "d2c")

    def test_fallback_parser_without_pyyaml(self):
        import builtins
        real_import = builtins.__import__

        def no_yaml(name, *a, **k):
            if name == "yaml":
                raise ImportError
            return real_import(name, *a, **k)

        builtins.__import__ = no_yaml
        try:
            with tempfile.NamedTemporaryFile("w", suffix=".yaml", delete=False) as f:
                f.write('competitor_name: "Acme"  # note\nmode: "b2b"\nurls:\n  pricing: "https://a.test/pricing"\n')
            cfg = load_config(f.name)
        finally:
            builtins.__import__ = real_import
        self.assertEqual(cfg, {"competitor_name": "Acme", "mode": "b2b", "urls": {"pricing": "https://a.test/pricing"}})


if __name__ == "__main__":
    unittest.main()
