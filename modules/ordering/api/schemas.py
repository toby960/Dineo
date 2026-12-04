"""Ordering API schemas. Inputs never carry prices or totals (`extra="forbid"`)."""

from __future__ import annotations

import uuid
from datetime import datetime

from pydantic import BaseModel, Field

from modules.ordering.domain.model import MAX_INSTRUCTIONS, MAX_LINES, MAX_QUANTITY, MAX_REASON
from modules.ordering.infrastructure.models import OrderItemModel, OrderModel, OrderStatusHistoryModel
from shared_kernel.schemas import ApiModel


# ------------------------------------------------------------------ inputs
class CartLineIn(ApiModel):
    menu_item_id: uuid.UUID
    quantity: int = Field(1, ge=1, le=MAX_QUANTITY)
    modifier_option_ids: list[uuid.UUID] = Field(default_factory=list, max_length=30)
    special_instructions: str | None = Field(None, max_length=MAX_INSTRUCTIONS)


class SubmitOrderIn(ApiModel):
    items: list[CartLineIn] = Field(min_length=1, max_length=MAX_LINES)


class StaffSubmitOrderIn(SubmitOrderIn):
    table_session_id: uuid.UUID


class RejectIn(ApiModel):
    reason: str = Field(min_length=1, max_length=MAX_REASON)


class CancelIn(ApiModel):
    reason: str = Field(min_length=1, max_length=MAX_REASON)
    order_item_ids: list[uuid.UUID] | None = Field(None, max_length=MAX_LINES)


# ------------------------------------------------------------------ outputs
class ModifierOut(BaseModel):
    modifier_option_id: uuid.UUID
    group_name: str
    name: str
    price_delta_minor: int


class OrderItemOut(BaseModel):
    id: uuid.UUID
    menu_item_id: uuid.UUID
    name: str
    quantity: int
    unit_price_minor: int
    line_total_minor: int
    tax_category: str
    status: str
    special_instructions: str | None
    modifiers: list[ModifierOut]

    @classmethod
    def of(cls, i: OrderItemModel) -> OrderItemOut:
        return cls(
            id=i.id,
            menu_item_id=i.menu_item_id,
            name=i.name,
            quantity=i.quantity,
            unit_price_minor=i.unit_price_minor,
            line_total_minor=i.line_total_minor,
            tax_category=i.tax_category,
            status=i.status,
            special_instructions=i.special_instructions,
            modifiers=[
                ModifierOut(
                    modifier_option_id=m.modifier_option_id,
                    group_name=m.group_name,
                    name=m.name,
                    price_delta_minor=m.price_delta_minor,
                )
                for m in i.modifiers
            ],
        )


class OrderOut(BaseModel):
    id: uuid.UUID
    number: str
    status: str
    source: str
    table_session_id: uuid.UUID | None
    table_id: uuid.UUID | None
    table_label: str | None
    currency: str
    subtotal_minor: int  # excludes cancelled items; tax/service are on the bill
    requires_acceptance: bool
    menu_version_id: uuid.UUID
    status_reason: str | None
    submitted_at: datetime
    accepted_at: datetime | None
    rejected_at: datetime | None
    preparation_started_at: datetime | None
    ready_at: datetime | None
    served_at: datetime | None
    completed_at: datetime | None
    cancelled_at: datetime | None
    items: list[OrderItemOut]

    @classmethod
    def fields_of(cls, o: OrderModel) -> dict[str, object]:
        return {
            "id": o.id,
            "number": o.number,
            "status": o.status,
            "source": o.source,
            "table_session_id": o.table_session_id,
            "table_id": o.table_id,
            "table_label": o.table_label,
            "currency": o.currency,
            "subtotal_minor": o.subtotal_minor,
            "requires_acceptance": o.requires_acceptance,
            "menu_version_id": o.menu_version_id,
            "status_reason": o.status_reason,
            "submitted_at": o.submitted_at,
            "accepted_at": o.accepted_at,
            "rejected_at": o.rejected_at,
            "preparation_started_at": o.preparation_started_at,
            "ready_at": o.ready_at,
            "served_at": o.served_at,
            "completed_at": o.completed_at,
            "cancelled_at": o.cancelled_at,
            "items": [OrderItemOut.of(i) for i in o.items],
        }

    @classmethod
    def of(cls, o: OrderModel) -> OrderOut:
        return cls.model_validate(cls.fields_of(o))


class CustomerOrderOut(OrderOut):
    cancellable_until: datetime | None  # None once the customer can no longer cancel

    @classmethod
    def build(cls, o: OrderModel, cancellable_until: datetime | None) -> CustomerOrderOut:
        return cls.model_validate({**cls.fields_of(o), "cancellable_until": cancellable_until})


class CustomerOrderList(BaseModel):
    items: list[CustomerOrderOut]


class HistoryOut(BaseModel):
    from_status: str | None
    to_status: str
    actor_type: str
    actor_id: str
    reason: str | None
    occurred_at: datetime

    @classmethod
    def of(cls, h: OrderStatusHistoryModel) -> HistoryOut:
        return cls(
            from_status=h.from_status,
            to_status=h.to_status,
            actor_type=h.actor_type,
            actor_id=h.actor_id,
            reason=h.reason,
            occurred_at=h.occurred_at,
        )


class StaffOrderOut(OrderOut):
    placed_by_type: str
    placed_by_id: str
    history: list[HistoryOut]

    @classmethod
    def build(cls, o: OrderModel, history: list[OrderStatusHistoryModel]) -> StaffOrderOut:
        return cls.model_validate(
            {
                **cls.fields_of(o),
                "placed_by_type": o.placed_by_type,
                "placed_by_id": o.placed_by_id,
                "history": [HistoryOut.of(h) for h in history],
            }
        )


class OrderPage(BaseModel):
    items: list[OrderOut]
    total: int
    limit: int
    offset: int
