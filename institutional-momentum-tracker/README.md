# Institutional Momentum & Filing Tracker

Tracking institutional footprints from two directions:

- **Delayed but attributed** — SEC filings tell you *who* bought, on a legal delay.
- **Real-time but anonymous** — block prints and volume spikes tell you *something*
  happened today, without a name attached.

This is the starter for the first half, plus the connection boilerplate for the
execution side.

## What's here

| Path | What it does |
|---|---|
| `fetch_form4.py` | CLI: recent Form 4 insider filings for a ticker or CIK |
| `momentum/config.py` | Settings + **SEC User-Agent compliance gate** |
| `momentum/edgar.py` | EDGAR HTTP client — User-Agent, rate limiting, retries |
| `momentum/form4.py` | Lists Form 4 filings, parses ownership XML into transactions |
| `momentum/guardrails.py` | Pre-trade limits for the Robinhood Agentic account |
| `docs/robinhood_mcp.md` | Connecting to the Robinhood Trading MCP server |
| `.mcp.json.example` | Drop-in MCP client config |

## Quickstart

```bash
pip install -r requirements.txt
cp .env.example .env          # then edit SEC_USER_AGENT
python fetch_form4.py --ticker AAPL --limit 5
```

```bash
# Only filings containing an actual open-market purchase, last 90 days
python fetch_form4.py --ticker NVDA --days 90 --buys-only

# Just list filings — one HTTP request, no document downloads
python fetch_form4.py --cik 320193 --no-detail

# Machine-readable
python fetch_form4.py --ticker MSFT --json > msft.json
```

Sample output:

```
==============================================================================
Apple Inc. (AAPL)  --  filed 2026-07-22
  Insider: DOE JANE [Chief Financial Officer]
    [P] Open-market or private purchase (common): A 12,500 @ $214.37 = $2,679,625  <-- OPEN MARKET BUY
    [F] Shares withheld to cover tax (common): D 4,200 @ $214.37 = $900,354
    [M] Exercise/conversion of derivative (derivative): D 8,000
  https://www.sec.gov/Archives/edgar/data/320193/000112760226021432/0001127602-26-021432-index.htm
```

## The SEC compliance rule, enforced

Every request to EDGAR must carry a `User-Agent` naming a real person or company
**and** a contact email. There is no warning for omitting it — the SEC blocks the
source IP.

This project will not start without one. `momentum/config.py` validates the header
at load time and rejects an empty value, a bare email, a library default like
`python-requests/2.31.0`, and the placeholder text from the SEC's own example:

```console
$ python fetch_form4.py --ticker AAPL
Configuration error: SEC_USER_AGENT is empty. The SEC EDGAR APIs require a
User-Agent containing your name and email, e.g. "Jane Doe jane@example.com".
Requests without one get the source IP blocked.
```

The client also throttles below the SEC's published 10 requests/second ceiling
(`SEC_RATE_LIMIT_PER_SEC`, default 5), and deliberately **does not retry a 403** —
from the SEC that means the User-Agent was rejected or the IP is blocked, and
retrying is what turns a soft block into a long one.

## Reading the output

Not every Form 4 line is a signal. The high-conviction one is transaction code
**`P`** — an open-market purchase, someone spending their own money. Codes `A`
(grant) and `F` (shares withheld for tax) are compensation mechanics that fire on a
vesting schedule and say nothing about conviction. `--buys-only` and
`Form4.conviction_buys` filter to `P` for this reason; `Form4.net_shares` gives the
non-derivative acquired-minus-disposed total when you want the fuller picture.

## Execution side

See **[docs/robinhood_mcp.md](docs/robinhood_mcp.md)** for the Robinhood Trading MCP
setup. The short version: register `https://agent.robinhood.com/mcp/trading` with
your MCP client, authenticate via OAuth in the browser, and the agent can trade
**only** in a separately funded Agentic account — every other Robinhood account
stays read-only to it. On top of that, `MOMENTUM_MODE` defaults to `alert`, in which
`OrderGuard` rejects every order regardless of size.

## Tests

```bash
python -m pytest tests/ -q          # 41 tests, no network access required
```

The suite mocks EDGAR with `responses` and checked-in fixtures, so it runs offline
and does not consume the SEC rate limit.

## Not built yet

The brief covers more than this starter does:

- **13D/G** (>5% ownership) and **13F** (quarterly institutional portfolios) — same
  `EdgarClient`, different parsers. 13F needs the information-table XML; 13D/G is
  mostly unstructured text and is the harder parse.
- **Real-time footprints** — block trades and volume-spike detection against a
  30-day average, via `yfinance`/Finnhub/Polygon/Alpaca.
- **Alerting** — nothing routes a signal anywhere yet.

## Risk

Insider and institutional filings are a lagging, noisy signal, and a volume spike is
just as likely to be HFT churn, an index rebalance, or a hedge leg as a fund
building a position. Nothing here is investment advice or a backtested strategy —
it is plumbing for looking at public data. Size the Agentic account at what you are
willing to lose outright.

## References

- [EDGAR Application Programming Interfaces](https://www.sec.gov/search-filings/edgar-application-programming-interfaces)
- [SEC Developer Resources](https://www.sec.gov/about/developer-resources) — access rules and rate limits
- [Agentic Trading overview — Robinhood](https://robinhood.com/us/en/support/articles/agentic-trading-overview/)
