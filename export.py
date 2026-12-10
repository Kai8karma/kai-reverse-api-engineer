"""CSV / JSON / Markdown writers and readers."""
from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import Any

D2C_COLUMNS = ["id", "title", "handle", "price", "compare_at_price", "currency", "variants_count", "stock",
               "available", "image_url", "product_url", "fetched_at"]
B2B_COLUMNS = ["company", "plan_name", "monthly_price", "annual_price_per_month", "currency", "billing_cycle",
               "seats_included", "limits", "features_list", "cta_text", "has_free_trial", "has_free_plan",
               "fetched_at", "source_url"]


def _cell(v: Any) -> Any:
    if isinstance(v, bool):
        return str(v).lower()
    if isinstance(v, float) and v.is_integer():
        return int(v)
    return "" if v is None else v


def write_csv(rows: list[dict], path: str, columns: list[str]) -> str:
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=columns, extrasaction="ignore")
        w.writeheader()
        for r in rows:
            w.writerow({c: _cell(r.get(c)) for c in columns})
    return path


def read_csv(path: str) -> list[dict]:
    with open(path, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def write_json(obj: Any, path: str) -> str:
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text(json.dumps(obj, indent=2, default=str), encoding="utf-8")
    return path


def read_json(path: str) -> Any:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def sibling(path: str, suffix: str) -> str:
    """products.csv + '.json' -> products.json ; b2b.csv + '.signals.json' -> b2b.signals.json"""
    p = Path(path)
    return str(p.with_name(p.stem + suffix))


def write_markdown(text: str, path: str) -> str:
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text(text, encoding="utf-8")
    return path


CURRENCY_SYMBOLS = {"USD": "$", "EUR": "€", "GBP": "£", "INR": "₹", "JPY": "¥", "AUD": "A$", "CAD": "C$"}


def money(value: Any, currency: str = "USD") -> str:
    """Format 49.0 -> '$49', 'Custom' -> 'Custom'."""
    try:
        num = float(value)
    except (TypeError, ValueError):
        return str(value) if value not in (None, "") else "n/a"
    sym = CURRENCY_SYMBOLS.get((currency or "USD").upper(), (currency or "") + " ")
    return f"{sym}{num:,.0f}" if num.is_integer() else f"{sym}{num:,.2f}"
