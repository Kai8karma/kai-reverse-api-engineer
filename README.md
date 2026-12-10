# Kai Reverse API Engineer: B2B + D2C competitor intelligence

Most modern websites get their data from a JSON API or a Next.js data blob that runs behind the page. If you find that source, you can skip HTML scraping. You get clean, structured data you can export to CSV and compare week over week.

One engine, two modes:

| Mode | Tracks | Typical target |
|---|---|---|
| **b2b** (main) | plans, monthly/annual price, seats, limits, features, CTA, trial/free plan + **changelog** + **hiring count** | `competitor.com/pricing` |
| **d2c** | products, price, compare-at, variants, stock, availability | `store.com/collections/all` |

CLI only. Python 3.11+, stdlib + `requests` + (optional) `playwright`. No DB, no UI, no framework.

---

## Install

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
playwright install chromium        # optional: only for live capture
```

You don't need Playwright if you work from HAR files (`--har`). If it's missing, `capture` prints install instructions and exits. `b2b --url` falls back to a static fetch, which still finds `__NEXT_DATA__` and JSON-LD.

## Quick start: B2B (3 commands)

```bash
python main.py b2b --har tests/sample-b2b.har --company AcmeCRM --out b2b_pricing.csv
python main.py b2b-diff --old examples/week1-b2b.csv --new examples/week2-b2b.csv
cat b2b_weekly_report.md
```

Live competitor: `python main.py b2b --url https://competitor.com/pricing --out b2b_pricing.csv`

## Quick start: D2C (3 commands)

```bash
python main.py discover --har tests/sample-d2c.har
python main.py d2c --har tests/sample-d2c.har --out products.csv
python main.py diff --old last_week_products.csv --new products.csv
```

Live store: `python main.py d2c --url https://store.com/collections/all --out products.csv`. It tries Shopify `/products.json` and the WooCommerce Store API first, then falls back to browser capture.

## All commands

| Command | What it does |
|---|---|
| `capture --url URL [URL..] --out x.har` | Headless Chromium, auto-scroll, wait for network idle, save HAR |
| `discover --har x.har` | Rank every JSON API in the HAR, with analytics and assets filtered out |
| `d2c --url/--har --out products.csv` | Normalized product catalog → CSV + JSON |
| `b2b --url/--har --out b2b.csv [--company X]` | Plans → CSV + JSON + `<out>.signals.json` (changelog, careers, pricing hash) |
| `diff --old a.csv --new b.csv` | D2C report: NEW / REMOVED / PRICE CHANGED / STOCK CHANGED / SOLD OUT |
| `b2b-diff --old a.csv --new b.csv` | B2B report: price, plans, features, limits, changelog, hiring spike |
| `generate --har x.har [--rank 1] --out client.py` | Standalone Python client for the #N API, with pagination auto-detected |
| `run --config config.yaml --out out.csv` | Picks the mode from the config |
| `brief --watchlist DIR` | Daily brief: snapshot every target, report only what changed, with Impact and Response |

### How discovery scores APIs

Before scoring, it keeps only responses whose mimeType contains `json`. It drops `.png/.jpg/.svg/.css/.js/.woff` and analytics/gtm/facebook/google-analytics/sentry/hotjar (and a few more). Then:
- +10 for a URL containing `/api/`, `/products`, `/pricing`, `/plans` or `graphql`
- +10 for a list of objects with title/name and price/amount
- +5 for variants/inventory **or** plans/features/limits
- +5 if the list has more than 3 items

### B2B source priority

1. A `/api/pricing` or `/api/plans` style JSON response
2. The `__NEXT_DATA__` blob in the HTML
3. The `window.__DATA__` blob
4. JSON-LD `Offer`s
5. Fallback: any plan-shaped list in any HAR JSON
6. **Last resort:** pricing cards in server-rendered HTML (`html_cards.py`). This is for Webflow or WordPress sites that have no JSON source at all. It finds the cards by class or `data-` attributes, so check its output against the live page.

The changelog follows the same order: JSON first, then dated entries in the HTML. Careers counts come from ATS JSON, which covers Greenhouse, Lever, Ashby and Workable.

## How to get a HAR manually

Use this when a site blocks headless browsers, or when you want to see exactly what loaded.

1. Open the page in Chrome → **DevTools** (`Cmd+Opt+I` / `F12`) → **Network** tab.
2. Tick **Preserve log**, then reload the page. Scroll to the bottom and click the monthly/annual toggle so every API call fires.
3. Optional: set the filter to **Fetch/XHR** to check that JSON calls appear.
4. Right-click any request → **Save all as HAR with content**. In newer Chrome, use the ⬇ download icon in the Network toolbar.
5. Run `python main.py discover --har saved.har`.

Firefox: Network tab → ⚙ → **Save All As HAR**. Safari: Develop → Show Web Inspector → Network → **Export**.

> A HAR contains your cookies and auth headers. Don't share raw HAR files. The client generator strips `Authorization`, `Cookie`, `*token*`, `*api-key*` and similar headers, and warns you when it does.

## Example outputs

**B2B** (`examples/example_b2b_pricing.csv`)

| company | plan_name | monthly_price | annual_price_per_month | seats_included | limits | features_list | cta_text | has_free_trial |
|---|---|---|---|---|---|---|---|---|
| AcmeCRM | Starter | 49 | 39 | 3 | contacts=1000; api_calls_per_month=10000 | Email sequences \| Basic reporting \| Chrome extension | Start free trial | true |
| AcmeCRM | Growth | 99 | 79 | 10 | contacts=10000; … | … \| Salesforce sync \| A/B testing | Start free trial | true |
| AcmeCRM | Enterprise | Custom | Custom | | contacts=unlimited; … | Everything in Growth \| SSO / SAML \| … | Talk to sales | false |

**B2B weekly report** (`examples/example_b2b_weekly_report.md`)

```
## PRICE CHANGED
- Growth: $99 -> $129 (+30%)
## FEATURE ADDED
- Growth added "SSO / SAML"
## LIMIT CHANGED
- Starter: 3 seats -> 2 seats
## NEW CHANGELOG
- 2026-12-16: Usage-based pricing for API calls
## HIRING SPIKE
- Open roles: 4 -> 11 (+7)
```

**D2C** (`examples/example_products.csv`)

| id | title | price | compare_at_price | variants_count | stock | available |
|---|---|---|---|---|---|---|
| 1001 | Merino Crew Tee | 39 | 49 | 2 | 20 | true |
| 1002 | Trail Runner 2 | 129 | | 3 | 8 | true |
| 1003 | Canvas Weekender Bag | 89 | 110 | 1 | 0 | false |

All sample data is fake (`*.test` domains).

## Real run: clay.com (2026-12-10)

```bash
python main.py b2b --url https://www.clay.com/pricing --company Clay --out data/clay/b2b.csv
```

Result: one command, about 85 seconds, 6 pages captured.

- **No pricing API.** Clay's site is built on Webflow, and the only JSON calls are analytics. Sources 1–5 come up empty, so the plans come from the HTML-card fallback.
- **5 plans:** Free $0 · Flex $50/mo (monthly only) · Launch $167/mo · Growth $446/mo · Enterprise Custom. Each has its features, CTA and trial flag.
- **Launch and Growth headline prices are billed annually.** The page's own FAQ says "starting at $185" and "$495" per month, which is 10% higher. The tool marks these rows `billing_cycle = toggle (displayed price may be annual-billed)` and does not guess.
- **Credits are priced separately** through per-card dropdowns. Those dropdowns are deliberately left out of `monthly_price`.
- **Changelog:** 5 weekly "Product Roundup" entries, the latest dated 2026-12-07.
- **Careers:** 61 open roles, read from Ashby's job-board JSON.

## Weekly tracking workflow

```bash
# one folder per competitor, one dated snapshot per week
python main.py run --config acme.yaml --out data/acme/2026-12-10.csv
# next week
python main.py run --config acme.yaml --out data/acme/2026-12-17.csv
python main.py b2b-diff --old data/acme/2026-12-10.csv --new data/acme/2026-12-17.csv --out data/acme/report-2026-12-17.md
```

To automate it, add a cron entry such as `0 8 * * 1 cd /path && .venv/bin/python main.py run --config acme.yaml --out data/acme/$(date +\%F).csv`.

`b2b` reads its own previous `<out>.signals.json`, so `pricing_page_changed` flips to `true` when the plan data hash changes between runs to the same output path. `b2b-diff` automatically picks up `<old>.signals.json` and `<new>.signals.json` if they exist. That is how it reports changelog items and hiring spikes.

## Daily Competitor Brief

Point it at a folder of competitor configs. Each run saves a dated snapshot per target, compares it with the last one, and writes `briefs/YYYY-MM-DD.md` that lists **only what changed**:

```bash
cp -R watchlist.example watchlist   # one config.yaml per competitor, b2b or d2c (same format as `run`)
python main.py brief --watchlist watchlist
```

Every change gets four lines, sorted by priority (price and plan changes first, noise last):

```markdown
### 1. PRICE DOWN: Pro: $50 -> $40 (-20%)
- **Impact:** Expect price pressure in head-to-head deals.
- **Response:** Give sales a value comparison before buyers ask. Check whether the cut is a promo or permanent.
- **Source:** https://competitor.com/pricing
```

- **No LLM.** Impact and Response come from fixed rules in `brief.py`, so the same input always gives the same brief. Edit the rules to match your playbook.
- **Intel, not instructions.** Nothing acts on a change. Every response needs a human yes.
- **First run = baseline.** Changes start from the second run. Re-running on the same day still compares against the previous day.
- **One broken target never kills the brief.** It is listed under "Failed" and the rest still run.
- Stock changes collapse to one summary line.
- **Shopify stores** rate-limit `/products.json` for non-browser clients. With Playwright installed, the D2C capture reads the catalog that Shopify server-renders into the collection page. That gives price, new and removed products. It does not include stock or sold-out, because the page does not expose them.

Schedule it daily with cron (on macOS, cron needs Full Disk Access to reach Desktop or Documents):

```bash
0 8 * * * cd /path/to/kai-reverse-api-engineer && .venv/bin/python main.py brief --watchlist watchlist
```

## Tests

```bash
python -m unittest discover -s tests      # or: pytest
```

## Assumptions

- **Enterprise / "Contact sales" pricing** is written as `Custom`. That covers a null price together with a "custom/contact/talk to sales/quote" label or CTA.
- **`annual_price_per_month`**: if the source gives a yearly total, or a value more than 2× the monthly price, the tool divides it by 12.
- **`has_free_plan`** is company-wide: `true` on every row if any plan costs 0 or has "free" in its name.
- **`has_free_trial`** is `true` if the plan has a trial flag, `trial_days > 0`, or a CTA that mentions "trial".
- **`limits`** are flattened to `key=value; key=value`, and **`features_list`** is pipe-separated (`a | b | c`).
- **Currency**: Shopify `/products.json` does not include currency, so the tool uses `--currency` (default USD) or the `currency:` value in the config.
- **`stock`** is the sum of `inventory_quantity` when the API exposes it, and blank otherwise. `available` is `true` if any variant is available.
- **Hiring spike** means open roles grew by at least 25% **and** by at least 3. Smaller moves appear as `HIRING CHANGE`.
- **Changelog / careers** are found by URL pattern (`changelog|updates|release-notes`, `careers|jobs|greenhouse|lever|ashby…`). Many careers pages load Greenhouse or Lever with JS, so you need Playwright or a manual HAR to catch them.
- **Config**: `config.yaml` is read with PyYAML if it's installed. Otherwise a built-in parser handles the simple two-level format shown in the examples. This keeps the dependency list at `requests` + `playwright`.
- **robots.txt** is checked before every live fetch, and disallowed URLs are skipped.

## Disclaimer

**For public pricing and product intelligence only.** Check each site's **Terms of Service** and **robots.txt** before you run this tool against it. The tool does **not** bypass logins, paywalls or CAPTCHAs, and it does not call private or authenticated APIs. It stops if a site disallows the request. It also sends a 1-second delay between requests, makes at most 3 retries, and identifies itself with the user-agent `Kai-Reverse-API-Engineer`. You are responsible for how you use it.

## License

MIT. See [LICENSE](LICENSE).
