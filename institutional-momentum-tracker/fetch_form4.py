#!/usr/bin/env python3
"""Fetch the most recent Form 4 (insider transaction) filings for a company.

Usage:
    python fetch_form4.py --ticker AAPL --limit 10
    python fetch_form4.py --cik 320193 --since 2026-01-01 --buys-only
    python fetch_form4.py --ticker NVDA --json > nvda_form4.json

Requires SEC_USER_AGENT to be set (see .env.example). The SEC blocks clients
that do not declare a real name and email address.
"""

from __future__ import annotations

import argparse
import dataclasses
import json
import logging
import sys
from datetime import date, datetime, timedelta

from momentum.config import ConfigError, load_settings
from momentum.edgar import EdgarClient, SecRequestError
from momentum.form4 import Form4, fetch_form4, recent_form4


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Fetch recent SEC Form 4 insider filings for a company.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    target = parser.add_mutually_exclusive_group(required=True)
    target.add_argument("--cik", help="Issuer or reporting-owner CIK, e.g. 320193")
    target.add_argument("--ticker", help="Ticker symbol, e.g. AAPL")

    parser.add_argument(
        "--limit", type=int, default=10, help="Max filings to return (default: 10)"
    )
    parser.add_argument(
        "--since",
        type=lambda s: datetime.strptime(s, "%Y-%m-%d").date(),
        help="Only filings on or after this date (YYYY-MM-DD)",
    )
    parser.add_argument(
        "--days",
        type=int,
        help="Shorthand for --since N days ago (ignored if --since is given)",
    )
    parser.add_argument(
        "--buys-only",
        action="store_true",
        help="Only show filings containing an open-market purchase (code P)",
    )
    parser.add_argument(
        "--no-detail",
        action="store_true",
        help="List filings without downloading each ownership XML (1 request total)",
    )
    parser.add_argument("--json", action="store_true", help="Emit JSON instead of text")
    parser.add_argument("-v", "--verbose", action="store_true", help="Debug logging")
    return parser.parse_args(argv)


def render_text(filings: list[Form4]) -> str:
    if not filings:
        return "No matching Form 4 filings."

    lines: list[str] = []
    for f in filings:
        ticker = f" ({f.issuer_ticker})" if f.issuer_ticker else ""
        filed = f.ref.filing_date.isoformat() if f.ref else "?"
        lines.append(f"\n{'=' * 78}")
        lines.append(f"{f.issuer_name}{ticker}  --  filed {filed}")
        for owner in f.owners:
            lines.append(f"  Insider: {owner.name} [{owner.role}]")

        if not f.transactions:
            lines.append("  (no transactions reported)")
        for t in f.transactions:
            table = "derivative" if t.is_derivative else "common"
            parts = [
                t.acquired_disposed,
                f"{t.shares:,.0f}" if t.shares is not None else "?",
            ]
            if t.price_per_share:
                parts.append(f"@ ${t.price_per_share:,.2f}")
            if t.value:
                parts.append(f"= ${t.value:,.0f}")
            if t.is_conviction_buy:
                parts.append(" <-- OPEN MARKET BUY")
            lines.append(
                f"    [{t.code}] {t.code_label} ({table}): " + " ".join(parts)
            )
        if f.ref:
            lines.append(f"  {f.ref.index_url}")
    return "\n".join(lines)


def render_json(filings: list[Form4]) -> str:
    def default(obj: object) -> object:
        if dataclasses.is_dataclass(obj) and not isinstance(obj, type):
            return dataclasses.asdict(obj)
        if isinstance(obj, date):
            return obj.isoformat()
        raise TypeError(f"Not JSON serialisable: {type(obj)!r}")

    return json.dumps([dataclasses.asdict(f) for f in filings], default=default, indent=2)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.WARNING,
        format="%(levelname)s %(name)s: %(message)s",
    )

    try:
        settings = load_settings()
    except ConfigError as exc:
        print(f"Configuration error: {exc}", file=sys.stderr)
        return 2

    client = EdgarClient(settings)

    since = args.since
    if since is None and args.days:
        since = date.today() - timedelta(days=args.days)

    try:
        cik = args.cik or client.resolve_ticker(args.ticker)
        refs = recent_form4(client, cik, limit=args.limit, since=since)

        if args.no_detail:
            for ref in refs:
                print(f"{ref.filing_date}  {ref.form:4}  {ref.accession_number}  {ref.index_url}")
            return 0

        filings = [fetch_form4(client, ref) for ref in refs]
    except SecRequestError as exc:
        print(f"SEC request failed: {exc}", file=sys.stderr)
        return 1

    if args.buys_only:
        filings = [f for f in filings if f.conviction_buys]

    print(render_json(filings) if args.json else render_text(filings))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
