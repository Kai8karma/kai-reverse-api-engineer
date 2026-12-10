"""Last-resort B2B fallback: parse pricing cards out of server-rendered HTML.

Only used when no JSON source (API, __NEXT_DATA__, window.__DATA__, JSON-LD)
exists - e.g. Webflow / WordPress pricing pages. Card detection is class/data-
attribute based, so it is heuristic: verify the output against the live page.
"""
from __future__ import annotations

import html as htmllib
import re

# An element that opens a pricing card: class token like pricing_card / plan-card / price-tier,
# or a data-plan / data-tier / data-card attribute.
CARD_OPEN_RE = re.compile(
    r'<(?:div|section|article|li)\b[^>]*?(?:'
    r'class="(?:[^"]*\s)?(?:pricing|price|plan|tier)[_-]?(?:card|tier|column|box|plan)s?(?:\s[^"]*)?"'
    r'|data-(?:plan|tier|card)="[^"]*")[^>]*>', re.I)
NAME_ATTR_RE = re.compile(r'data-(?:card|plan|tier)="([^"]+)"', re.I)
HEADING_RE = re.compile(r"<h[1-5][^>]*>(.*?)</h[1-5]>", re.S | re.I)
PRICE_RE = re.compile(r"(?:[$€£₹]\s?[\d,]+(?:\.\d+)?(?:\s?/\s?(?:mo|month|user|seat|yr|year))?|\bFree\b|\bCustom\b)", re.I)
LIST_ITEM_RE = re.compile(r"<li[^>]*>(.*?)</li>|<p[^>]*>(.*?)</p>", re.S | re.I)
CTA_RE = re.compile(r"<(?:a|button)\b[^>]*>(.*?)</(?:a|button)>", re.S | re.I)
CTA_WORDS = ("start", "trial", "demo", "buy", "contact", "get ", "sign up", "talk", "try", "upgrade")
DROP_BLOCKS_RE = re.compile(r"<(script|style|select|svg|noscript)\b.*?</\1>", re.S | re.I)
MAX_CARD_CHARS = 40000


def _text(fragment: str) -> str:
    return re.sub(r"\s+", " ", htmllib.unescape(re.sub(r"<[^>]+>", " ", fragment))).strip()


def _card_chunks(page: str) -> list[str]:
    starts = [m.start() for m in CARD_OPEN_RE.finditer(page)]
    return [page[s: (starts[i + 1] if i + 1 < len(starts) else s + MAX_CARD_CHARS)][:MAX_CARD_CHARS]
            for i, s in enumerate(starts)]


def _parse_card(chunk: str) -> dict | None:
    attr = NAME_ATTR_RE.search(chunk[:600])
    heading = HEADING_RE.search(chunk)
    name = (attr.group(1) if attr else "") or (_text(heading.group(1)) if heading else "")
    if not name or len(name) > 40:
        return None
    body = DROP_BLOCKS_RE.sub(" ", chunk)
    text = _text(body)
    after_name = text[text.find(name) + len(name):] if name in text else text
    price = PRICE_RE.search(after_name)
    if not price:
        return None
    features = []
    for li, p in LIST_ITEM_RE.findall(body):
        t = _text(li or p)
        if 2 < len(t) <= 90 and t not in features and not PRICE_RE.fullmatch(t):
            features.append(t)
    ctas = [_text(c) for c in CTA_RE.findall(body)]
    cta = next((c for c in ctas if any(w in c.lower() for w in CTA_WORDS)), None)
    low = text.lower()
    if "monthly only" in low:
        cycle = "monthly"
    elif "monthly" in low and ("annual" in low or "yearly" in low):
        cycle = "toggle (displayed price may be annual-billed)"
    else:
        cycle = None
    return {"name": name, "price": price.group(0), "features": features[:25], "cta_text": cta,
            "billing_cycle": cycle}


def plans_from_html(page: str) -> list[dict]:
    """Plan-like dicts from pricing cards in one HTML page ([] if none)."""
    plans, seen = [], set()
    for chunk in _card_chunks(page):
        card = _parse_card(chunk)
        if card and card["name"].lower() not in seen:
            seen.add(card["name"].lower())
            plans.append(card)
    return plans if len(plans) >= 2 else []  # one stray "card" is not a pricing table
