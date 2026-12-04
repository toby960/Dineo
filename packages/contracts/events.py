"""Event payload schemas (v1). The envelope is shared_kernel.events.EventEnvelope.

Rules: events are facts; never change a published version (add *.v2 instead);
consumers ignore unknown fields; no secrets, card data or unnecessary PII.
Money is integer minor units. IDs are UUID strings.
"""

from __future__ import annotations

import uuid
from typing import Literal

from pydantic import BaseModel, ConfigDict


class _Payload(BaseModel):
    model_config = ConfigDict(extra="ignore", frozen=True)


# ---------------------------------------------------------------- tables (producer: tables)
class TableSessionOpenedV1(_Payload):
    table_id: uuid.UUID
    table_session_id: uuid.UUID
    table_label: str


class TableSessionClosedV1(_Payload):
    table_id: uuid.UUID
    table_session_id: uuid.UUID
    reason: str


class TableStatusChangedV1(_Payload):
    table_id: uuid.UUID
    table_label: str
    table_session_id: uuid.UUID | None
    from_status: str
    status: str


class TableAssistanceRequestedV1(_Payload):
    table_id: uuid.UUID
    table_session_id: uuid.UUID
    table_label: str
    reason: str  # short category, e.g. "help", "allergy_question", "payment"


class TablePaymentCompletedV1(_Payload):
    table_id: uuid.UUID
    table_session_id: uuid.UUID
    bill_id: uuid.UUID
    table_label: str | None = None  # additive, optional


class TableAssistanceClearedV1(_Payload):
    table_id: uuid.UUID
    table_session_id: uuid.UUID | None
    cleared_by: str


class TableVacatedV1(_Payload):
    table_id: uuid.UUID
    table_session_id: uuid.UUID | None
    table_label: str


class TableAvailableV1(_Payload):
    table_id: uuid.UUID
    table_label: str


# ---------------------------------------------------------------- ordering (producer: ordering)
class OrderItemModifierV1(_Payload):
    modifier_option_id: uuid.UUID
    name: str
    price_delta_minor: int


class OrderItemV1(_Payload):
    order_item_id: uuid.UUID
    menu_item_id: uuid.UUID
    name: str
    quantity: int
    unit_price_minor: int  # base price + modifier deltas
    line_total_minor: int
    modifiers: list[OrderItemModifierV1]
    special_instructions: str | None
    station_ids: list[uuid.UUID]  # kitchen routing from menu config; may be empty
    tax_category: str


class OrderSubmittedV1(_Payload):
    order_id: uuid.UUID
    order_number: str  # human-friendly, unique per location per day
    table_session_id: uuid.UUID | None
    table_id: uuid.UUID | None
    table_label: str | None
    source: Literal["customer_qr", "staff", "phone", "manual"]
    menu_version_id: uuid.UUID
    currency: str
    subtotal_minor: int
    items: list[OrderItemV1]
    requires_acceptance: bool  # False => order is auto-accepted (order.accepted follows)


class OrderAcceptedV1(_Payload):
    order_id: uuid.UUID
    order_number: str
    table_session_id: uuid.UUID | None


class OrderRejectedV1(_Payload):
    order_id: uuid.UUID
    table_session_id: uuid.UUID | None
    reason: str


class OrderReadyV1(_Payload):
    """All non-cancelled items of the order are ready (emitted by ordering)."""

    order_id: uuid.UUID
    order_number: str
    table_session_id: uuid.UUID | None
    table_id: uuid.UUID | None
    table_label: str | None


class OrderServedV1(_Payload):
    order_id: uuid.UUID
    order_number: str
    table_session_id: uuid.UUID | None
    table_id: uuid.UUID | None


class OrderCancelledV1(_Payload):
    order_id: uuid.UUID
    table_session_id: uuid.UUID | None
    reason: str
    order_item_ids: list[uuid.UUID]  # items cancelled (all items when whole order)
    whole_order: bool


class OrderStatusChangedV1(_Payload):
    order_id: uuid.UUID
    table_session_id: uuid.UUID | None
    from_status: str
    status: str


# ---------------------------------------------------------------- kitchen (producer: kitchen)
class OrderItemPreparationStartedV1(_Payload):
    order_id: uuid.UUID
    order_item_id: uuid.UUID
    ticket_id: uuid.UUID
    station_id: uuid.UUID | None


class OrderItemReadyV1(_Payload):
    order_id: uuid.UUID
    order_item_id: uuid.UUID
    ticket_id: uuid.UUID
    station_id: uuid.UUID | None


# ---------------------------------------------------------------- billing (producer: billing)
class BillCreatedV1(_Payload):
    bill_id: uuid.UUID
    table_session_id: uuid.UUID
    table_id: uuid.UUID
    currency: str
    total_minor: int


class BillSettledV1(_Payload):
    bill_id: uuid.UUID
    table_session_id: uuid.UUID
    table_id: uuid.UUID
    currency: str
    total_minor: int
    paid_minor: int
    tip_minor: int


# ---------------------------------------------------------------- payments (producer: payments)
class PaymentInitiatedV1(_Payload):
    payment_id: uuid.UUID
    bill_id: uuid.UUID
    table_session_id: uuid.UUID
    amount_minor: int  # applied to bill balance
    tip_minor: int
    currency: str
    provider: str


class PaymentSucceededV1(_Payload):
    payment_id: uuid.UUID
    bill_id: uuid.UUID
    table_session_id: uuid.UUID
    amount_minor: int
    tip_minor: int
    currency: str
    provider: str
    provider_reference: str
    method: Literal["card", "cash", "external_terminal", "other"]


class PaymentFailedV1(_Payload):
    payment_id: uuid.UUID
    bill_id: uuid.UUID
    table_session_id: uuid.UUID
    reason: str


class PaymentRefundedV1(_Payload):
    payment_id: uuid.UUID
    refund_id: uuid.UUID
    bill_id: uuid.UUID
    table_session_id: uuid.UUID
    amount_minor: int
    currency: str


# ---------------------------------------------------------------- tasks (producer: tasks)
TaskKind = Literal["SERVE_ORDER", "ASSIST_TABLE", "CLEAR_TABLE", "CLEAN_TABLE", "OTHER"]


class TaskCreatedV1(_Payload):
    task_id: uuid.UUID
    kind: TaskKind
    table_id: uuid.UUID | None
    table_session_id: uuid.UUID | None
    order_id: uuid.UUID | None


class TaskCompletedV1(_Payload):
    task_id: uuid.UUID
    kind: TaskKind
    table_id: uuid.UUID | None
    table_session_id: uuid.UUID | None
    order_id: uuid.UUID | None
    completed_by: str


class TaskCancelledV1(_Payload):
    task_id: uuid.UUID
    kind: TaskKind
    table_id: uuid.UUID | None
    table_session_id: uuid.UUID | None
    order_id: uuid.UUID | None
    cancelled_by: str
    reason: str


# ---------------------------------------------------------------- kitchen hints
class KitchenTicketUpdatedV1(_Payload):
    """Realtime hint for KDS screens (bump/recall/start); no business consumers."""

    ticket_id: uuid.UUID
    order_id: uuid.UUID
    station_id: uuid.UUID | None
    status: str


# ---------------------------------------------------------------- registry
EVENT_SCHEMAS: dict[str, type[BaseModel]] = {
    "table.session_opened.v1": TableSessionOpenedV1,
    "table.session_closed.v1": TableSessionClosedV1,
    "table.status_changed.v1": TableStatusChangedV1,
    "table.assistance_requested.v1": TableAssistanceRequestedV1,
    "table.payment_completed.v1": TablePaymentCompletedV1,
    "table.vacated.v1": TableVacatedV1,
    "table.available.v1": TableAvailableV1,
    "table.assistance_cleared.v1": TableAssistanceClearedV1,
    "order.submitted.v1": OrderSubmittedV1,
    "order.accepted.v1": OrderAcceptedV1,
    "order.rejected.v1": OrderRejectedV1,
    "order.ready.v1": OrderReadyV1,
    "order.served.v1": OrderServedV1,
    "order.cancelled.v1": OrderCancelledV1,
    "order.status_changed.v1": OrderStatusChangedV1,
    "order.item_preparation_started.v1": OrderItemPreparationStartedV1,
    "order.item_ready.v1": OrderItemReadyV1,
    "bill.created.v1": BillCreatedV1,
    "bill.settled.v1": BillSettledV1,
    "payment.initiated.v1": PaymentInitiatedV1,
    "payment.succeeded.v1": PaymentSucceededV1,
    "payment.failed.v1": PaymentFailedV1,
    "payment.refunded.v1": PaymentRefundedV1,
    "task.created.v1": TaskCreatedV1,
    "task.completed.v1": TaskCompletedV1,
    "task.cancelled.v1": TaskCancelledV1,
    "kitchen.ticket_updated.v1": KitchenTicketUpdatedV1,
}

# Producer ownership. Only the owning module may emit an event type.
EVENT_PRODUCERS: dict[str, str] = {
    **{k: "tables" for k in EVENT_SCHEMAS if k.startswith("table.")},
    **{k: "ordering" for k in EVENT_SCHEMAS if k.startswith("order.")},
    "order.item_preparation_started.v1": "kitchen",
    "order.item_ready.v1": "kitchen",
    "kitchen.ticket_updated.v1": "kitchen",
    "bill.created.v1": "billing",
    "bill.settled.v1": "billing",
    **{k: "payments" for k in EVENT_SCHEMAS if k.startswith("payment.")},
    **{k: "tasks" for k in EVENT_SCHEMAS if k.startswith("task.")},
}


def validate_payload(event_type: str, payload: dict[str, object]) -> BaseModel:
    """Contract check used by producers' tests and consumers."""
    schema = EVENT_SCHEMAS.get(event_type)
    if schema is None:
        raise KeyError(f"unknown event type {event_type}")
    return schema.model_validate(payload)
