"""Location operating settings (CLAUDE.md §7.2, §19). Pure, validated, versioned."""

from __future__ import annotations

import zoneinfo
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

OrderAcceptance = Literal["auto", "manual"]
PaymentTiming = Literal["after_dining", "before_preparation"]
SplitPolicy = Literal["disabled", "equal_and_amount"]


class TaxRate(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    category: str = Field(min_length=1, max_length=40)
    name: str = Field(min_length=1, max_length=80)
    percent: Decimal = Field(ge=0, le=100, decimal_places=4)


class LocationSettingsData(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    currency: str = Field("USD", pattern=r"^[A-Z]{3}$")
    timezone: str = "UTC"
    locale: str = Field("en-US", max_length=20)
    prices_include_tax: bool = False
    tax_rates: list[TaxRate] = Field(
        default_factory=lambda: [TaxRate(category="standard", name="Sales tax", percent=Decimal("0"))]
    )
    service_charge_percent: Decimal = Field(Decimal("0"), ge=0, le=50, decimal_places=4)
    service_charge_taxable: bool = False
    tip_options_percent: list[int] = Field(default_factory=lambda: [10, 15, 20])
    allow_custom_tip: bool = True
    order_acceptance: OrderAcceptance = "auto"
    payment_timing: PaymentTiming = "after_dining"
    split_bill_policy: SplitPolicy = "equal_and_amount"
    shared_table_sessions: bool = True
    customer_cancel_window_seconds: int = Field(60, ge=0, le=3600)
    auto_available_after_cleaning: bool = True
    table_session_idle_timeout_minutes: int = Field(240, ge=15, le=24 * 60)
    business_hours: dict[str, list[tuple[str, str]]] = Field(default_factory=dict)

    @field_validator("timezone")
    @classmethod
    def _tz(cls, v: str) -> str:
        try:
            zoneinfo.ZoneInfo(v)
        except (zoneinfo.ZoneInfoNotFoundError, ValueError) as exc:
            raise ValueError(f"unknown timezone {v}") from exc
        return v

    @field_validator("tip_options_percent")
    @classmethod
    def _tips(cls, v: list[int]) -> list[int]:
        if len(v) > 5 or any(t < 0 or t > 100 for t in v):
            raise ValueError("up to 5 tip options between 0 and 100")
        return sorted(set(v))

    @model_validator(mode="after")
    def _unique_tax_categories(self) -> LocationSettingsData:
        cats = [t.category for t in self.tax_rates]
        if len(cats) != len(set(cats)):
            raise ValueError("tax categories must be unique")
        if "standard" not in cats:
            raise ValueError("a 'standard' tax category is required")
        return self

    def tax_percent(self, category: str) -> Decimal:
        for t in self.tax_rates:
            if t.category == category:
                return t.percent
        return self.tax_percent("standard") if category != "standard" else Decimal(0)
