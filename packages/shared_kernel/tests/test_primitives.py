from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from enum import StrEnum

import pytest

from shared_kernel.clock import FixedClock, reset_clock, set_clock, utcnow
from shared_kernel.errors import InvalidStateTransition, RateLimited, Unauthenticated
from shared_kernel.money import Money, percent_of, tax_included_portion
from shared_kernel.ratelimit import RateLimiter
from shared_kernel.state_machine import StateMachine
from shared_kernel.tokens import sign_token, verify_token


def test_money_arithmetic_and_currency_guard() -> None:
    a = Money(1050, "USD")
    assert (a + Money(50, "USD")).amount_minor == 1100
    assert a.times(3).amount_minor == 3150
    assert str(a) == "10.50 USD"
    assert str(Money(500, "JPY")) == "500 JPY"
    with pytest.raises(ValueError):
        a + Money(1, "EUR")
    with pytest.raises(TypeError):
        Money(10.5, "USD")  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("amount", "pct", "expected"),
    [
        (1000, Decimal("8.875"), 89),
        (1, Decimal("50"), 1),
        (3, Decimal("50"), 2),
        (1999, Decimal("0"), 0),
        (12345, Decimal("12.5"), 1543),
    ],
)
def test_percent_rounds_half_up(amount: int, pct: Decimal, expected: int) -> None:
    assert percent_of(amount, pct) == expected


def test_tax_included_portion() -> None:
    assert tax_included_portion(1100, Decimal("10")) == 100
    assert tax_included_portion(1000, Decimal("0")) == 0


class S(StrEnum):
    A = "A"
    B = "B"
    C = "C"


def test_state_machine() -> None:
    sm = StateMachine("thing", {S.A: [S.B], S.B: [S.C]})
    sm.check(S.A, S.B)
    assert not sm.can(S.A, S.C)
    with pytest.raises(InvalidStateTransition):
        sm.check(S.C, S.A)


def test_tokens_roundtrip_kind_and_expiry() -> None:
    set_clock(FixedClock(datetime(2026, 1, 1, tzinfo=UTC)))
    try:
        tok = sign_token("staff", {"sub": "x"}, 60)
        assert verify_token("staff", tok)["sub"] == "x"
        with pytest.raises(Unauthenticated):
            verify_token("table", tok)
        with pytest.raises(Unauthenticated):
            verify_token("staff", tok + "tamper")
        set_clock(FixedClock(datetime(2026, 1, 1, 0, 2, tzinfo=UTC)))
        with pytest.raises(Unauthenticated) as exc:
            verify_token("staff", tok)
        assert exc.value.code == "TOKEN_EXPIRED"
    finally:
        reset_clock()


def test_fixed_clock_requires_aware() -> None:
    with pytest.raises(ValueError):
        FixedClock(datetime(2026, 1, 1))
    assert utcnow().tzinfo is not None


def test_rate_limiter() -> None:
    rl = RateLimiter(2, 60)
    rl.hit("k")
    rl.hit("k")
    with pytest.raises(RateLimited):
        rl.hit("k")
    rl.hit("other")
