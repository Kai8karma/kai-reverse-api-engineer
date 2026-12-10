"""MODE 2 - B2B / SaaS: pricing plans + changelog + hiring signals from a HAR.

Source priority for pricing (first hit wins):
  1. /api/pricing or /api/plans style JSON
  2. __NEXT_DATA__ blob in HTML
  3. window.__DATA__ blob in HTML
  4. JSON-LD offers in HTML
  5. fallback: any plan-shaped list in any HAR JSON
  6. last resort: pricing cards in server-rendered HTML (html_cards.py)
"""
from __future__ import annotations

import hashlib
import json
import re
import sys
import tempfile
from datetime import datetime, timezone
from urllib.parse import urlparse

from api_discover import find_object_lists, is_noise, iter_entries, iter_json, pick, to_number
from html_cards import changelog_from_html, plans_from_html
from har_capture import capture_har, fetch_pages_as_har, playwright_available

PRICING_URL_RE = re.compile(r"/api/.*(pricing|plans?)|/(pricing|plans?)(\.json|/|\?|$)", re.I)
CHANGELOG_URL_RE = re.compile(r"changelog|/updates|release-?notes|/releases", re.I)
CAREERS_URL_RE = re.compile(r"careers|/jobs|greenhouse|lever\.co|ashbyhq|workable|recruitee", re.I)
NEXT_DATA_RE = re.compile(r'<script[^>]+id="__NEXT_DATA__"[^>]*>(.*?)</script>', re.S)
WINDOW_DATA_RE = re.compile(r"window\.__DATA__\s*=\s*(\{.*?\})\s*;?\s*</script>", re.S)
JSONLD_RE = re.compile(r'<script[^>]+type="application/ld\+json"[^>]*>(.*?)</script>', re.S)

PLAN_NAME_KEYS = ("plan_name", "planName", "name", "title", "label", "tier")
PLAN_SIGNAL_KEYS = ("price", "prices", "pricing", "amount", "monthly_price", "monthlyPrice", "price_monthly",
                    "features", "limits", "seats", "cta", "unit_amount", "price_cents", "monthly")
DATE_KEYS = ("date", "published_at", "publishedAt", "created_at", "createdAt", "released_at", "releasedAt",
             "updated_at", "updatedAt")
CUSTOM_WORDS = ("custom", "contact", "talk to", "let's talk", "quote", "sales")


def now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def company_from_url(url: str) -> str:
    host = urlparse(url).netloc.lower().removeprefix("www.")
    return host.split(".")[0].replace("-", " ").title() if host else "Unknown"


# ---------------------------------------------------------------- locate plan lists
def find_plan_list(data) -> list[dict]:
    """Best list of plan-like dicts in a JSON doc ([] if none)."""
    best, best_score = [], 0
    for lst in find_object_lists(data):
        s = lst[0]
        if not any(k in s for k in PLAN_NAME_KEYS):
            continue
        score = sum(1 for k in PLAN_SIGNAL_KEYS if k in s)
        if score >= 1 and (score, len(lst)) > (best_score, len(best)):
            best, best_score = lst, score
    return best


def _jsonld_offers(doc) -> list[dict]:
    """Turn schema.org Offer objects into plan-like dicts."""
    out = []
    docs = doc if isinstance(doc, list) else [doc]
    for d in docs:
        if not isinstance(d, dict):
            continue
        offers = d.get("offers") or []
        if isinstance(offers, dict):
            offers = offers.get("offers") or [offers]
        for o in offers:
            if isinstance(o, dict) and o.get("name"):
                out.append({"name": o["name"], "price": o.get("price"), "currency": o.get("priceCurrency"),
                            "features": o.get("description", "").split("|") if o.get("description") else []})
    return out


def _html_blobs(har) -> list[tuple[str, str, object]]:
    """Yield (source_kind, url, parsed_json) for blobs embedded in HTML responses."""
    blobs = []
    for url, mime, text in iter_entries(har):
        if "html" not in mime or is_noise(url, mime):
            continue
        for kind, rx in (("__NEXT_DATA__", NEXT_DATA_RE), ("window.__DATA__", WINDOW_DATA_RE), ("JSON-LD", JSONLD_RE)):
            for m in rx.finditer(text):
                try:
                    blobs.append((kind, url, json.loads(m.group(1))))
                except ValueError:
                    continue
    return blobs


def locate_plans(har) -> tuple[list[dict], str, str, object]:
    """Return (raw_plans, source_kind, source_url, containing_doc) using the priority order."""
    json_docs = list(iter_json(har))
    for url, data in json_docs:  # 1. dedicated pricing API
        if PRICING_URL_RE.search(url) and (plans := find_plan_list(data)):
            return plans, "pricing-api", url, data
    blobs = _html_blobs(har)
    for kind in ("__NEXT_DATA__", "window.__DATA__"):  # 2 + 3
        for k, url, data in blobs:
            if k == kind and not CHANGELOG_URL_RE.search(url) and (plans := find_plan_list(data)):
                return plans, kind, url, data
    for k, url, data in blobs:  # 4. JSON-LD
        if k == "JSON-LD" and (plans := _jsonld_offers(data)):
            return plans, "JSON-LD", url, data
    for url, data in json_docs:  # 5. any plan-shaped JSON
        if not (CHANGELOG_URL_RE.search(url) or CAREERS_URL_RE.search(url)) and (plans := find_plan_list(data)):
            return plans, "har-json-fallback", url, data
    for url, mime, text in iter_entries(har):  # 6. HTML pricing cards (last resort)
        if "html" in mime and not is_noise(url, mime) and not CHANGELOG_URL_RE.search(url) \
                and (plans := plans_from_html(text)):
            return plans, "html-cards", url, None
    return [], "", "", None


# ---------------------------------------------------------------- normalize
def _is_custom(*values) -> bool:
    return any(isinstance(v, str) and any(w in v.lower() for w in CUSTOM_WORDS) for v in values)


def _monthly(item: dict):
    cents = to_number(pick(item, "monthly_price_cents", "price_cents", "unit_amount", "prices.monthly_cents"))
    if cents is not None:
        return cents / 100
    raw = pick(item, "monthly_price", "monthlyPrice", "price_monthly", "prices.monthly", "price.monthly",
               "pricing.monthly", "price.month", "monthly", "price.amount", "amount", "price")
    num = to_number(raw) if not isinstance(raw, dict) else None
    if num is not None:
        return num
    if isinstance(raw, str) and raw.strip().lower() in ("free", "$0", "0"):
        return 0.0
    if _is_custom(raw, pick(item, "price_label", "priceLabel", "cta_text", "ctaText", "cta.label", "cta")) or \
            item.get("custom") or item.get("contact_sales"):
        return "Custom"
    return None


def _annual_per_month(item: dict, monthly):
    per_month = to_number(pick(item, "annual_price_per_month", "annualPricePerMonth", "price_annual_monthly",
                               "prices.annual", "prices.yearly", "price.annual", "price.yearly", "pricing.annual",
                               "annual", "yearly"))
    total = to_number(pick(item, "annual_price", "annualPrice", "yearly_price", "price_yearly", "prices.annual_total"))
    value = per_month if per_month is not None else total
    if value is None:
        return "Custom" if monthly == "Custom" else None
    m = monthly if isinstance(monthly, (int, float)) else None
    if total is not None and per_month is None or (m and value > m * 2):
        value = value / 12  # looks like a yearly total
    return round(value, 2)


def _features(item: dict) -> list[str]:
    raw = pick(item, "features", "features_list", "featureList", "included", "highlights", default=[])
    if isinstance(raw, str):
        return [f.strip() for f in raw.split("|") if f.strip()]
    if isinstance(raw, dict):
        return [k for k, v in raw.items() if v]
    out = []
    for f in raw or []:
        name = f if isinstance(f, str) else pick(f, "name", "title", "label", "text", "description")
        if name and (not isinstance(f, dict) or f.get("included", True) is not False):
            out.append(str(name).strip())
    return out


def _limits(item: dict) -> str:
    raw = pick(item, "limits", "quotas", "usage_limits", "usageLimits", default={})
    if isinstance(raw, list):
        raw = {pick(x, "name", "key", "label"): pick(x, "value", "limit", "amount") for x in raw if isinstance(x, dict)}
    return "; ".join(f"{k}={v}" for k, v in raw.items() if k) if isinstance(raw, dict) else str(raw)


def normalize_plan(item: dict, company: str, source_url: str, currency: str, fetched_at: str) -> dict:
    monthly = _monthly(item)
    annual = _annual_per_month(item, monthly)
    cta = pick(item, "cta_text", "ctaText", "cta.label", "cta.text", "button_text", "buttonText", "button.label", "cta")
    cta = cta if isinstance(cta, str) else None
    trial = pick(item, "has_free_trial", "free_trial", "freeTrial", "trial_days", "trialDays", "trial")
    has_trial = bool(to_number(trial)) if not isinstance(trial, bool) and to_number(trial) is not None else bool(trial)
    if cta and "trial" in cta.lower():
        has_trial = True
    if isinstance(monthly, (int, float)) and isinstance(annual, (int, float)):
        cycle_default = "monthly|annual"
    else:
        cycle_default = "monthly" if isinstance(monthly, (int, float)) else ""
    return {
        "company": company,
        "plan_name": str(pick(item, *PLAN_NAME_KEYS, default="")).strip(),
        "monthly_price": monthly,
        "annual_price_per_month": annual,
        "currency": pick(item, "currency", "price.currency", "prices.currency", default=currency),
        "billing_cycle": pick(item, "billing_cycle", "billingCycle", "interval", "billing_period", default=cycle_default),
        "seats_included": pick(item, "seats_included", "seatsIncluded", "included_seats", "seats", "users",
                               "limits.seats", "limits.users", "quotas.seats"),
        "limits": _limits(item),
        "features_list": " | ".join(_features(item)),
        "cta_text": cta,
        "has_free_trial": has_trial,
        "has_free_plan": False,  # set company-wide below
        "fetched_at": fetched_at,
        "source_url": source_url,
    }


def normalize_plans(raw: list[dict], company: str, source_url: str, currency: str) -> list[dict]:
    fetched = now_iso()
    rows = [normalize_plan(p, company, source_url, currency, fetched) for p in raw]
    rows = [r for r in rows if r["plan_name"]]
    free = any(r["monthly_price"] == 0 or "free" in r["plan_name"].lower() for r in rows)
    for r in rows:
        r["has_free_plan"] = free
    return rows


# ---------------------------------------------------------------- signals
def _changelog(har) -> list[dict]:
    docs = [(u, d) for u, d in iter_json(har) if CHANGELOG_URL_RE.search(u)]
    docs += [(u, d) for k, u, d in _html_blobs(har) if CHANGELOG_URL_RE.search(u)]
    for _, data in docs:
        for lst in find_object_lists(data):
            if any(k in lst[0] for k in ("title", "name", "headline")) and any(k in lst[0] for k in DATE_KEYS):
                items = [{"date": str(pick(x, *DATE_KEYS, default=""))[:10],
                          "title": str(pick(x, "title", "name", "headline", default=""))} for x in lst]
                return sorted(items, key=lambda x: x["date"], reverse=True)[:5]
    for url, mime, text in iter_entries(har):  # HTML fallback (Webflow/WordPress changelogs)
        if "html" in mime and CHANGELOG_URL_RE.search(url) and (items := changelog_from_html(text)):
            return items[:5]
    return []


def _careers_count(har) -> int | None:
    best = None
    for url, data in iter_json(har):
        if not CAREERS_URL_RE.search(url):
            continue
        for lst in find_object_lists(data):
            s = lst[0]
            if any(k in s for k in ("title", "text", "name")) and \
                    any(k in s for k in ("location", "locationName", "department", "departmentName", "absolute_url",
                                       "hostedUrl", "team", "teamId", "jobUrl", "employmentType")):
                best = max(best or 0, len(lst))
    return best


def pricing_hash(rows: list[dict]) -> str:
    keys = ("plan_name", "monthly_price", "annual_price_per_month", "seats_included", "limits", "features_list")
    canon = sorted(json.dumps([str(r.get(k)) for k in keys]) for r in rows)
    return hashlib.sha256("\n".join(canon).encode()).hexdigest()[:16]


def collect_signals(har, rows: list[dict], previous: dict | None = None) -> dict:
    h = pricing_hash(rows)
    return {
        "fetched_at": now_iso(),
        "pricing_hash": h,
        "pricing_page_changed": bool(previous and previous.get("pricing_hash") not in (None, h)),
        "changelog_items": _changelog(har),
        "careers_count": _careers_count(har),
    }


# ---------------------------------------------------------------- entry points
def extract_from_har(har, company: str | None = None, currency: str = "USD",
                     previous_signals: dict | None = None) -> tuple[list[dict], dict]:
    """HAR -> (normalized plan rows, signals dict)."""
    raw, kind, src, doc = locate_plans(har)
    if raw:
        print(f"  pricing source: {kind} -> {src}", file=sys.stderr)
    doc_currency = pick(doc, "currency", "pricing.currency", default=currency) if isinstance(doc, dict) else currency
    company = company or (company_from_url(src) if src else "Unknown")
    rows = normalize_plans(raw, company, src, doc_currency)
    signals = collect_signals(har, rows, previous_signals)
    signals["pricing_source"] = kind
    return rows, signals


def site_urls(pricing_url: str, extra: dict | None = None) -> list[str]:
    """pricing + homepage + changelog/updates + careers/jobs (config urls win)."""
    p = urlparse(pricing_url)
    root = f"{p.scheme}://{p.netloc}"
    extra = extra or {}
    urls = [pricing_url, root + "/"]
    urls += [extra["changelog"]] if extra.get("changelog") else [root + "/changelog", root + "/updates"]
    urls += [extra["careers"]] if extra.get("careers") else [root + "/careers", root + "/jobs"]
    return list(dict.fromkeys(urls))


def har_from_url(pricing_url: str, extra: dict | None = None):
    """Capture with Playwright if present; else static fetch (finds __NEXT_DATA__ / JSON-LD only)."""
    urls = site_urls(pricing_url, extra)
    if playwright_available():
        with tempfile.NamedTemporaryFile(suffix=".har", delete=False) as tmp:
            path = tmp.name
        print(f"  capturing {len(urls)} pages with Playwright -> {path}", file=sys.stderr)
        return capture_har(urls, path)
    print("  Playwright missing: static fetch only (no JS-loaded APIs). "
          "pip install playwright && playwright install chromium", file=sys.stderr)
    return fetch_pages_as_har(urls)
