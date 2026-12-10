#!/usr/bin/env python3
"""Kai Reverse API Engineer - B2B + D2C competitor intelligence CLI.

Subcommands: capture, discover, d2c, b2b, diff, b2b-diff, generate, run, brief
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import b2b
import b2b_diff
import brief
import d2c
import diff
from api_discover import count_noise, discover_apis, print_ranking
from client_gen import generate_client, har_request_headers
from export import (B2B_COLUMNS, D2C_COLUMNS, money, read_csv, read_json, sibling, write_csv, write_json,
                    write_markdown)
from har_capture import capture_har


# ---------------------------------------------------------------- config
def load_config(path: str) -> dict:
    """Read config.yaml. Uses PyYAML if installed, else a tiny 2-level 'key: value' parser."""
    text = Path(path).read_text(encoding="utf-8")
    try:
        import yaml
        return yaml.safe_load(text) or {}
    except ImportError:
        pass
    cfg: dict = {}
    parent = None
    for raw in text.splitlines():
        line = raw.split(" #", 1)[0].rstrip()
        if not line.strip() or line.lstrip().startswith("#") or ":" not in line:
            continue
        key, val = (s.strip() for s in line.split(":", 1))
        val = val.strip("\"'")
        if raw.startswith((" ", "\t")) and parent is not None:
            cfg[parent][key] = val
        elif val == "":
            cfg[key], parent = {}, key
        else:
            cfg[key], parent = val, None
    return cfg


# ---------------------------------------------------------------- commands
def cmd_capture(a) -> None:
    capture_har(a.url, a.out)
    print(f"HAR saved -> {a.out}")


def cmd_discover(a) -> None:
    print_ranking(discover_apis(a.har), a.top)
    print(f"(filtered out {count_noise(a.har)} asset/analytics/non-JSON entries)")


def run_d2c(url: str | None, har: str | None, out: str, currency: str) -> list[dict]:
    rows, src = d2c.products_from_har(har, currency) if har else d2c.products_from_url(url, currency)
    if not rows:
        sys.exit("No products found. Run `discover` on the HAR to inspect candidate APIs.")
    write_csv(rows, out, D2C_COLUMNS)
    write_json({"source": src, "products": rows}, sibling(out, ".json"))
    print(f"{len(rows)} products from {src}\n  -> {out}\n  -> {sibling(out, '.json')}")
    return rows


def run_b2b(url: str | None, har: str | None, out: str, company: str | None, currency: str,
            extra: dict | None = None) -> list[dict]:
    sig_path = sibling(out, ".signals.json")
    previous = read_json(sig_path) if Path(sig_path).exists() else None
    source = har or b2b.har_from_url(url, extra)
    rows, signals = b2b.extract_from_har(source, company, currency, previous)
    if not rows:
        sys.exit("No pricing plans found. Run `discover` on the HAR, or capture the pricing page with Playwright.")
    write_csv(rows, out, B2B_COLUMNS)
    write_json({"plans": rows, "signals": signals}, sibling(out, ".json"))
    write_json(signals, sig_path)
    print(f"{len(rows)} plans for {rows[0]['company']} (source: {signals['pricing_source']})")
    for r in rows:
        print(f"  - {r['plan_name']}: {money(r['monthly_price'], r['currency'])}/mo | {r['features_list'][:70]}")
    print(f"signals: pricing_page_changed={signals['pricing_page_changed']} "
          f"changelog_items={len(signals['changelog_items'])} careers_count={signals['careers_count']}")
    print(f"  -> {out}\n  -> {sibling(out, '.json')}\n  -> {sig_path}")
    return rows


def cmd_d2c(a) -> None:
    run_d2c(a.url, a.har, a.out, a.currency)


def cmd_b2b(a) -> None:
    run_b2b(a.url, a.har, a.out, a.company, a.currency)


def cmd_diff(a) -> None:
    changes = diff.diff_products(read_csv(a.old), read_csv(a.new))
    write_markdown(diff.render_report(changes), a.out)
    print(Path(a.out).read_text())


def cmd_b2b_diff(a) -> None:
    old, new = read_csv(a.old), read_csv(a.new)
    old_sig_path = a.old_signals or sibling(a.old, ".signals.json")
    new_sig_path = a.new_signals or sibling(a.new, ".signals.json")
    old_sig = read_json(old_sig_path) if Path(old_sig_path).exists() else None
    new_sig = read_json(new_sig_path) if Path(new_sig_path).exists() else None
    changes = b2b_diff.diff_b2b(old, new, old_sig, new_sig)
    company = (new or old or [{}])[0].get("company", "")
    write_markdown(b2b_diff.render_report(changes, company, Path(a.old).name, Path(a.new).name), a.out)
    print(Path(a.out).read_text())


def cmd_generate(a) -> None:
    if a.har:
        ranked = discover_apis(a.har)
        if len(ranked) < a.rank:
            sys.exit("Not enough APIs in HAR for that --rank.")
        chosen = ranked[a.rank - 1]
        api_url, sample, headers = chosen["url"], chosen["data"], har_request_headers(a.har, chosen["url"])
    else:
        api_url, sample, headers = a.url, read_json(a.sample), {}
    generate_client(api_url, sample, a.out, headers)
    print(f"client for {api_url}\n  -> {a.out}  (run: python {a.out})")


def cmd_run(a) -> None:
    cfg = load_config(a.config)
    urls = cfg.get("urls") or {}
    mode = (cfg.get("mode") or "b2b").lower()
    if mode == "d2c":
        url = urls.get("collection") or urls.get("products") or next(iter(urls.values()), None)
        run_d2c(url, a.har, a.out, cfg.get("currency", "USD"))
    else:
        run_b2b(urls.get("pricing"), a.har, a.out, cfg.get("competitor_name"), cfg.get("currency", "USD"), urls)


def cmd_brief(a) -> None:
    paths = sorted(Path(a.watchlist).glob("*.yaml")) if Path(a.watchlist).is_dir() else [Path(a.watchlist)]
    if not paths:
        sys.exit(f"No *.yaml configs in {a.watchlist}")
    path, text = brief.run_brief([load_config(str(p)) for p in paths], a.snapshots, a.out_dir, a.date)
    print(text)
    print(f"  -> {path}")


# ---------------------------------------------------------------- argparse
def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="main.py", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("capture", help="record a HAR with Playwright")
    s.add_argument("--url", required=True, nargs="+")
    s.add_argument("--out", default="capture.har")
    s.set_defaults(fn=cmd_capture)

    s = sub.add_parser("discover", help="rank JSON APIs found in a HAR")
    s.add_argument("--har", required=True)
    s.add_argument("--top", type=int, default=15)
    s.set_defaults(fn=cmd_discover)

    for name, fn, default_out, help_ in (("d2c", cmd_d2c, "products.csv", "D2C product catalog -> CSV"),
                                         ("b2b", cmd_b2b, "b2b_pricing.csv", "B2B pricing plans + signals -> CSV")):
        s = sub.add_parser(name, help=help_)
        src = s.add_mutually_exclusive_group(required=True)
        src.add_argument("--url")
        src.add_argument("--har")
        s.add_argument("--out", default=default_out)
        s.add_argument("--currency", default="USD", help="fallback currency if the API does not say")
        if name == "b2b":
            s.add_argument("--company", help="competitor name (default: from domain)")
        s.set_defaults(fn=fn)

    for name, fn, default_out in (("diff", cmd_diff, "d2c_weekly_report.md"),
                                  ("b2b-diff", cmd_b2b_diff, "b2b_weekly_report.md")):
        s = sub.add_parser(name, help=f"weekly diff -> {default_out}")
        s.add_argument("--old", required=True)
        s.add_argument("--new", required=True)
        s.add_argument("--out", default=default_out)
        if name == "b2b-diff":
            s.add_argument("--old-signals", help="default: <old>.signals.json if present")
            s.add_argument("--new-signals", help="default: <new>.signals.json if present")
        s.set_defaults(fn=fn)

    s = sub.add_parser("generate", help="generate a Python client for a discovered API")
    src = s.add_mutually_exclusive_group(required=True)
    src.add_argument("--har")
    src.add_argument("--url")
    s.add_argument("--rank", type=int, default=1, help="which ranked API from the HAR (default 1)")
    s.add_argument("--sample", help="sample JSON response file (with --url)")
    s.add_argument("--out", default="generated_client.py")
    s.set_defaults(fn=cmd_generate)

    s = sub.add_parser("run", help="run from config.yaml (mode picked from config)")
    s.add_argument("--config", required=True)
    s.add_argument("--har", help="optional: use an existing HAR instead of capturing")
    s.add_argument("--out", default="out.csv")
    s.set_defaults(fn=cmd_run)

    s = sub.add_parser("brief", help="daily brief: snapshot every watchlist target, report only what changed")
    s.add_argument("--watchlist", required=True, help="folder of config.yaml files (or one file)")
    s.add_argument("--snapshots", default="snapshots", help="where dated snapshots live")
    s.add_argument("--out-dir", default="briefs", help="where briefs/YYYY-MM-DD.md is written")
    s.add_argument("--date", help="override today's date (YYYY-MM-DD), for backfills and tests")
    s.set_defaults(fn=cmd_brief)
    return p


def main(argv: list[str] | None = None) -> None:
    args = build_parser().parse_args(argv)
    if args.cmd == "generate" and args.url and not args.sample:
        sys.exit("generate --url needs --sample response.json")
    args.fn(args)


if __name__ == "__main__":
    main()
