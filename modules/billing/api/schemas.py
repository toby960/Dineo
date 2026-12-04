"""Billing API schemas. Money is integer minor units; percents are decimal strings."""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator, model_validator

from modules.billing.application.services import Computed, allow_tips, taxes_json
from modules.billing.domain.model import MAX_REASON, balance_due, clean_reason, overpaid
from modules.billing.infrastructure.models import BillDiscountModel, BillModel
from modules.restaurants.public import LocationSettingsData
from shared_kernel.schemas import ApiModel

# ------------------------------------------------------------------ inputs
MAX_MINOR = 10**12  # fits BIGINT with room for sums; same bound as payments


class DiscountIn(ApiModel):
    kind: Literal["percent", "amount"]
    percent: Decimal | None = Field(None, gt=0, le=100, decimal_places=4)
    amount_minor: int | None = Field(None, gt=0, le=MAX_MINOR)
    reason: str = Field(min_length=1, max_length=MAX_REASON)

    @field_validator("reason")
    @classmethod
    def _clean_reason(cls, v: str) -> str:
        return clean_reason(v)

    @model_validator(mode="after")
    def _one_value(self) -> DiscountIn:
        if self.kind == "percent" and (self.percent is None or self.amount_minor is not None):
            raise ValueError("percent discounts need `percent` (and no amount_minor)")
        if self.kind == "amount" and (self.amount_minor is None or self.percent is not None):
            raise ValueError("amount discounts need `amount_minor` (and no percent)")
        return self


class SplitIn(ApiModel):
    mode: Literal["equal"]
    parts: int


# ------------------------------------------------------------------ outputs
class ModifierOut(BaseModel):
    name: str
    price_delta_minor: int


class BillLineOut(BaseModel):
    order_id: uuid.UUID
    order_number: str
    order_item_id: uuid.UUID
    menu_item_id: uuid.UUID
    name: str
    quantity: int
    unit_price_minor: int
    line_total_minor: int
    discount_minor: int
    tax_category: str
    tax_percent: str
    tax_minor: int
    modifiers: list[ModifierOut]


class TaxOut(BaseModel):
    category: str
    name: str
    percent: str
    taxable_minor: int
    tax_minor: int


class DiscountOut(BaseModel):
    id: uuid.UUID
    kind: str
    percent: str | None
    amount_minor: int | None
    reason: str
    created_at: datetime

    @classmethod
    def of(cls, d: BillDiscountModel) -> DiscountOut:
        return cls(
            id=d.id,
            kind=d.kind,
            percent=str(d.percent) if d.percent is not None else None,
            amount_minor=d.amount_minor,
            reason=d.reason,
            created_at=d.created_at,
        )


class BillOut(BaseModel):
    id: uuid.UUID | None  # None for a preview
    status: str  # OPEN | PARTIALLY_PAID | SETTLED | VOID | PREVIEW
    table_session_id: uuid.UUID
    table_id: uuid.UUID | None
    table_label: str | None
    currency: str
    settings_version: int
    subtotal_minor: int
    discount_minor: int
    service_charge_minor: int
    tax_minor: int
    tax_included: bool  # True ⇒ tax_minor is contained in the prices, not added to the total
    total_minor: int
    paid_minor: int
    tip_minor: int
    refunded_minor: int
    balance_due_minor: int
    overpaid_minor: int
    allow_tips: bool
    allow_custom_tip: bool
    tip_options_percent: list[int]
    lines: list[BillLineOut]
    taxes: list[TaxOut]
    discounts: list[DiscountOut]
    created_at: datetime | None
    settled_at: datetime | None

    @classmethod
    def of(cls, b: BillModel) -> BillOut:
        return cls(
            id=b.id,
            status=b.status,
            table_session_id=b.table_session_id,
            table_id=b.table_id,
            table_label=b.table_label,
            currency=b.currency,
            settings_version=b.settings_version,
            subtotal_minor=b.subtotal_minor,
            discount_minor=b.discount_minor,
            service_charge_minor=b.service_charge_minor,
            tax_minor=b.tax_minor,
            tax_included=b.tax_included,
            total_minor=b.total_minor,
            paid_minor=b.paid_minor,
            tip_minor=b.tip_minor,
            refunded_minor=b.refunded_minor,
            balance_due_minor=balance_due(b.total_minor, b.paid_minor),
            overpaid_minor=overpaid(b.total_minor, b.paid_minor),
            allow_tips=b.allow_tips,
            allow_custom_tip=b.allow_custom_tip,
            tip_options_percent=list(b.tip_options_percent),
            lines=[
                BillLineOut(
                    order_id=ln.order_id,
                    order_number=ln.order_number,
                    order_item_id=ln.order_item_id,
                    menu_item_id=ln.menu_item_id,
                    name=ln.name,
                    quantity=ln.quantity,
                    unit_price_minor=ln.unit_price_minor,
                    line_total_minor=ln.line_total_minor,
                    discount_minor=ln.discount_minor,
                    tax_category=ln.tax_category,
                    tax_percent=str(ln.tax_percent),
                    tax_minor=ln.tax_minor,
                    modifiers=[ModifierOut.model_validate(m) for m in ln.modifiers],
                )
                for ln in b.lines
            ],
            taxes=[TaxOut.model_validate(t) for t in b.taxes],
            discounts=[DiscountOut.of(d) for d in b.discounts],
            created_at=b.created_at,
            settled_at=b.settled_at,
        )

    @classmethod
    def preview(
        cls,
        *,
        table_session_id: uuid.UUID,
        settings: LocationSettingsData,
        settings_version: int,
        computed: Computed,
    ) -> BillOut:
        calc = computed.calc
        lines: list[dict[str, Any]] = []
        for (order, ln), res in zip(computed.pairs, calc.lines, strict=True):
            lines.append(
                {
                    "order_id": order.order_id,
                    "order_number": order.order_number,
                    "order_item_id": ln.order_item_id,
                    "menu_item_id": ln.menu_item_id,
                    "name": ln.name,
                    "quantity": ln.quantity,
                    "unit_price_minor": ln.unit_price_minor,
                    "line_total_minor": ln.line_total_minor,
                    "discount_minor": res.discount_minor,
                    "tax_category": res.tax_category,
                    "tax_percent": str(res.tax_percent),
                    "tax_minor": res.tax_minor,
                    "modifiers": [
                        {"name": m.name, "price_delta_minor": m.price_delta_minor} for m in ln.modifiers
                    ],
                }
            )
        return cls.model_validate(
            {
                "id": None,
                "status": "PREVIEW",
                "table_session_id": table_session_id,
                "table_id": None,
                "table_label": None,
                "currency": settings.currency,
                "settings_version": settings_version,
                "subtotal_minor": calc.subtotal_minor,
                "discount_minor": calc.discount_minor,
                "service_charge_minor": calc.service_charge_minor,
                "tax_minor": calc.tax_minor,
                "tax_included": calc.tax_included,
                "total_minor": calc.total_minor,
                "paid_minor": 0,
                "tip_minor": 0,
                "refunded_minor": 0,
                "balance_due_minor": calc.total_minor,
                "overpaid_minor": 0,
                "allow_tips": allow_tips(settings),
                "allow_custom_tip": settings.allow_custom_tip,
                "tip_options_percent": list(settings.tip_options_percent),
                "lines": lines,
                "taxes": taxes_json(calc),
                "discounts": [],
                "created_at": None,
                "settled_at": None,
            }
        )


class CustomerBillOut(BillOut):
    split_allowed: bool  # location split-bill policy (current settings)


class AllocationOut(BaseModel):
    part: int  # 1-based
    amount_minor: int


class SplitOut(BaseModel):
    bill_id: uuid.UUID
    mode: str
    parts: int
    currency: str
    balance_due_minor: int
    allocations: list[AllocationOut]


class BillPage(BaseModel):
    items: list[BillOut]
    total: int
    limit: int
    offset: int
