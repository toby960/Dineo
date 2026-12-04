from __future__ import annotations

from decimal import Decimal

import pytest

from modules.billing.domain.calculation import (
    CalcSettings,
    DiscountInput,
    DiscountKind,
    LineInput,
    TaxRule,
    allocate_proportionally,
    calculate_bill,
    discount_amount,
    split_equal,
)
from modules.billing.domain.model import BillStatus, balance_due, overpaid, status_for

D = Decimal


def settings(
    std: str = "10",
    reduced: str | None = None,
    *,
    inclusive: bool = False,
    sc: str = "0",
    sc_taxable: bool = False,
) -> CalcSettings:
    rules = {"standard": TaxRule("standard", "VAT", D(std))}
    if reduced is not None:
        rules["reduced"] = TaxRule("reduced", "Reduced VAT", D(reduced))
    return CalcSettings(
        prices_include_tax=inclusive,
        tax_rules=rules,
        service_charge_percent=D(sc),
        service_charge_taxable=sc_taxable,
    )


def L(amount: int, cat: str = "standard", key: str | None = None) -> LineInput:
    return LineInput(key or f"k{amount}-{cat}", amount, cat)


def pct(p: str) -> DiscountInput:
    return DiscountInput(DiscountKind.PERCENT, percent=D(p))


def amt(a: int) -> DiscountInput:
    return DiscountInput(DiscountKind.AMOUNT, amount_minor=a)


def check_invariant(c) -> None:  # type: ignore[no-untyped-def]
    assert (
        c.total_minor == c.subtotal_minor - c.discount_minor + c.service_charge_minor + c.exclusive_tax_minor
    )
    assert sum(ln.discount_minor for ln in c.lines) == c.discount_minor
    assert sum(t.tax_minor for t in c.taxes) == c.tax_minor
    assert c.total_minor >= 0


# ------------------------------------------------------------------ tax exclusive
def test_exclusive_single_line_rounds_half_up() -> None:
    c = calculate_bill([L(1000)], settings("8.875"))
    assert (c.subtotal_minor, c.tax_minor, c.total_minor) == (1000, 89, 1089)  # 88.75 -> 89
    assert not c.tax_included
    check_invariant(c)


def test_exclusive_multiple_categories() -> None:
    c = calculate_bill([L(1250), L(900, "reduced"), L(333)], settings("10", "5"))
    assert [ln.tax_minor for ln in c.lines] == [125, 45, 33]  # 33.3 -> 33
    assert (c.subtotal_minor, c.tax_minor, c.total_minor) == (2483, 203, 2686)
    buckets = {t.category: (t.taxable_minor, t.tax_minor, t.name) for t in c.taxes}
    assert buckets == {"reduced": (900, 45, "Reduced VAT"), "standard": (1583, 158, "VAT")}
    check_invariant(c)


def test_rounding_is_per_line_not_on_the_sum() -> None:
    c = calculate_bill([L(5, key="a"), L(5, key="b")], settings("10"))
    assert [ln.tax_minor for ln in c.lines] == [1, 1]  # 0.5 -> 1 each (sum-level would give 1)
    assert c.tax_minor == 2


def test_unknown_category_falls_back_to_standard() -> None:
    c = calculate_bill([L(1000, "alcohol")], settings("10", "5"))
    assert c.lines[0].tax_category == "standard" and c.lines[0].tax_percent == D("10")
    assert c.tax_minor == 100


def test_zero_rate() -> None:
    c = calculate_bill([L(1999)], settings("0"))
    assert (c.tax_minor, c.total_minor) == (0, 1999)


# ------------------------------------------------------------------ tax inclusive
def test_inclusive_tax_is_contained_not_added() -> None:
    c = calculate_bill([L(1100)], settings("10", inclusive=True))
    assert (c.tax_minor, c.total_minor, c.tax_included) == (100, 1100, True)
    assert c.exclusive_tax_minor == 0
    check_invariant(c)


def test_inclusive_rounding_and_categories() -> None:
    c = calculate_bill([L(1000), L(1050, "reduced")], settings("8", "5", inclusive=True))
    assert [ln.tax_minor for ln in c.lines] == [74, 50]  # 74.07 -> 74; 50.0
    assert c.total_minor == 2050
    check_invariant(c)


# ------------------------------------------------------------------ discounts
def test_percent_discount_prorated_across_lines_for_tax() -> None:
    c = calculate_bill([L(1000), L(500, "reduced")], settings("10", "5"), [pct("10")])
    assert c.discount_minor == 150
    assert [ln.discount_minor for ln in c.lines] == [100, 50]
    assert [ln.net_minor for ln in c.lines] == [900, 450]
    assert [ln.tax_minor for ln in c.lines] == [90, 23]  # 22.5 -> 23
    assert c.total_minor == 1500 - 150 + 113
    check_invariant(c)


def test_amount_discount_prorated_with_largest_remainder() -> None:
    c = calculate_bill([L(1, key="a"), L(1, key="b"), L(1, key="c")], settings("0"), [amt(2)])
    assert [ln.discount_minor for ln in c.lines] == [1, 1, 0]
    c = calculate_bill([L(1000), L(500, key="x"), L(500, key="y")], settings("10"), [amt(100)])
    assert [ln.discount_minor for ln in c.lines] == [50, 25, 25]
    check_invariant(c)


def test_discount_capped_at_subtotal() -> None:
    c = calculate_bill([L(1500)], settings("10", sc="10"), [amt(5000)])
    assert (c.discount_minor, c.service_charge_minor, c.tax_minor, c.total_minor) == (1500, 0, 0, 0)
    check_invariant(c)


def test_multiple_discounts_add_up() -> None:
    assert discount_amount(1000, [pct("10"), amt(50)]) == 150
    assert discount_amount(1000, [pct("12.5")]) == 125
    assert discount_amount(999, [pct("50")]) == 500  # 499.5 -> 500


def test_invalid_discounts_rejected() -> None:
    with pytest.raises(ValueError):
        discount_amount(100, [pct("101")])
    with pytest.raises(ValueError):
        discount_amount(100, [DiscountInput(DiscountKind.AMOUNT, amount_minor=-1)])


# ------------------------------------------------------------------ service charge
def test_service_charge_not_taxable() -> None:
    c = calculate_bill([L(2000)], settings("10", sc="12.5"))
    assert (c.service_charge_minor, c.tax_minor, c.total_minor) == (250, 200, 2450)
    check_invariant(c)


def test_service_charge_taxable_at_standard_rate() -> None:
    c = calculate_bill([L(2000)], settings("10", sc="12.5", sc_taxable=True))
    assert (c.service_charge_tax_minor, c.tax_minor, c.total_minor) == (25, 225, 2475)
    assert {t.category: t.taxable_minor for t in c.taxes} == {"standard": 2250}
    check_invariant(c)


def test_service_charge_applies_to_discounted_subtotal() -> None:
    c = calculate_bill([L(2000)], settings("10", sc="12.5", sc_taxable=True), [pct("10")])
    assert c.discount_minor == 200
    assert c.service_charge_minor == 225
    assert c.service_charge_tax_minor == 23  # 22.5 -> 23
    assert c.total_minor == 2000 - 200 + 225 + 180 + 23
    check_invariant(c)


def test_service_charge_taxable_inclusive_prices() -> None:
    c = calculate_bill([L(1100)], settings("10", inclusive=True, sc="10", sc_taxable=True))
    assert (c.service_charge_minor, c.service_charge_tax_minor) == (110, 10)
    assert (c.tax_minor, c.total_minor) == (110, 1210)
    check_invariant(c)


# ------------------------------------------------------------------ currency / empty
def test_zero_decimal_currency_jpy() -> None:
    # amounts are already in yen (minor unit = 1 yen); rounding is to whole yen
    c = calculate_bill([L(999), L(1000, "reduced")], settings("10", "8"))
    assert [ln.tax_minor for ln in c.lines] == [100, 80]  # 99.9 -> 100
    assert c.total_minor == 2179
    c = calculate_bill([L(1080)], settings("8", inclusive=True))
    assert (c.tax_minor, c.total_minor) == (80, 1080)


def test_empty_bill() -> None:
    c = calculate_bill([], settings("10", sc="10"), [pct("10")])
    assert (c.subtotal_minor, c.discount_minor, c.service_charge_minor, c.tax_minor, c.total_minor) == (
        0,
        0,
        0,
        0,
        0,
    )
    assert c.lines == () and c.taxes == ()


def test_negative_line_rejected() -> None:
    with pytest.raises(ValueError):
        calculate_bill([L(-1)], settings())


# ------------------------------------------------------------------ allocation & split
@pytest.mark.parametrize(
    ("amount", "weights", "expected"),
    [
        (100, [1, 1, 1], [34, 33, 33]),
        (10, [3, 7], [3, 7]),
        (0, [0, 0], [0, 0]),
        (7, [0, 5, 0], [0, 7, 0]),
        (5, [2, 2, 1], [2, 2, 1]),
    ],
)
def test_allocate_proportionally(amount: int, weights: list[int], expected: list[int]) -> None:
    out = allocate_proportionally(amount, weights)
    assert out == expected and sum(out) == amount


def test_allocate_requires_weights_for_nonzero_amount() -> None:
    with pytest.raises(ValueError):
        allocate_proportionally(1, [0, 0])


@pytest.mark.parametrize(
    ("amount", "parts", "expected"),
    [(1000, 3, [334, 333, 333]), (1001, 3, [334, 334, 333]), (10, 2, [5, 5]), (1, 3, [1, 0, 0])],
)
def test_split_equal_remainder_to_first_parts(amount: int, parts: int, expected: list[int]) -> None:
    out = split_equal(amount, parts)
    assert out == expected and sum(out) == amount


def test_split_equal_invalid() -> None:
    with pytest.raises(ValueError):
        split_equal(100, 0)
    with pytest.raises(ValueError):
        split_equal(-1, 2)


# ------------------------------------------------------------------ bill status rules
def test_balance_and_overpayment() -> None:
    assert balance_due(1000, 400) == 600
    assert balance_due(1000, 1200) == 0
    assert overpaid(1000, 1200) == 200
    assert overpaid(1000, 999) == 0


def test_status_for() -> None:
    assert status_for(1000, 0, True) is BillStatus.OPEN
    assert status_for(1000, 1, True) is BillStatus.PARTIALLY_PAID
    assert status_for(1000, 1000, True) is BillStatus.SETTLED
    assert status_for(1000, 1500, True) is BillStatus.SETTLED
    assert status_for(0, 0, True) is BillStatus.SETTLED  # fully comped
    assert status_for(0, 0, False) is BillStatus.OPEN
