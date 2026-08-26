"""Pre-trade guardrails for the Robinhood Agentic account.

Robinhood enforces the hard boundary -- an agent authenticated against the
Agentic account cannot reach the primary account at all. This module is the
*second* layer: the limits this project imposes on itself, so that a bug in
signal generation cannot turn into an oversized or runaway order.

Nothing here talks to a broker. It answers one question: given a signal and
the current session state, is placing this order allowed?
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date

from .config import Settings


class GuardrailViolation(RuntimeError):
    """An order was rejected before it reached the broker."""


@dataclass
class OrderGuard:
    """Session-scoped limits on agent-initiated orders.

    Args:
        settings: supplies ``may_place_orders``; ``alert`` mode blocks everything.
        max_order_usd: ceiling on any single order.
        max_daily_usd: ceiling on total notional placed in one calendar day.
        max_orders_per_day: ceiling on order count in one calendar day.
        allowed_symbols: if non-empty, only these symbols may be traded.
    """

    settings: Settings
    max_order_usd: float = 100.0
    max_daily_usd: float = 500.0
    max_orders_per_day: int = 5
    allowed_symbols: frozenset[str] = frozenset()

    _spent_usd: float = field(default=0.0, init=False)
    _order_count: int = field(default=0, init=False)
    _day: date | None = field(default=None, init=False)

    def _roll_day(self, today: date) -> None:
        if self._day != today:
            self._day = today
            self._spent_usd = 0.0
            self._order_count = 0

    def check(self, symbol: str, notional_usd: float, today: date | None = None) -> None:
        """Raise :class:`GuardrailViolation` if this order must not be placed."""
        self._roll_day(today or date.today())
        symbol = symbol.strip().upper()

        if not self.settings.may_place_orders:
            raise GuardrailViolation(
                f"MOMENTUM_MODE is {self.settings.mode!r}; this process may only "
                "emit alerts. Set MOMENTUM_MODE=trade to allow orders."
            )
        if notional_usd <= 0:
            raise GuardrailViolation(f"Order notional must be positive, got {notional_usd}.")
        if self.allowed_symbols and symbol not in self.allowed_symbols:
            raise GuardrailViolation(
                f"{symbol} is not in the allowed symbol list {sorted(self.allowed_symbols)}."
            )
        if notional_usd > self.max_order_usd:
            raise GuardrailViolation(
                f"Order of ${notional_usd:,.2f} exceeds the per-order cap of "
                f"${self.max_order_usd:,.2f}."
            )
        if self._order_count + 1 > self.max_orders_per_day:
            raise GuardrailViolation(
                f"Daily order count cap reached ({self.max_orders_per_day})."
            )
        if self._spent_usd + notional_usd > self.max_daily_usd:
            raise GuardrailViolation(
                f"Order of ${notional_usd:,.2f} would take today's total to "
                f"${self._spent_usd + notional_usd:,.2f}, over the "
                f"${self.max_daily_usd:,.2f} daily cap."
            )

    def record(self, notional_usd: float, today: date | None = None) -> None:
        """Book an order that was actually placed, against today's budget."""
        self._roll_day(today or date.today())
        self._spent_usd += notional_usd
        self._order_count += 1

    @property
    def remaining_today(self) -> float:
        return max(0.0, self.max_daily_usd - self._spent_usd)
