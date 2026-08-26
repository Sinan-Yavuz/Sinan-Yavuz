from datetime import date

import pytest

from momentum.config import Settings
from momentum.guardrails import GuardrailViolation, OrderGuard

TODAY = date(2026, 8, 26)
TOMORROW = date(2026, 8, 27)


def _guard(**kwargs) -> OrderGuard:
    settings = Settings(user_agent="Jane Doe jane@example.org", mode="trade")
    return OrderGuard(settings=settings, **kwargs)


def test_alert_mode_blocks_every_order():
    settings = Settings(user_agent="Jane Doe jane@example.org")  # mode defaults to alert
    guard = OrderGuard(settings=settings)

    with pytest.raises(GuardrailViolation, match="may only emit alerts"):
        guard.check("AAPL", 10.0, today=TODAY)


def test_allows_an_order_within_every_limit():
    _guard().check("AAPL", 50.0, today=TODAY)  # does not raise


def test_per_order_cap():
    with pytest.raises(GuardrailViolation, match="per-order cap"):
        _guard(max_order_usd=100).check("AAPL", 250.0, today=TODAY)


def test_daily_notional_cap_accumulates():
    guard = _guard(max_order_usd=100, max_daily_usd=250)
    for _ in range(2):
        guard.check("AAPL", 100.0, today=TODAY)
        guard.record(100.0, today=TODAY)

    assert guard.remaining_today == 50.0
    with pytest.raises(GuardrailViolation, match="daily cap"):
        guard.check("AAPL", 100.0, today=TODAY)


def test_daily_order_count_cap():
    guard = _guard(max_orders_per_day=2)
    for _ in range(2):
        guard.check("AAPL", 10.0, today=TODAY)
        guard.record(10.0, today=TODAY)

    with pytest.raises(GuardrailViolation, match="order count cap"):
        guard.check("AAPL", 10.0, today=TODAY)


def test_budget_resets_on_a_new_day():
    guard = _guard(max_daily_usd=100, max_orders_per_day=1)
    guard.check("AAPL", 100.0, today=TODAY)
    guard.record(100.0, today=TODAY)

    guard.check("AAPL", 100.0, today=TOMORROW)  # fresh budget, does not raise
    assert guard.remaining_today == 100.0


def test_symbol_allowlist_is_enforced_when_set():
    guard = _guard(allowed_symbols=frozenset({"AAPL", "MSFT"}))
    guard.check("aapl", 10.0, today=TODAY)  # case-insensitive

    with pytest.raises(GuardrailViolation, match="not in the allowed symbol list"):
        guard.check("GME", 10.0, today=TODAY)


def test_non_positive_notional_rejected():
    with pytest.raises(GuardrailViolation, match="must be positive"):
        _guard().check("AAPL", 0.0, today=TODAY)
