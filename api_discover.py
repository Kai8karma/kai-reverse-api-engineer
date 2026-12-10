"""Find the hidden JSON APIs inside a HAR and rank them.

Also holds the small shared helpers (HAR loading, JSON extraction, dotted-path
lookup, number parsing) that d2c.py / b2b.py / client_gen.py reuse.
"""
from __future__ import annotations

import base64
import json
import re
from pathlib import Path
from typing import Any, Iterator

NOISE_EXTENSIONS = (".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg", ".ico", ".css", ".js", ".mjs",
                    ".woff", ".woff2", ".ttf", ".map")
NOISE_HOSTS = ("analytics", "googletagmanager", "gtm.", "/gtm", "facebook", "google-analytics", "doubleclick",
               "sentry", "hotjar", "segment.", "mixpanel", "intercom", "clarity.ms", "hubspot", "linkedin.com/px")

TITLE_KEYS = ("title", "name", "plan_name", "planName", "label")
PRICE_KEYS = ("price", "amount", "prices", "pricing", "monthly_price", "monthlyPrice", "price_monthly", "cost")
D2C_KEYS = ("variants", "inventory", "inventory_quantity", "stock", "is_in_stock", "available")
B2B_KEYS = ("plans", "features", "limits", "seats", "tiers", "quotas")
PATH_HINTS = ("/api/", "/products", "/pricing", "/plans", "graphql")


# ---------------------------------------------------------------- shared helpers
def load_har(har: str | dict) -> dict:
    """Load a HAR from a path or pass through an already-parsed dict."""
    if isinstance(har, dict):
        return har
    return json.loads(Path(har).read_text(encoding="utf-8", errors="replace"))


def entry_text(entry: dict) -> str:
    """Return the decoded response body of a HAR entry ('' if missing)."""
    content = entry.get("response", {}).get("content", {}) or {}
    text = content.get("text") or ""
    if content.get("encoding") == "base64" and text:
        try:
            text = base64.b64decode(text).decode("utf-8", errors="replace")
        except Exception:
            return ""
    return text


def entry_mime(entry: dict) -> str:
    return (entry.get("response", {}).get("content", {}) or {}).get("mimeType", "") or ""


def iter_entries(har: str | dict) -> Iterator[tuple[str, str, str]]:
    """Yield (url, mimeType, body_text) for every HAR entry."""
    for e in load_har(har).get("log", {}).get("entries", []):
        yield e.get("request", {}).get("url", ""), entry_mime(e), entry_text(e)


def iter_json(har: str | dict) -> Iterator[tuple[str, Any]]:
    """Yield (url, parsed_json) for every non-noise JSON response."""
    for url, mime, text in iter_entries(har):
        if is_noise(url, mime) or "json" not in mime.lower():
            continue
        try:
            yield url, json.loads(text)
        except (ValueError, TypeError):
            continue


def pick(d: Any, *paths: str, default: Any = None) -> Any:
    """Return the first non-empty value found at any dotted path (e.g. 'price.amount')."""
    for path in paths:
        cur = d
        for part in path.split("."):
            if isinstance(cur, dict) and part in cur:
                cur = cur[part]
            elif isinstance(cur, list) and part.isdigit() and int(part) < len(cur):
                cur = cur[int(part)]
            else:
                cur = None
                break
        if cur not in (None, "", [], {}):
            return cur
    return default


def to_number(value: Any) -> float | None:
    """Parse 49, '49', '$49.00', '1,299' -> float. Returns None if not numeric."""
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        m = re.search(r"-?\d[\d,]*\.?\d*", value)
        if m:
            try:
                return float(m.group(0).replace(",", ""))
            except ValueError:
                return None
    return None


def find_object_lists(data: Any, depth: int = 0) -> Iterator[list[dict]]:
    """Yield every list of dicts nested anywhere in a JSON document."""
    if depth > 8:
        return
    if isinstance(data, list):
        if data and all(isinstance(x, dict) for x in data):
            yield data
        for x in data:
            yield from find_object_lists(x, depth + 1)
    elif isinstance(data, dict):
        for v in data.values():
            yield from find_object_lists(v, depth + 1)


def json_path_to(data: Any, target: list, path: str = "") -> str | None:
    """Return the dotted path where `target` (by identity) lives in `data`."""
    if data is target:
        return path
    if isinstance(data, dict):
        for k, v in data.items():
            found = json_path_to(v, target, f"{path}.{k}" if path else k)
            if found is not None:
                return found
    elif isinstance(data, list):
        for i, v in enumerate(data):
            found = json_path_to(v, target, f"{path}.{i}" if path else str(i))
            if found is not None:
                return found
    return None


# ---------------------------------------------------------------- discovery
def is_noise(url: str, mime: str = "") -> bool:
    """True for static assets and analytics/tracking calls."""
    low = url.lower().split("?")[0]
    if low.endswith(NOISE_EXTENSIONS):
        return True
    if any(h in url.lower() for h in NOISE_HOSTS):
        return True
    return mime.startswith(("image/", "font/", "text/css")) or "javascript" in mime


def _has_any(item: dict, keys: tuple) -> bool:
    return any(k in item for k in keys)


def score_response(url: str, data: Any) -> tuple[int, int, list[str]]:
    """Score one JSON response. Returns (score, item_count, reasons)."""
    score, reasons = 0, []
    if any(h in url.lower() for h in PATH_HINTS):
        score += 10
        reasons.append("api-ish path")
    best = max(find_object_lists(data), key=len, default=[])
    count = len(best)
    if best:
        sample = best[0]
        if _has_any(sample, TITLE_KEYS) and (_has_any(sample, PRICE_KEYS) or pick(sample, "variants.0.price") is not None):
            score += 10
            reasons.append("objects with name+price")
        if _has_any(sample, D2C_KEYS) or _has_any(sample, B2B_KEYS):
            score += 5
            reasons.append("variants/inventory or plans/features/limits")
        if count > 3:
            score += 5
            reasons.append(f"list of {count}")
    if isinstance(data, dict) and _has_any(data, B2B_KEYS) and "plans/features/limits" not in " ".join(reasons):
        score += 5
        reasons.append("top-level plans/features")
    return score, count, reasons


def count_noise(har_path: str | dict) -> int:
    """How many HAR entries were dropped as assets/analytics/non-JSON."""
    return sum(1 for url, mime, _ in iter_entries(har_path) if is_noise(url, mime) or "json" not in mime.lower())


def discover_apis(har_path: str | dict) -> list[dict]:
    """Rank every JSON API in a HAR. Highest score first."""
    ranked = []
    for url, data in iter_json(har_path):
        score, count, reasons = score_response(url, data)
        ranked.append({"url": url, "score": score, "items": count, "reasons": reasons, "data": data})
    ranked.sort(key=lambda r: (r["score"], r["items"]), reverse=True)
    return ranked


def print_ranking(ranked: list[dict], limit: int = 15) -> None:
    if not ranked:
        print("No JSON APIs found (after filtering assets + analytics).")
        return
    print(f"{'#':>2}  {'score':>5}  {'items':>5}  url")
    for i, r in enumerate(ranked[:limit], 1):
        print(f"{i:>2}  {r['score']:>5}  {r['items']:>5}  {r['url']}")
        if r["reasons"]:
            print(f"{'':>17}  -> {', '.join(r['reasons'])}")
