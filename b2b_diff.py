"""B2B weekly diff -> b2b_weekly_report.md

Sections: PRICE CHANGED, NEW PLAN ADDED, PLAN REMOVED, FEATURE ADDED/REMOVED,
LIMIT CHANGED, NEW CHANGELOG, HIRING SPIKE.
"""
from __future__ import annotations

from datetime import date

from api_discover import to_number
from export import money

HIRING_SPIKE_PCT = 0.25   # +25% open roles ...
HIRING_SPIKE_MIN = 3      # ... and at least +3 roles


def _features(row: dict) -> set[str]:
    return {f.strip() for f in (row.get("features_list") or "").split("|") if f.strip()}


def _limits(row: dict) -> dict[str, str]:
    out = {}
    for part in (row.get("limits") or "").split(";"):
        if "=" in part:
            k, v = part.split("=", 1)
            out[k.strip()] = v.strip()
    if row.get("seats_included") not in (None, ""):
        out.setdefault("seats", str(row["seats_included"]))
    return out


def _price_line(plan: str, field: str, a: dict, b: dict) -> str | None:
    old, new = a.get(field), b.get(field)
    if str(old) == str(new):
        return None
    cur = b.get("currency") or "USD"
    label = "" if field == "monthly_price" else " (annual, per month)"
    o, n = to_number(old), to_number(new)
    if o is not None and n is not None:
        if o == n:
            return None
        pct = f" ({(n - o) / o * 100:+.0f}%)" if o else ""
        return f"{plan}{label}: {money(o, cur)} -> {money(n, cur)}{pct}"
    return f"{plan}{label}: {money(old, cur)} -> {money(new, cur)}"


def _compare_plan(name: str, a: dict, b: dict, out: dict) -> None:
    for field in ("monthly_price", "annual_price_per_month"):
        if line := _price_line(name, field, a, b):
            out["PRICE CHANGED"].append(line)
    fa, fb = _features(a), _features(b)
    out["FEATURE ADDED"] += [f'{name} added "{f}"' for f in sorted(fb - fa)]
    out["FEATURE REMOVED"] += [f'{name} removed "{f}"' for f in sorted(fa - fb)]
    la, lb = _limits(a), _limits(b)
    for k in sorted(la.keys() | lb.keys()):
        if la.get(k) != lb.get(k):
            out["LIMIT CHANGED"].append(f"{name}: {la.get(k, 'none')} {k} -> {lb.get(k, 'none')} {k}")


def _signal_changes(old_sig: dict, new_sig: dict, out: dict) -> None:
    seen = {(i.get("date"), i.get("title")) for i in old_sig.get("changelog_items", [])}
    for item in new_sig.get("changelog_items", []):
        if (item.get("date"), item.get("title")) not in seen:
            out["NEW CHANGELOG"].append(f"{item.get('date')}: {item.get('title')}")
    o, n = old_sig.get("careers_count"), new_sig.get("careers_count")
    if isinstance(o, int) and isinstance(n, int) and n != o:
        spike = n - o >= HIRING_SPIKE_MIN and (o == 0 or (n - o) / o >= HIRING_SPIKE_PCT)
        key = "HIRING SPIKE" if spike else "HIRING CHANGE"
        out[key].append(f"Open roles: {o} -> {n} ({n - o:+d})")
    if new_sig.get("pricing_page_changed"):
        out["PRICING PAGE CHANGED"].append("pricing hash differs from previous capture")


def diff_b2b(old: list[dict], new: list[dict], old_sig: dict | None = None, new_sig: dict | None = None) -> dict:
    """Compare two weekly plan snapshots (+ optional signals). Returns {section: [lines]}."""
    out: dict[str, list[str]] = {k: [] for k in (
        "PRICE CHANGED", "NEW PLAN ADDED", "PLAN REMOVED", "FEATURE ADDED", "FEATURE REMOVED", "LIMIT CHANGED",
        "NEW CHANGELOG", "HIRING SPIKE", "HIRING CHANGE", "PRICING PAGE CHANGED")}
    o = {r["plan_name"].strip().lower(): r for r in old}
    n = {r["plan_name"].strip().lower(): r for r in new}
    for k in sorted(n.keys() - o.keys()):
        out["NEW PLAN ADDED"].append(f"{n[k]['plan_name']} @ {money(n[k].get('monthly_price'), n[k].get('currency'))}")
    for k in sorted(o.keys() - n.keys()):
        out["PLAN REMOVED"].append(o[k]["plan_name"])
    for k in sorted(o.keys() & n.keys()):
        _compare_plan(n[k]["plan_name"], o[k], n[k], out)
    if old_sig and new_sig:
        _signal_changes(old_sig, new_sig, out)
    return out


def render_report(changes: dict, company: str = "", old_label: str = "week 1", new_label: str = "week 2") -> str:
    total = sum(len(v) for v in changes.values())
    head = f"# B2B competitor weekly report{' - ' + company if company else ''}"
    lines = [head, "", f"_{old_label} vs {new_label} - generated {date.today().isoformat()}_", "",
             f"**{total} change(s) detected.**" if total else "No changes detected."]
    for section, items in changes.items():
        if items:
            lines += ["", f"## {section}"] + [f"- {i}" for i in items]
    return "\n".join(lines) + "\n"
