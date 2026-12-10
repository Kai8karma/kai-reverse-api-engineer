"""MODE 1 - D2C / e-commerce: find the product API, normalize the catalog."""
from __future__ import annotations

import json
import re
import sys
import tempfile
from datetime import datetime, timezone
from urllib.parse import urljoin, urlparse

from api_discover import discover_apis, find_object_lists, iter_entries, pick, to_number
from har_capture import capture_har, playwright_available, polite_get, robots_allowed


def now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def detect_platform(items: list[dict]) -> str:
    """'shopify' | 'woocommerce' | 'custom' from the shape of one product object."""
    s = items[0] if items else {}
    if "variants" in s and "handle" in s:
        return "shopify"
    if "prices" in s and ("permalink" in s or "is_in_stock" in s):
        return "woocommerce"
    return "custom"


def _shopify(item: dict, base: str) -> dict:
    variants = item.get("variants") or []
    cheapest = min(variants, key=lambda v: to_number(v.get("price")) or 0, default={})
    qty = [v.get("inventory_quantity") for v in variants if isinstance(v.get("inventory_quantity"), int)]
    return {
        "id": item.get("id"), "title": item.get("title"), "handle": item.get("handle"),
        "price": to_number(cheapest.get("price")), "compare_at_price": to_number(cheapest.get("compare_at_price")),
        "currency": None, "variants_count": len(variants), "stock": sum(qty) if qty else None,
        "available": any(v.get("available") for v in variants),
        "image_url": pick(item, "images.0.src", "image.src"),
        "product_url": urljoin(base, f"/products/{item.get('handle')}"),
    }


def _woocommerce(item: dict, base: str) -> dict:
    prices = item.get("prices") or {}
    minor = int(prices.get("currency_minor_unit", 2) or 0)
    div = 10 ** minor

    def amt(key):
        n = to_number(prices.get(key))
        return None if n is None else n / div

    regular, sale = amt("regular_price"), amt("price")
    return {
        "id": item.get("id"), "title": item.get("name"), "handle": item.get("slug"),
        "price": sale, "compare_at_price": regular if regular and sale and regular > sale else None,
        "currency": prices.get("currency_code"), "variants_count": len(item.get("variations") or []) or 1,
        "stock": item.get("stock_quantity") or pick(item, "add_to_cart.maximum"),
        "available": bool(item.get("is_in_stock", item.get("is_purchasable", True))),
        "image_url": pick(item, "images.0.src"), "product_url": item.get("permalink"),
    }


def _custom(item: dict, base: str) -> dict:
    """Generic mapping with fallbacks for unknown storefront APIs."""
    variants = pick(item, "variants", "skus", "options", default=[]) or []
    handle = pick(item, "handle", "slug", "sku", "id")
    url = pick(item, "url", "product_url", "productUrl", "permalink", "link")
    return {
        "id": pick(item, "id", "product_id", "productId", "sku"),
        "title": pick(item, "title", "name", "product_name", "productName"),
        "handle": handle,
        "price": to_number(pick(item, "price.amount", "price.value", "price", "sale_price", "salePrice",
                                "amount", "variants.0.price")),
        "compare_at_price": to_number(pick(item, "compare_at_price", "compareAtPrice", "original_price",
                                           "list_price", "regular_price", "mrp")),
        "currency": pick(item, "currency", "price.currency", "currency_code", "currencyCode"),
        "variants_count": len(variants) if isinstance(variants, list) else 1,
        "stock": to_number(pick(item, "stock", "inventory", "inventory_quantity", "quantity", "stock_quantity")),
        "available": bool(pick(item, "available", "in_stock", "inStock", "is_in_stock", default=True)),
        "image_url": pick(item, "image_url", "imageUrl", "image.src", "image.url", "image", "images.0.src",
                          "images.0.url", "images.0"),
        "product_url": urljoin(base, url) if isinstance(url, str) else (urljoin(base, f"/products/{handle}") if handle else None),
    }


NORMALIZERS = {"shopify": _shopify, "woocommerce": _woocommerce, "custom": _custom}


def normalize_products(items: list[dict], base_url: str, currency: str = "USD") -> list[dict]:
    platform = detect_platform(items)
    fetched = now_iso()
    rows = []
    for it in items:
        row = NORMALIZERS[platform](it, base_url)
        row["currency"] = row.get("currency") or currency
        row["fetched_at"] = fetched
        if row.get("title"):
            rows.append(row)
    return rows


def _product_list(data) -> list[dict]:
    """Best product-looking list in a JSON doc: needs a title-ish key, prefer biggest."""
    cands = [lst for lst in find_object_lists(data)
             if any(k in lst[0] for k in ("title", "name", "product_name"))]
    return max(cands, key=len, default=[])


SHOPIFY_META = "var meta = "
SHOPIFY_CURRENCY_RE = re.compile(r'Shopify\.currency\s*=\s*\{"active":"([A-Z]{3})"')


def _shopify_meta_row(p: dict, base: str, currency: str, fetched: str) -> dict:
    """One product from Shopify's inline analytics blob. Prices are in cents; no stock/availability in it."""
    variants = p.get("variants") or []
    first = variants[0] if variants else {}
    name, suffix = str(first.get("name") or ""), first.get("public_title")
    title = name[: -len(f" - {suffix}")] if suffix and name.endswith(f" - {suffix}") else name
    cents = [to_number(v.get("price")) for v in variants if to_number(v.get("price")) is not None]
    return {"id": p.get("id"), "title": title or p.get("handle"), "handle": p.get("handle"),
            "price": min(cents) / 100 if cents else None, "compare_at_price": None, "currency": currency,
            "variants_count": len(variants), "stock": None, "available": None, "image_url": None,
            "product_url": urljoin(base, f"/products/{p.get('handle')}"), "fetched_at": fetched}


def products_from_shopify_meta(har, currency: str = "USD") -> tuple[list[dict], str | None]:
    """Shopify server-renders `var meta = {"products": [...]}` on collection pages. Read it from captured HTML."""
    for url, mime, text in iter_entries(har):
        if "html" not in mime or SHOPIFY_META not in (text or ""):
            continue
        try:
            meta, _ = json.JSONDecoder().raw_decode(text[text.index(SHOPIFY_META) + len(SHOPIFY_META):])
        except ValueError:
            continue
        products = meta.get("products") if isinstance(meta, dict) else None
        if products:
            p = urlparse(url)
            cur = (m.group(1) if (m := SHOPIFY_CURRENCY_RE.search(text)) else currency)
            fetched = now_iso()
            rows = [_shopify_meta_row(x, f"{p.scheme}://{p.netloc}", cur, fetched) for x in products]
            return [r for r in rows if r["title"]], url
    return [], None


def products_from_har(har, currency: str = "USD") -> tuple[list[dict], str | None]:
    """Shopify inline catalog first (canonical page data), else the #1 ranked API with products.
    Returns (rows, source_url)."""
    rows, src = products_from_shopify_meta(har, currency)
    if rows:
        return rows, src
    for cand in discover_apis(har):
        items = _product_list(cand["data"])
        if items:
            p = urlparse(cand["url"])
            return normalize_products(items, f"{p.scheme}://{p.netloc}", currency), cand["url"]
    return [], None


def _fetch_shopify(url: str) -> list[dict]:
    """Shopify exposes /products.json publicly on collections. Paginate with ?page=N."""
    base = url.split("?")[0].rstrip("/")
    items, page = [], 1
    while page <= 50:
        endpoint = f"{base}/products.json?limit=250&page={page}"
        if not robots_allowed(endpoint):
            break
        resp = polite_get(endpoint)
        if resp is None or resp.status_code != 200 or "json" not in resp.headers.get("Content-Type", ""):
            break
        batch = resp.json().get("products", [])
        if not batch:
            break
        items.extend(batch)
        page += 1
    return items


def _fetch_woocommerce(url: str) -> list[dict]:
    p = urlparse(url)
    items, page = [], 1
    while page <= 50:
        endpoint = f"{p.scheme}://{p.netloc}/wp-json/wc/store/v1/products?per_page=100&page={page}"
        if not robots_allowed(endpoint):
            break
        resp = polite_get(endpoint)
        if resp is None or resp.status_code != 200 or "json" not in resp.headers.get("Content-Type", ""):
            break
        batch = resp.json()
        if not isinstance(batch, list) or not batch:
            break
        items.extend(batch)
        page += 1
    return items


def products_from_url(url: str, currency: str = "USD") -> tuple[list[dict], str | None]:
    """Try known public JSON endpoints first; fall back to browser HAR capture."""
    p = urlparse(url)
    base = f"{p.scheme}://{p.netloc}"
    for name, fetcher in (("shopify", _fetch_shopify), ("woocommerce", _fetch_woocommerce)):
        items = fetcher(url)
        if items:
            print(f"  detected {name} public JSON API", file=sys.stderr)
            return normalize_products(items, base, currency), name
    if not playwright_available():
        print("  no public JSON endpoint found and Playwright missing -> capture a HAR manually.", file=sys.stderr)
        return [], None
    with tempfile.NamedTemporaryFile(suffix=".har", delete=False) as tmp:
        har_path = tmp.name
    capture_har(url, har_path)
    return products_from_har(har_path, currency)
