"""Billing event consumers (idempotent, out-of-order safe, tenant-scoped).

- payment.succeeded.v1: apply once per payment_id; paid ≥ total ⇒ SETTLED + bill.settled.v1 (once).
  Overpayment / currency mismatch / void bill: recorded + audited, never raises.
- payment.refunded.v1: record once per refund_id (refunded_minor); never reopens the bill.
- order.submitted / order.cancelled / order.rejected: recalculate the session's ACTIVE bill
  (covers an order that slipped in before tables applied bill.created, and item cancellations).
"""

from __future__ import annotations

import uuid

from pydantic import BaseModel, ValidationError
from sqlalchemy.orm import Session

from contracts.events import (
    OrderCancelledV1,
    OrderRejectedV1,
    OrderSubmittedV1,
    PaymentRefundedV1,
    PaymentSucceededV1,
)
from modules.billing.application import services as svc
from shared_kernel.events import Actor, EventEnvelope
from shared_kernel.logging import get_logger
from shared_kernel.registry import ModuleRegistry

log = get_logger("smartserve.billing.consumers")


def _parse[P: BaseModel](model: type[P], event: EventEnvelope) -> P | None:
    try:
        return model.model_validate(event.payload)
    except ValidationError:
        log.exception(
            "billing: invalid event payload; ignored",
            extra={"ctx": {"event_id": str(event.event_id), "event_type": event.event_type}},
        )
        return None


def _actor(event: EventEnvelope) -> Actor:
    return Actor.system(f"event:{event.event_type}")


def on_payment_succeeded(session: Session, event: EventEnvelope) -> None:
    p = _parse(PaymentSucceededV1, event)
    if p is not None:
        svc.apply_payment(session, event.tenant_id, p, _actor(event))


def on_payment_refunded(session: Session, event: EventEnvelope) -> None:
    p = _parse(PaymentRefundedV1, event)
    if p is not None:
        svc.record_refund(session, event.tenant_id, p, _actor(event))


def _orders_changed(
    session: Session, event: EventEnvelope, table_session_id: uuid.UUID | None, order_id: uuid.UUID
) -> None:
    if table_session_id is not None:
        svc.on_orders_changed(
            session,
            event.tenant_id,
            table_session_id,
            _actor(event),
            event.event_type.removesuffix(".v1"),
            order_id,
        )


def on_order_submitted(session: Session, event: EventEnvelope) -> None:
    p = _parse(OrderSubmittedV1, event)
    if p is not None:
        _orders_changed(session, event, p.table_session_id, p.order_id)


def on_order_cancelled(session: Session, event: EventEnvelope) -> None:
    p = _parse(OrderCancelledV1, event)
    if p is not None:
        _orders_changed(session, event, p.table_session_id, p.order_id)


def on_order_rejected(session: Session, event: EventEnvelope) -> None:
    p = _parse(OrderRejectedV1, event)
    if p is not None:
        _orders_changed(session, event, p.table_session_id, p.order_id)


def subscribe(registry: ModuleRegistry) -> None:
    registry.subscribe("payment.succeeded.v1", "billing.apply_payment", on_payment_succeeded)
    registry.subscribe("payment.refunded.v1", "billing.record_refund", on_payment_refunded)
    registry.subscribe("order.submitted.v1", "billing.order_submitted", on_order_submitted)
    registry.subscribe("order.cancelled.v1", "billing.order_cancelled", on_order_cancelled)
    registry.subscribe("order.rejected.v1", "billing.order_rejected", on_order_rejected)
