"""Money in integer minor units. Never use floats for money."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal

_MINOR_UNITS: dict[str, int] = {"JPY": 0, "KRW": 0, "BHD": 3, "KWD": 3}


def minor_unit_exponent(currency: str) -> int:
    return _MINOR_UNITS.get(currency.upper(), 2)


def round_half_up(value: Decimal) -> int:
    return int(value.quantize(Decimal(1), rounding=ROUND_HALF_UP))


def percent_of(amount_minor: int, percent: Decimal) -> int:
    """`percent` is e.g. Decimal('8.875') for 8.875%. Rounded half-up to a minor unit."""
    return round_half_up(Decimal(amount_minor) * percent / Decimal(100))


def tax_included_portion(gross_minor: int, percent: Decimal) -> int:
    """Tax contained in a tax-inclusive gross amount, rounded half-up."""
    if percent == 0:
        return 0
    return round_half_up(Decimal(gross_minor) * percent / (Decimal(100) + percent))


@dataclass(frozen=True, slots=True)
class Money:
    amount_minor: int
    currency: str

    def __post_init__(self) -> None:
        if not isinstance(self.amount_minor, int) or isinstance(self.amount_minor, bool):
            raise TypeError("amount_minor must be int")
        if len(self.currency) != 3 or not self.currency.isupper():
            raise ValueError(f"invalid currency {self.currency!r}")

    @classmethod
    def zero(cls, currency: str) -> Money:
        return cls(0, currency)

    def _check(self, other: Money) -> None:
        if other.currency != self.currency:
            raise ValueError(f"currency mismatch {self.currency} != {other.currency}")

    def __add__(self, other: Money) -> Money:
        self._check(other)
        return Money(self.amount_minor + other.amount_minor, self.currency)

    def __sub__(self, other: Money) -> Money:
        self._check(other)
        return Money(self.amount_minor - other.amount_minor, self.currency)

    def times(self, quantity: int) -> Money:
        return Money(self.amount_minor * quantity, self.currency)

    def percent(self, percent: Decimal) -> Money:
        return Money(percent_of(self.amount_minor, percent), self.currency)

    def to_decimal(self) -> Decimal:
        return Decimal(self.amount_minor).scaleb(-minor_unit_exponent(self.currency))

    def __str__(self) -> str:
        return f"{self.to_decimal():.{minor_unit_exponent(self.currency)}f} {self.currency}"
