"""D2C weekly diff: NEW / REMOVED / PRICE CHANGED / STOCK CHANGED / SOLD OUT."""
from __future__ import annotations

from datetime import date

from api_discover import to_number
from export import money


def _key(row: dict) -> str:
    return str(row.get("id") or row.get("handle") or row.get("title")).strip().lower()


def _pct(old: float, new: float) -> str:
    return f"{(new - old) / old * 100:+.0f}%" if old else "n/a"


def _truthy(v) -> bool:
    return str(v).strip().lower() in ("true", "1", "yes")


def _known(v) -> bool:
    return str(v).strip().lower() in ("true", "1", "yes", "false", "0", "no")


def diff_products(old: list[dict], new: list[dict]) -> dict[str, list[str]]:
    """Compare two product snapshots. Returns {section: [lines]}."""
    o, n = {_key(r): r for r in old}, {_key(r): r for r in new}
    out: dict[str, list[str]] = {"NEW": [], "REMOVED": [], "PRICE CHANGED": [], "STOCK CHANGED": [], "SOLD OUT": [],
                                 "BACK IN STOCK": []}
    for k in n.keys() - o.keys():
        out["NEW"].append(f"{n[k]['title']} @ {money(n[k].get('price'), n[k].get('currency'))}")
    for k in o.keys() - n.keys():
        out["REMOVED"].append(o[k]["title"])
    for k in o.keys() & n.keys():
        a, b = o[k], n[k]
        pa, pb = to_number(a.get("price")), to_number(b.get("price"))
        if pa is not None and pb is not None and pa != pb:
            cur = b.get("currency")
            out["PRICE CHANGED"].append(f"{b['title']}: {money(pa, cur)} -> {money(pb, cur)} ({_pct(pa, pb)})")
        sa, sb = to_number(a.get("stock")), to_number(b.get("stock"))
        if sa is not None and sb is not None and sa != sb:
            out["STOCK CHANGED"].append(f"{b['title']}: {sa:.0f} -> {sb:.0f}")
        if not (_known(a.get("available")) and _known(b.get("available"))):
            continue  # availability unknown on one side (e.g. Shopify's inline catalog): no stock signal
        if _truthy(a.get("available")) and not _truthy(b.get("available")):
            out["SOLD OUT"].append(b["title"])
        elif not _truthy(a.get("available")) and _truthy(b.get("available")):
            out["BACK IN STOCK"].append(b["title"])
    return {k: sorted(v) for k, v in out.items()}


def render_report(changes: dict[str, list[str]], title: str = "D2C weekly report") -> str:
    lines = [f"# {title} - {date.today().isoformat()}", ""]
    total = sum(len(v) for v in changes.values())
    lines.append(f"**{total} change(s) detected.**" if total else "No changes detected.")
    for section, items in changes.items():
        if items:
            lines += ["", f"## {section} ({len(items)})"] + [f"- {i}" for i in items]
    return "\n".join(lines) + "\n"
