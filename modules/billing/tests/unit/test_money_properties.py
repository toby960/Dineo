"""Property-style checks of the bill calculation (seeded loops, no extra deps).

Every case is reproducible from its seed. Invariants checked on random bills:
- Σ line discounts == bill discount, 0 ≤ discount ≤ subtotal, every line net ≥ 0
- total == subtotal - discount + service charge + exclusive tax, total ≥ 0
- inclusive tax never exceeds the amount it is contained in
- the tax breakdown adds up to the bill tax and the taxed base
- per-line rounding is exactly half-up (checked against exact Fractions)
- equal split / proportional allocation always sum to the amount, never negative
"""

from __future__ import annotations

import random
from decimal import Decimal
from fractions import Fraction

import pytest

from modules.billing.domain.calculation import (
    STANDARD,
    CalcSettings,
    DiscountInput,
    DiscountKind,
    LineInput,
    TaxRule,
    allocate_proportionally,
    calculate_bill,
    split_equal,
)
from modules.billing.domain.model import BillStatus, balance_due, overpaid, status_for

SEEDS = range(300)
CATEGORIES = [STANDARD, "reduced", "zero", "unknown-category"]


def _half_up(x: Fraction) -> int:
    """Exact half-up rounding for non-negative values."""
    assert x >= 0
    return int(x + Fraction(1, 2))  # floor(x + 1/2)


def _random_settings(rng: random.Random) -> CalcSettings:
    rules = {
        STANDARD: TaxRule(STANDARD, "VAT", Decimal(rng.choice(["0", "5", "8.875", "10", "20", "7.25"]))),
        "reduced": TaxRule("reduced", "Reduced", Decimal(rng.choice(["0", "2.5", "5", "9.5"]))),
        "zero": TaxRule("zero", "Zero", Decimal(0)),
    }
    return CalcSettings(
        prices_include_tax=rng.random() < 0.5,
        tax_rules=rules,
        service_charge_percent=Decimal(rng.choice(["0", "10", "12.5", "15", "18", "0.0001", "50"])),
        service_charge_taxable=rng.random() < 0.5,
    )


def _random_lines(rng: random.Random) -> list[LineInput]:
    n = rng.randint(0, 12)
    out = []
    for i in range(n):
        unit = rng.choice([0, 1, 5, 99, 105, 333, 1250, 1999, rng.randint(0, 100_000)])
        qty = rng.randint(1, 50)
        out.append(LineInput(f"l{i}", unit * qty, rng.choice(CATEGORIES)))
    return out


def _random_discounts(rng: random.Random) -> list[DiscountInput]:
    out: list[DiscountInput] = []
    for _ in range(rng.randint(0, 3)):
        if rng.random() < 0.5:
            out.append(
                DiscountInput(
                    DiscountKind.PERCENT, percent=Decimal(rng.choice(["5", "10", "33.3333", "100"]))
                )
            )
        else:
            out.append(DiscountInput(DiscountKind.AMOUNT, amount_minor=rng.choice([1, 50, 999, 10**9])))
    return out


@pytest.mark.parametrize("seed", SEEDS)
def test_bill_invariants(seed: int) -> None:
    rng = random.Random(seed)
    settings = _random_settings(rng)
    lines = _random_lines(rng)
    discounts = _random_discounts(rng)
    calc = calculate_bill(lines, settings, discounts)

    subtotal = sum(ln.line_total_minor for ln in lines)
    assert calc.subtotal_minor == subtotal
    assert 0 <= calc.discount_minor <= subtotal
    assert sum(r.discount_minor for r in calc.lines) == calc.discount_minor
    for ln, r in zip(lines, calc.lines, strict=True):
        assert 0 <= r.discount_minor <= ln.line_total_minor
        assert r.net_minor == ln.line_total_minor - r.discount_minor >= 0
        # exact half-up rounding of each line's tax
        rate = Fraction(str(r.tax_percent))
        exact = Fraction(r.net_minor) * rate / (100 + rate if settings.prices_include_tax else 100)
        assert r.tax_minor == _half_up(exact), (seed, r)
        if settings.prices_include_tax:
            assert r.tax_minor <= r.net_minor

    net = subtotal - calc.discount_minor
    sc_exact = Fraction(net) * Fraction(str(settings.service_charge_percent)) / 100
    assert calc.service_charge_minor == _half_up(sc_exact)
    if not settings.service_charge_taxable:
        assert calc.service_charge_tax_minor == 0

    exclusive = 0 if settings.prices_include_tax else calc.tax_minor
    assert calc.total_minor == net + calc.service_charge_minor + exclusive
    assert calc.total_minor >= 0
    assert calc.tax_minor == sum(r.tax_minor for r in calc.lines) + calc.service_charge_tax_minor

    # breakdown adds up
    assert sum(t.tax_minor for t in calc.taxes) == calc.tax_minor
    taxed_sc = (
        calc.service_charge_minor if (settings.service_charge_taxable and calc.service_charge_minor) else 0
    )
    assert sum(t.taxable_minor for t in calc.taxes) == net + taxed_sc
    # unknown categories fall back to standard, never vanish
    assert {r.tax_category for r in calc.lines} <= {STANDARD, "reduced", "zero"}


@pytest.mark.parametrize("seed", SEEDS)
def test_calculation_is_deterministic_and_order_independent_in_totals(seed: int) -> None:
    rng = random.Random(seed)
    settings = _random_settings(rng)
    lines = _random_lines(rng)
    discounts = _random_discounts(rng)
    a = calculate_bill(lines, settings, discounts)
    b = calculate_bill(lines, settings, discounts)
    assert a == b
    # Without discounts (no largest-remainder tie-breaking), line order cannot change totals.
    shuffled = lines[:]
    rng.shuffle(shuffled)
    assert calculate_bill(lines, settings).total_minor == calculate_bill(shuffled, settings).total_minor


@pytest.mark.parametrize("seed", SEEDS)
def test_allocation_and_split_sum_exactly(seed: int) -> None:
    rng = random.Random(seed)
    weights = [rng.choice([0, 1, 3, 7, 100, rng.randint(0, 10**6)]) for _ in range(rng.randint(1, 15))]
    if sum(weights) == 0:
        weights[0] = 1
    amount = rng.randint(0, sum(weights))
    parts = allocate_proportionally(amount, weights)
    assert sum(parts) == amount
    assert all(p >= 0 for p in parts)
    # each part is within one minor unit of its exact share
    total_w = sum(weights)
    for p, w in zip(parts, weights, strict=True):
        assert abs(Fraction(p) - Fraction(amount * w, total_w)) < 1
        if w == 0:
            assert p == 0

    due = rng.randint(0, 10**7)
    n = rng.randint(1, 20)
    split = split_equal(due, n)
    assert sum(split) == due and len(split) == n
    assert max(split) - min(split) <= 1
    assert split == sorted(split, reverse=True)  # remainder goes to the first parts


@pytest.mark.parametrize("seed", SEEDS)
def test_balance_never_negative_and_status_consistent(seed: int) -> None:
    rng = random.Random(seed)
    total = rng.randint(0, 10**6)
    paid = 0
    for _ in range(rng.randint(1, 6)):
        paid += rng.randint(0, max(1, total // 2))
        due, extra = balance_due(total, paid), overpaid(total, paid)
        assert due >= 0 and extra >= 0
        assert due == 0 or extra == 0  # never both
        assert total - paid == due - extra
        st = status_for(total, paid, has_lines=True)
        assert (st is BillStatus.SETTLED) == (due == 0)
        if st is BillStatus.OPEN:
            assert paid == 0


@pytest.mark.parametrize(
    ("net", "percent", "included", "expected"),
    [
        # exclusive half-cent boundaries: x.5 rounds up, x.49.. rounds down
        (1010, "5", False, 51),  # 50.5
        (1009, "5", False, 50),  # 50.45
        (1, "50", False, 1),  # 0.5
        (3, "16.6667", False, 1),  # 0.500001
        (2999, "8.875", False, 266),  # 266.16125
        (1000, "8.875", False, 89),  # 88.75
        (100, "0.5", False, 1),  # 0.5
        (99, "0.5", False, 0),  # 0.495
        # inclusive: gross * r / (100 + r)
        (1050, "5", True, 50),  # 50.0
        (1100, "10", True, 100),  # 100.0
        (1155, "10", True, 105),  # 105.0
        (11, "10", True, 1),  # 1.0
        (21, "5", True, 1),  # 1.0
        (31, "5", True, 1),  # 1.476..
        (105, "5", True, 5),  # 5.0
        (33, "10", True, 3),  # 3.0
        (110, "10", True, 10),  # 10.0
        (1265, "15", True, 165),  # 165.0
        (2, "100", True, 1),  # 1.0
        (1, "100", True, 1),  # 0.5 -> 1
    ],
)
def test_half_cent_tax_rounding(net: int, percent: str, included: bool, expected: int) -> None:
    settings = CalcSettings(
        prices_include_tax=included, tax_rules={STANDARD: TaxRule(STANDARD, "T", Decimal(percent))}
    )
    calc = calculate_bill([LineInput("a", net, STANDARD)], settings)
    assert calc.tax_minor == expected
    assert calc.total_minor == (net if included else net + expected)


def test_discount_service_charge_tax_ordering() -> None:
    """Documented order: discount → service charge on the discounted subtotal → tax on the
    discounted lines (+ service charge if taxable). Tips are never part of the bill total."""
    settings = CalcSettings(
        prices_include_tax=False,
        tax_rules={STANDARD: TaxRule(STANDARD, "VAT", Decimal(10))},
        service_charge_percent=Decimal(10),
        service_charge_taxable=True,
    )
    calc = calculate_bill(
        [LineInput("a", 10_000, STANDARD)],
        settings,
        [DiscountInput(DiscountKind.PERCENT, percent=Decimal(20))],
    )
    # 10000 - 2000 = 8000; service 800; tax 800 + 80 = 880; total 9680
    assert (calc.discount_minor, calc.service_charge_minor, calc.tax_minor, calc.total_minor) == (
        2000,
        800,
        880,
        9680,
    )


def test_zero_amount_bill_and_full_comp() -> None:
    settings = CalcSettings(
        prices_include_tax=False,
        tax_rules={STANDARD: TaxRule(STANDARD, "VAT", Decimal(10))},
        service_charge_percent=Decimal(10),
    )
    zero = calculate_bill([LineInput("w", 0, STANDARD)], settings)
    assert zero.total_minor == 0 and zero.tax_minor == 0
    assert status_for(zero.total_minor, 0, has_lines=True) is BillStatus.SETTLED
    comp = calculate_bill(
        [LineInput("a", 999, STANDARD), LineInput("b", 1, STANDARD)],
        settings,
        [DiscountInput(DiscountKind.AMOUNT, amount_minor=10**12)],
    )
    assert comp.discount_minor == 1000 and comp.total_minor == 0
    assert [r.discount_minor for r in comp.lines] == [999, 1]
    # an empty bill is never "settled"
    assert status_for(0, 0, has_lines=False) is BillStatus.OPEN
