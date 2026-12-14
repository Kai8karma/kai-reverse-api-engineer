"""Daily brief: baseline, change detection across days, rules, failure isolation. Offline (HAR fixtures)."""
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import brief  # noqa: E402
from export import B2B_COLUMNS, D2C_COLUMNS, read_csv, write_csv  # noqa: E402

B2B = {"competitor_name": "AcmeCRM", "mode": "b2b", "har": str(ROOT / "tests" / "sample-b2b.har")}
D2C = {"competitor_name": "Shoe Store", "mode": "d2c", "har": str(ROOT / "tests" / "sample-d2c.har")}


def tamper(path: Path, columns: list[str], fn) -> None:
    rows = read_csv(str(path))
    fn(rows)
    write_csv(rows, str(path), columns)


class TestBrief(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.snaps, self.out = Path(self.tmp.name, "snapshots"), Path(self.tmp.name, "briefs")

    def tearDown(self):
        self.tmp.cleanup()

    def run_day(self, day, configs=(B2B, D2C)):
        return brief.run_brief(list(configs), str(self.snaps), str(self.out), today=day)

    def test_first_run_is_baseline_only(self):
        path, text = self.run_day("2026-12-09")
        self.assertTrue(Path(path).exists())
        self.assertIn("Baseline saved", text)
        self.assertIn("Nothing changed", text)
        self.assertTrue((self.snaps / "acmecrm" / "2026-12-09.csv").exists())
        self.assertTrue((self.snaps / "acmecrm" / "2026-12-09.signals.json").exists())

    def test_second_day_reports_changes_with_impact_and_response(self):
        self.run_day("2026-12-09")
        # Day 1 had a cheaper plan and an extra product -> day 2 (real fixture) shows a price rise + removal.
        day1 = self.snaps / "acmecrm" / "2026-12-09.csv"
        first_plan = read_csv(str(day1))[0]["plan_name"]

        def cheaper(rows):
            rows[0]["monthly_price"] = str(float(rows[0]["monthly_price"] or 0) / 2 or 1)
        tamper(day1, B2B_COLUMNS, cheaper)
        tamper(self.snaps / "shoe-store" / "2026-12-09.csv", D2C_COLUMNS,
               lambda rows: rows.append({**rows[0], "id": "gone-1", "title": "Retired Runner"}))

        _, text = self.run_day("2026-12-10")
        self.assertIn("## AcmeCRM (b2b) - vs 2026-12-09", text)
        self.assertIn(f"PRICE UP: {first_plan}", text)
        self.assertIn("REMOVED: Retired Runner", text)
        for label in ("**Impact:**", "**Response:**", "**Source:**"):
            self.assertIn(label, text)
        self.assertIn("Intel, not instructions", text)

    def test_unchanged_target_listed_as_no_change(self):
        self.run_day("2026-12-09")
        _, text = self.run_day("2026-12-10")
        self.assertIn("## No change", text)
        self.assertIn("- AcmeCRM (vs 2026-12-09)", text)

    def test_empty_fields_are_not_changes(self):
        # Pricing cards with no annual price (Clay on 2026-12-14): None today vs "" from yesterday's CSV.
        html = ('<main><div class="pricing_card"><h3>Free</h3><div>Free</div><ul><li>A</li></ul></div>'
                '<div class="pricing_card"><h3>Pro</h3><div>$50/mo</div><ul><li>B</li></ul></div></main>')
        har = {"log": {"entries": [{"request": {"url": "https://x.test/pricing", "headers": []},
                                    "response": {"content": {"mimeType": "text/html", "text": html}}}]}}
        cfg = {"competitor_name": "Cards Co", "mode": "b2b", "har": har}
        self.run_day("2026-12-09", (cfg,))
        _, text = self.run_day("2026-12-10", (cfg,))
        self.assertIn("Nothing changed", text)
        self.assertNotIn("n/a -> n/a", text)

    def test_same_day_rerun_diffs_against_previous_day(self):
        self.run_day("2026-12-09")
        self.run_day("2026-12-10")
        _, text = self.run_day("2026-12-10")
        self.assertIn("vs 2026-12-09", text)

    def test_one_failing_target_does_not_kill_the_brief(self):
        bad = {"competitor_name": "Broken", "mode": "b2b", "har": str(ROOT / "tests" / "missing.har")}
        _, text = self.run_day("2026-12-09", (B2B, bad))
        self.assertIn("## Failed", text)
        self.assertIn("Broken:", text)
        self.assertIn("AcmeCRM (b2b)", text)

    def test_rules_split_price_direction_and_priority(self):
        items = brief.to_items({"NEW CHANGELOG": ["2026-12-01: SSO"],
                                "PRICE CHANGED": ["Pro: $50 -> $40 (-20%)", "Ent: custom -> $900"]}, "b2b")
        self.assertEqual([i["key"] for i in items], ["PRICE DOWN", "NEW CHANGELOG", "PRICE CHANGED"])

    def test_stock_noise_collapsed_to_one_line(self):
        items = brief.to_items({"STOCK CHANGED": [f"SKU {n}: 5 -> 4" for n in range(12)]}, "d2c")
        self.assertEqual(len(items), 1)
        self.assertIn("12 SKU(s) changed stock", items[0]["change"])
        self.assertIn("(+7 more)", items[0]["change"])


if __name__ == "__main__":
    unittest.main()
