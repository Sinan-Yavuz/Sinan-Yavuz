# Connecting to the Robinhood Trading MCP server

## What it is

Robinhood runs a hosted [MCP](https://modelcontextprotocol.io) server that exposes
brokerage actions as tools an AI agent can call. It is not a REST API you hold a key
for — you register the server URL with an MCP client (Claude Code, Claude Desktop,
Cursor, …) once, and the client handles the connection and the OAuth handshake.

| | |
|---|---|
| **Endpoint** | `https://agent.robinhood.com/mcp/trading` |
| **Transport** | Streamable HTTP |
| **Auth** | OAuth in the browser — no API key, no password given to the agent |
| **Account reached** | The **Agentic account** only |
| **Setup device** | Desktop only (account creation and agent authentication) |

## Prerequisites

1. A primary Robinhood individual investing account in good standing. Robinhood
   requires this before it will let you open the additional Agentic account.
2. A desktop machine. The onboarding flow will not complete on mobile.
3. The Agentic account, created through the onboarding that auto-opens the first
   time your agent connects to the MCP server. **Fund it separately** — this is
   the account the agent trades in, and it is the blast radius.

## Registering the server

**Claude Code (this project).** Copy the checked-in template:

```bash
cp .mcp.json.example .mcp.json     # already in .gitignore
```

…or add it from the CLI instead:

```bash
claude mcp add robinhood-trading --transport http https://agent.robinhood.com/mcp/trading
```

**Claude Desktop.** Settings → Connectors → *Add custom connector*, then paste
`https://agent.robinhood.com/mcp/trading`.

Either way, restart the client. On first tool call it opens a browser window for
Robinhood OAuth; log in and authorise. The token lives in the MCP client's own
credential store — nothing lands in this repository, which is why
`.mcp.json.example` has no secret field to fill in.

Verify the connection:

```bash
claude mcp list                    # robinhood-trading should show as connected
```

## The separation-of-funds model

This is the guarantee the brief asks for, and it is enforced by Robinhood rather
than by this code:

- The agent authenticates **against the Agentic account**, and can review and place
  trades only there.
- **Every other Robinhood account you hold is read-only to the agent** — it can see
  them, it cannot trade them, move their cash, or liquidate their positions.
- Money reaches the Agentic account only when *you* transfer it, from Robinhood's
  own UI. The agent has no funding path.

So the practical control is simply: **the Agentic account's balance is the maximum
you can lose to a bug or a bad signal.** Size it accordingly. Treat any advice to
"just fund it and let it run" as the risk decision it is.

## Second layer: this project's own limits

Robinhood's boundary stops the agent leaving the sandbox. It does not stop the
agent making twenty bad trades *inside* the sandbox. `momentum/guardrails.py`
covers that:

```python
from momentum.config import load_settings
from momentum.guardrails import GuardrailViolation, OrderGuard

guard = OrderGuard(
    settings=load_settings(),
    max_order_usd=100,           # per order
    max_daily_usd=500,           # per day, all orders
    max_orders_per_day=5,
    allowed_symbols=frozenset({"AAPL", "MSFT", "NVDA"}),
)

try:
    guard.check("NVDA", notional_usd=75)
except GuardrailViolation as exc:
    print(f"blocked: {exc}")      # no order is placed
else:
    ...                           # call the MCP order tool here
    guard.record(75)
```

`MOMENTUM_MODE` defaults to `alert`, and in that mode `guard.check()` rejects
*every* order regardless of size. Flipping to `trade` has to be a deliberate edit
to `.env` — a half-configured environment can only ever watch.

## Suggested rollout

1. **Watch only.** `MOMENTUM_MODE=alert`. Connect the MCP, let the agent read
   quotes and positions, and log the signals it *would* have acted on.
2. **Paper-check the signal.** Compare a few weeks of logged signals against what
   actually happened. Section 4 of the brief is right that a volume spike is often
   HFT churn or an index rebalance, not a fund building a position — this is the
   step where you find out your threshold's false-positive rate before it costs
   anything.
3. **Micro-buys.** `MOMENTUM_MODE=trade` with `max_order_usd` in the tens of
   dollars, a short `allowed_symbols` list, and an Agentic balance you would
   shrug off losing entirely.

## Open questions to settle during onboarding

I could not reach `robinhood.com` from the environment this was written in, so
confirm these against Robinhood's own docs and the tool list your client reports
after connecting — do not take them from this file:

- **Which asset classes the Agentic account actually trades.** Reporting on the
  launch is inconsistent between "crypto only" and "equities, options and crypto."
  This matters a lot: the whole SEC-filings half of this project is about equities.
- **Whether Level II depth-of-book is exposed as an MCP tool.** Robinhood Gold
  includes Nasdaq Level II *in the app*; that is not the same as the MCP server
  offering it as a callable tool. The brief's plan to spot institutional buy/sell
  walls depends on this, so check the tool list before designing around it. If it
  is absent, the fallback is a third-party feed (Polygon.io, Finnhub, Alpaca) for
  depth and block prints, with the MCP used only for execution.
- **Rate limits and order-type support** on the agentic endpoint.

Run `claude mcp list` and inspect the exposed tools after connecting — that list is
the authoritative answer to all three.

## Sources

- [Agentic Trading overview — Robinhood](https://robinhood.com/us/en/support/articles/agentic-trading-overview/)
- [Robinhood is Now Open to Agents — Robinhood Newsroom](https://robinhood.com/us/en/newsroom/robinhood-is-now-open-to-agents/)
- [Robinhood now lets your AI agents trade stocks — TechCrunch](https://techcrunch.com/2026/05/27/robinhood-now-lets-your-ai-agents-trade-stocks/)
- [Model Context Protocol](https://modelcontextprotocol.io)
