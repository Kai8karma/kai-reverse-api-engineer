"""HAR capture + polite HTTP helpers.

capture_har() drives a real browser (Playwright) and records every network
call. fetch_pages_as_har() is the no-browser fallback: it GETs pages with
requests and wraps them in a HAR-shaped dict so the rest of the pipeline
(discover / d2c / b2b) never has to care where the data came from.
"""
from __future__ import annotations

import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse
from urllib.robotparser import RobotFileParser

USER_AGENT = "Kai-Reverse-API-Engineer/1.0"
DELAY_SECONDS = 1.0
MAX_RETRIES = 3
TIMEOUT = 20

PLAYWRIGHT_INSTALL_MSG = (
    "Playwright is not installed. Install it with:\n"
    "    pip install playwright && playwright install chromium\n"
    "Or capture a HAR manually (see README: 'How to get a HAR manually') and pass --har file.har"
)

_robots_cache: dict[str, RobotFileParser | None] = {}


def robots_allowed(url: str) -> bool:
    """Return True if robots.txt allows our user-agent to fetch `url`.

    If robots.txt cannot be read we assume allowed (standard crawler behaviour).
    """
    parsed = urlparse(url)
    root = f"{parsed.scheme}://{parsed.netloc}"
    if root not in _robots_cache:
        rp = RobotFileParser(root + "/robots.txt")
        try:
            rp.read()
            _robots_cache[root] = rp
        except Exception:
            _robots_cache[root] = None
    rp = _robots_cache[root]
    return True if rp is None else rp.can_fetch(USER_AGENT, url)


def polite_get(url: str, headers: dict | None = None):
    """GET with 1s delay, 3 retries, timeout and our user-agent. Returns Response or None."""
    import requests  # local import: --har mode must work without network deps

    hdrs = {"User-Agent": USER_AGENT, "Accept": "application/json, text/html;q=0.9, */*;q=0.5"}
    hdrs.update(headers or {})
    for attempt in range(1, MAX_RETRIES + 1):
        time.sleep(DELAY_SECONDS)
        try:
            resp = requests.get(url, headers=hdrs, timeout=TIMEOUT)
            if resp.status_code in (429, 500, 502, 503, 504):
                raise RuntimeError(f"HTTP {resp.status_code}")
            return resp
        except Exception as exc:  # network error or retryable status
            print(f"  [retry {attempt}/{MAX_RETRIES}] {url}: {exc}", file=sys.stderr)
    return None


def _har_entry(url: str, status: int, mime: str, text: str) -> dict:
    return {
        "startedDateTime": datetime.now(timezone.utc).isoformat(),
        "request": {"method": "GET", "url": url, "headers": [{"name": "User-Agent", "value": USER_AGENT}]},
        "response": {"status": status, "headers": [], "content": {"mimeType": mime, "text": text}},
    }


def fetch_pages_as_har(urls: list[str], out_path: str | None = None) -> dict:
    """Fetch static pages with requests and return a HAR-shaped dict (no JS execution)."""
    entries = []
    for url in urls:
        if not robots_allowed(url):
            print(f"  [skip] robots.txt disallows {url}", file=sys.stderr)
            continue
        resp = polite_get(url)
        if resp is None or resp.status_code >= 400:
            continue
        mime = resp.headers.get("Content-Type", "text/html").split(";")[0]
        entries.append(_har_entry(resp.url, resp.status_code, mime, resp.text))
    har = {"log": {"version": "1.2", "creator": {"name": USER_AGENT}, "entries": entries}}
    if out_path:
        Path(out_path).write_text(json.dumps(har, indent=1))
    return har


def playwright_available() -> bool:
    try:
        import playwright.sync_api  # noqa: F401
        return True
    except ImportError:
        return False


def _auto_scroll(page, steps: int = 8) -> None:
    """Scroll to the bottom in steps so lazy-loaded API calls fire."""
    for _ in range(steps):
        page.mouse.wheel(0, 2500)
        page.wait_for_timeout(600)


def capture_har(url: str | list[str], out_path: str) -> str:
    """Open url(s) in headless Chromium, auto-scroll, wait for network idle, save HAR.

    Exits with install instructions if Playwright is missing.
    """
    if not playwright_available():
        print(PLAYWRIGHT_INSTALL_MSG, file=sys.stderr)
        sys.exit(2)
    from playwright.sync_api import sync_playwright

    urls = [url] if isinstance(url, str) else list(url)
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = browser.new_context(record_har_path=out_path, record_har_content="embed", user_agent=USER_AGENT)
        page = context.new_page()
        for u in urls:
            if not robots_allowed(u):
                print(f"  [skip] robots.txt disallows {u}", file=sys.stderr)
                continue
            try:
                page.goto(u, wait_until="networkidle", timeout=45000)
                _auto_scroll(page)
                page.wait_for_load_state("networkidle", timeout=15000)
            except Exception as exc:
                print(f"  [warn] {u}: {exc}", file=sys.stderr)
            time.sleep(DELAY_SECONDS)
        context.close()  # HAR is flushed on close
        browser.close()
    return out_path
