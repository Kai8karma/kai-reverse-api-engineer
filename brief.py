"""Daily competitor brief: snapshot every watchlist target, diff against its last snapshot, write one Markdown brief.

Watchlist = a folder of the same config.yaml files `run` uses (one per competitor, b2b or d2c).
Only what changed makes the brief. Every change gets Change / Impact / Response / Source.
Impact and Response come from fixed rules, not an LLM: same input, same brief.
It is intel, not instructions: nothing here acts on a change.
"""
from __future__ import annotations

import re
from datetime import date
from pathlib import Path

import b2b
import b2b_diff
import d2c
import diff
from export import B2B_COLUMNS, D2C_COLUMNS, read_csv, read_json, sibling, write_csv, write_json

STOCK_EXAMPLES = 5  # stock moves are noisy: one summary line, a few examples

# (impact, response) per diff section. PRICE CHANGED is split by direction below.
B2B_RULES = {
    "PRICE UP": ("Their buyers now pay more. The price gap moves in your favour.",
                 "Review open deals against them and lead on value. Don't raise to match without checking win rates."),
    "PRICE DOWN": ("Expect price pressure in head-to-head deals.",
                   "Give sales a value comparison before buyers ask. Check whether the cut is a promo or permanent."),
    "PRICE CHANGED": ("Pricing moved (not a plain number, e.g. custom or contact-sales).",
                      "Open the pricing page and check what the new terms mean for your deals."),
    "NEW PLAN ADDED": ("They are going after a new segment or price point.",
                       "Work out which of your segments the new plan targets and update the battlecard."),
    "PLAN REMOVED": ("Customers on that plan must move: a churn window opens.",
                     "Target their customers on the removed plan with a migration offer."),
    "FEATURE ADDED": ("A feature gap between you may have closed or opened.",
                      "Check whether you have it. Update the battlecard either way."),
    "FEATURE REMOVED": ("Value moved up-tier or was dropped.",
                        "If you still include it, say so in deals against them."),
    "LIMIT CHANGED": ("Usage caps moved, which changes their effective price.",
                      "Recompute their price per unit (seat, run, record) against yours."),
    "NEW CHANGELOG": ("New capability shipped.",
                      "Read it. If it overlaps your roadmap, flag it to product."),
    "HIRING SPIKE": ("They are investing in growth. Expect more aggressive GTM.",
                     "Check which teams are hiring (sales vs engineering) to read the direction."),
    "HIRING CHANGE": ("Headcount plan moved.", "Watch for a trend over the next few briefs before acting."),
    "PRICING PAGE CHANGED": ("The page changed even though no parsed field did.",
                             "Open the pricing page and look: copy, positioning or layout may have moved."),
}
D2C_RULES = {
    "PRICE UP": ("Price went up: you have room under their price.",
                 "Hold your price on the matching SKU and use the gap in ads."),
    "PRICE DOWN": ("Markdown or discount is live.",
                   "Decide: match, hold or bundle. Don't auto-match."),
    "PRICE CHANGED": ("Price moved.", "Check the product page before reacting."),
    "NEW": ("New product launched.", "Check how it sits against your range and price."),
    "REMOVED": ("Product discontinued. Its buyers need an alternative.",
                "Point your closest SKU at that demand."),
    "SOLD OUT": ("Supply gap: demand you can capture.", "Push your equivalent SKU while they are out."),
    "BACK IN STOCK": ("Supply is back.", "Expect competition on that SKU again."),
    "STOCK CHANGED": ("Inventory moved.", "No action unless a hero SKU is running low."),
}
PRIORITY = {"PRICE UP": 0, "PRICE DOWN": 0, "PLAN REMOVED": 0, "NEW PLAN ADDED": 0, "SOLD OUT": 0,
            "LIMIT CHANGED": 1, "FEATURE ADDED": 1, "FEATURE REMOVED": 1, "HIRING SPIKE": 1, "NEW CHANGELOG": 1,
            "NEW": 1, "REMOVED": 1, "BACK IN STOCK": 1}  # everything else: 2
PCT_RE = re.compile(r"\(([+-]\d+)%\)\s*$")
SLUG_RE = re.compile(r"[^a-z0-9]+")


def slug(name: str) -> str:
    return SLUG_RE.sub("-", name.lower()).strip("-") or "target"


def previous_snapshot(folder: Path, today: str) -> Path | None:
    """Latest dated CSV strictly before today (re-running on the same day overwrites today's)."""
    snaps = sorted(p for p in folder.glob("????-??-??.csv") if p.stem < today)
    return snaps[-1] if snaps else None


def _price_key(line: str, default: str = "PRICE CHANGED") -> str:
    m = PCT_RE.search(line)
    if not m:
        return default
    return "PRICE UP" if int(m.group(1)) > 0 else "PRICE DOWN"


def to_items(changes: dict, mode: str) -> list[dict]:
    """Diff output -> [{key, change, impact, response}], highest priority first."""
    rules = B2B_RULES if mode == "b2b" else D2C_RULES
    items = []
    for section, lines in changes.items():
        if not lines:
            continue
        if section == "STOCK CHANGED":
            more = f" (+{len(lines) - STOCK_EXAMPLES} more)" if len(lines) > STOCK_EXAMPLES else ""
            lines = [f"{len(lines)} SKU(s) changed stock: " + "; ".join(lines[:STOCK_EXAMPLES]) + more]
        for line in lines:
            key = _price_key(line) if section == "PRICE CHANGED" else section
            impact, response = rules.get(key, ("Changed.", "Review it."))
            items.append({"key": key, "change": line, "impact": impact, "response": response})
    return sorted(items, key=lambda i: PRIORITY.get(i["key"], 2))


def snapshot_target(cfg: dict, root: Path, today: str) -> dict:
    """Capture one target, save today's snapshot, diff against the previous one."""
    name = cfg.get("competitor_name") or "Competitor"
    mode = (cfg.get("mode") or "b2b").lower()
    urls = cfg.get("urls") or {}
    currency = cfg.get("currency", "USD")
    folder = root / slug(name)
    folder.mkdir(parents=True, exist_ok=True)
    out = folder / f"{today}.csv"
    prev = previous_snapshot(folder, today)

    if mode == "d2c":
        url = urls.get("collection") or urls.get("products") or next(iter(urls.values()), None)
        rows, src = d2c.products_from_har(cfg["har"], currency) if cfg.get("har") else d2c.products_from_url(url, currency)
        if not rows:
            raise RuntimeError("no products found")
        write_csv(rows, str(out), D2C_COLUMNS)
        changes = diff.diff_products(read_csv(str(prev)), read_csv(str(out))) if prev else None
        source = url or src
    else:
        url = urls.get("pricing")
        prev_sig_path = sibling(str(prev), ".signals.json") if prev else None
        prev_sig = read_json(prev_sig_path) if prev_sig_path and Path(prev_sig_path).exists() else None
        rows, sig = b2b.extract_from_har(cfg.get("har") or b2b.har_from_url(url, urls), name, currency, prev_sig)
        if not rows:
            raise RuntimeError("no pricing plans found")
        write_csv(rows, str(out), B2B_COLUMNS)
        write_json(sig, sibling(str(out), ".signals.json"))
        changes = b2b_diff.diff_b2b(read_csv(str(prev)), read_csv(str(out)), prev_sig, sig) if prev else None
        source = url or rows[0].get("source_url")

    return {"name": name, "mode": mode, "source": source, "count": len(rows),
            "previous": prev.stem if prev else None,
            "items": to_items(changes, mode) if changes else []}


def render_brief(results: list[dict], failures: list[tuple[str, str]], today: str) -> str:
    changed = [r for r in results if r["items"]]
    baseline = [r for r in results if r["previous"] is None]
    quiet = [r for r in results if r["previous"] and not r["items"]]
    total = sum(len(r["items"]) for r in changed)
    lines = [f"# Daily Competitor Brief - {today}", "",
             f"_{len(results) + len(failures)} target(s) - {total} change(s). "
             "Intel, not instructions: every response needs a human yes._"]
    if not total:
        lines += ["", "**Nothing changed since the last snapshot.**"]
    for r in changed:
        lines += ["", f"## {r['name']} ({r['mode']}) - vs {r['previous']}"]
        for n, i in enumerate(r["items"], 1):
            lines += ["", f"### {n}. {i['key']}: {i['change']}",
                      f"- **Impact:** {i['impact']}",
                      f"- **Response:** {i['response']}",
                      f"- **Source:** {r['source']}"]
    if baseline:
        lines += ["", "## Baseline saved (changes start next run)"]
        lines += [f"- {r['name']} ({r['mode']}): {r['count']} {'plans' if r['mode'] == 'b2b' else 'products'}"
                  for r in baseline]
    if quiet:
        lines += ["", "## No change"] + [f"- {r['name']} (vs {r['previous']})" for r in quiet]
    if failures:
        lines += ["", "## Failed (check these by hand)"] + [f"- {n}: {e}" for n, e in failures]
    return "\n".join(lines) + "\n"


def run_brief(configs: list[dict], root: str = "snapshots", out_dir: str = "briefs",
              today: str | None = None) -> tuple[str, str]:
    """Run every target. One failing target never kills the brief. Returns (brief_path, markdown)."""
    today = today or date.today().isoformat()
    results, failures = [], []
    for cfg in configs:
        try:
            results.append(snapshot_target(cfg, Path(root), today))
        except (Exception, SystemExit) as e:  # noqa: BLE001 - report and keep going
            failures.append((cfg.get("competitor_name") or "Competitor", f"{type(e).__name__}: {e}"))
    text = render_brief(results, failures, today)
    path = Path(out_dir) / f"{today}.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return str(path), text
