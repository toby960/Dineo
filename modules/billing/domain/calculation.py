"""Bill calculation: a pure, deterministic function (no I/O). Integer minor units only.

Order of operations (documented in README.md):

1. subtotal        = Σ line_total (line_total = unit price incl. modifiers * qty, from ordering).
2. discount        = Σ percent discounts (round half-up of subtotal * p / 100, each)
                     + Σ amount discounts; capped at subtotal.
                     Pro-rated across lines in proportion to line_total (largest-remainder
                     method: floors first, the leftover minor units go to the lines with the
                     largest fractional remainder, ties to the earlier line) so that
                     Σ line_discount == discount exactly.
3. line net        = line_total - line_discount.
4. service charge  = round half-up((subtotal - discount) * service_charge_percent / 100).
5. tax per line    = round half-up per line on line net, at the rate of the line's tax category
                     (unknown categories fall back to "standard"):
                       exclusive prices: net * r / 100          (added to the total)
                       inclusive prices: net * r / (100 + r)    (already contained; not added)
   service-charge tax (only if service_charge_taxable): same formula on the service charge at
   the "standard" rate.
6. total           = subtotal - discount + service_charge + exclusive tax.
   Invariant: total ≥ 0. balance_due = max(total - paid, 0) (computed by the aggregate).
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal
from enum import StrEnum

from shared_kernel.money import percent_of, tax_included_portion

STANDARD = "standard"


class DiscountKind(StrEnum):
    PERCENT = "percent"
    AMOUNT = "amount"


@dataclass(frozen=True)
class LineInput:
    key: str  # caller-defined (order_item_id)
    line_total_minor: int
    tax_category: str


@dataclass(frozen=True)
class DiscountInput:
    kind: DiscountKind
    percent: Decimal | None = None
    amount_minor: int | None = None


@dataclass(frozen=True)
class TaxRule:
    category: str
    name: str
    percent: Decimal


@dataclass(frozen=True)
class CalcSettings:
    prices_include_tax: bool
    tax_rules: Mapping[str, TaxRule]  # by category; must contain "standard"
    service_charge_percent: Decimal = Decimal(0)
    service_charge_taxable: bool = False

    def rule(self, category: str) -> TaxRule:
        found = self.tax_rules.get(category) or self.tax_rules.get(STANDARD)
        return found or TaxRule(STANDARD, "Tax", Decimal(0))


@dataclass(frozen=True)
class LineResult:
    key: str
    line_total_minor: int
    discount_minor: int
    net_minor: int
    tax_category: str  # effective category after fallback
    tax_percent: Decimal
    tax_minor: int


@dataclass(frozen=True)
class TaxBucket:
    category: str
    name: str
    percent: Decimal
    taxable_minor: int
    tax_minor: int


@dataclass(frozen=True)
class BillCalculation:
    lines: tuple[LineResult, ...]
    subtotal_minor: int
    discount_minor: int
    service_charge_minor: int
    service_charge_tax_minor: int
    tax_minor: int  # all tax (lines + service charge)
    tax_included: bool  # True ⇒ tax_minor is contained in prices, not added
    total_minor: int
    taxes: tuple[TaxBucket, ...]

    @property
    def exclusive_tax_minor(self) -> int:
        return 0 if self.tax_included else self.tax_minor


def discount_amount(subtotal_minor: int, discounts: Sequence[DiscountInput]) -> int:
    total = 0
    for d in discounts:
        if d.kind is DiscountKind.PERCENT:
            if d.percent is None or not Decimal(0) <= d.percent <= Decimal(100):
                raise ValueError("percent discount must be within 0..100")
            total += percent_of(subtotal_minor, d.percent)
        else:
            if d.amount_minor is None or d.amount_minor < 0:
                raise ValueError("amount discount must be >= 0")
            total += d.amount_minor
    return min(total, subtotal_minor)


def allocate_proportionally(amount: int, weights: Sequence[int]) -> list[int]:
    """Split `amount` across `weights` (non-negative ints) so the parts sum exactly to `amount`.

    Largest-remainder method; ties go to the earlier index. All-zero weights ⇒ all zeros
    (amount must then be 0).
    """
    total_w = sum(weights)
    if amount == 0 or total_w == 0:
        if amount != 0:
            raise ValueError("cannot allocate a non-zero amount over zero weights")
        return [0] * len(weights)
    floors = [amount * w // total_w for w in weights]
    remainders = [amount * w % total_w for w in weights]
    leftover = amount - sum(floors)
    order = sorted(range(len(weights)), key=lambda i: (-remainders[i], i))
    for i in order[:leftover]:
        floors[i] += 1
    return floors


def split_equal(amount_minor: int, parts: int) -> list[int]:
    """Equal split; the remainder (in minor units) goes to the first parts. Σ == amount."""
    if parts < 1:
        raise ValueError("parts must be >= 1")
    if amount_minor < 0:
        raise ValueError("amount must be >= 0")
    base, rem = divmod(amount_minor, parts)
    return [base + (1 if i < rem else 0) for i in range(parts)]


def _tax(amount_minor: int, percent: Decimal, included: bool) -> int:
    return tax_included_portion(amount_minor, percent) if included else percent_of(amount_minor, percent)


def calculate_bill(
    lines: Sequence[LineInput],
    settings: CalcSettings,
    discounts: Sequence[DiscountInput] = (),
) -> BillCalculation:
    for ln in lines:
        if ln.line_total_minor < 0:
            raise ValueError("line totals must be >= 0")
    subtotal = sum(ln.line_total_minor for ln in lines)
    discount = discount_amount(subtotal, discounts)
    line_discounts = allocate_proportionally(discount, [ln.line_total_minor for ln in lines])
    included = settings.prices_include_tax

    results: list[LineResult] = []
    buckets: dict[str, list[int]] = {}
    for ln, ld in zip(lines, line_discounts, strict=True):
        rule = settings.rule(ln.tax_category)
        net = ln.line_total_minor - ld
        tax = _tax(net, rule.percent, included)
        results.append(LineResult(ln.key, ln.line_total_minor, ld, net, rule.category, rule.percent, tax))
        b = buckets.setdefault(rule.category, [0, 0])
        b[0] += net
        b[1] += tax

    service_charge = percent_of(subtotal - discount, settings.service_charge_percent)
    sc_tax = 0
    if settings.service_charge_taxable and service_charge:
        std = settings.rule(STANDARD)
        sc_tax = _tax(service_charge, std.percent, included)
        b = buckets.setdefault(std.category, [0, 0])
        b[0] += service_charge
        b[1] += sc_tax

    tax_total = sum(r.tax_minor for r in results) + sc_tax
    exclusive_tax = 0 if included else tax_total
    total = subtotal - discount + service_charge + exclusive_tax
    taxes = tuple(
        TaxBucket(cat, settings.rule(cat).name, settings.rule(cat).percent, v[0], v[1])
        for cat, v in sorted(buckets.items())
    )
    return BillCalculation(
        lines=tuple(results),
        subtotal_minor=subtotal,
        discount_minor=discount,
        service_charge_minor=service_charge,
        service_charge_tax_minor=sc_tax,
        tax_minor=tax_total,
        tax_included=included,
        total_minor=total,
        taxes=taxes,
    )
