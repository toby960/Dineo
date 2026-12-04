"""Event consumers that maintain the analytics read models.

Every handler is an idempotent upsert keyed by (tenant_id, aggregate id):
- the row is created if missing (INSERT .. ON CONFLICT DO NOTHING) and then locked;
- "first fact wins" for timestamps/values, so duplicates (redelivery or a second event
  describing the same fact) never double count;
- columns are independent, so events may arrive in any order (e.g. served before submitted).
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from pydantic import BaseModel, ValidationError
from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from contracts.events import (
    BillSettledV1,
    OrderCancelledV1,
    OrderReadyV1,
    OrderRejectedV1,
    OrderServedV1,
    OrderSubmittedV1,
    PaymentFailedV1,
    PaymentInitiatedV1,
    PaymentRefundedV1,
    PaymentSucceededV1,
    TableSessionClosedV1,
    TableSessionOpenedV1,
)
from modules.analytics.domain.metrics import business_date
from modules.analytics.infrastructure.models import (
    BillFact,
    OrderFact,
    OrderItemFact,
    PaymentFact,
    RefundFact,
    TableSessionFact,
)
from modules.restaurants.public import get_location_settings
from shared_kernel.clock import utcnow
from shared_kernel.events import EventEnvelope
from shared_kernel.logging import get_logger
from shared_kernel.registry import ModuleRegistry

log = get_logger("smartserve.analytics")


def _lock[M: Any](session: Session, model: type[M], key: dict[str, Any], defaults: dict[str, Any]) -> M:
    session.execute(pg_insert(model).values(**key, **defaults).on_conflict_do_nothing())
    stmt = select(model).filter_by(**key).with_for_update().execution_options(populate_existing=True)
    return session.execute(stmt).scalar_one()


def _tz(session: Session, event: EventEnvelope) -> str:
    if event.location_id is None:
        raise ValueError(f"{event.event_type} {event.event_id} has no location_id")
    return get_location_settings(session, event.tenant_id, event.location_id).data.timezone


def _at(event: EventEnvelope) -> datetime:
    return event.occurred_at.astimezone(UTC)


def _order(session: Session, event: EventEnvelope, order_id: uuid.UUID) -> OrderFact:
    return _lock(
        session,
        OrderFact,
        {"tenant_id": event.tenant_id, "order_id": order_id},
        {"location_id": event.location_id, "whole_order_cancelled": False, "updated_at": utcnow()},
    )


def _item(session: Session, event: EventEnvelope, order_id: uuid.UUID, item_id: uuid.UUID) -> OrderItemFact:
    return _lock(
        session,
        OrderItemFact,
        {"tenant_id": event.tenant_id, "order_item_id": item_id},
        {
            "order_id": order_id,
            "location_id": event.location_id,
            "cancelled": False,
            "updated_at": utcnow(),
        },
    )


# ---------------------------------------------------------------- orders
def on_order_submitted(session: Session, event: EventEnvelope, p: OrderSubmittedV1) -> None:
    row = _order(session, event, p.order_id)
    if row.submitted_at is None:
        row.submitted_at = _at(event)
        row.business_date = business_date(row.submitted_at, _tz(session, event))
        row.order_number = p.order_number[:40]
        row.table_session_id = p.table_session_id
        row.source = p.source
        row.currency = p.currency
        row.subtotal_minor = p.subtotal_minor
        row.updated_at = utcnow()
    for it in p.items:
        item = _item(session, event, p.order_id, it.order_item_id)
        if item.name is None:
            item.menu_item_id = it.menu_item_id
            item.name = it.name[:200]
            item.quantity = it.quantity
            item.line_total_minor = it.line_total_minor
            item.updated_at = utcnow()


def on_order_rejected(session: Session, event: EventEnvelope, p: OrderRejectedV1) -> None:
    row = _order(session, event, p.order_id)
    if row.rejected_at is None:
        row.rejected_at = _at(event)
        row.updated_at = utcnow()


def on_order_ready(session: Session, event: EventEnvelope, p: OrderReadyV1) -> None:
    row = _order(session, event, p.order_id)
    if row.ready_at is None:  # first time ready (a later recall does not move it)
        row.ready_at = _at(event)
        row.updated_at = utcnow()


def on_order_served(session: Session, event: EventEnvelope, p: OrderServedV1) -> None:
    row = _order(session, event, p.order_id)
    if row.served_at is None:
        row.served_at = _at(event)
        row.updated_at = utcnow()


def on_order_cancelled(session: Session, event: EventEnvelope, p: OrderCancelledV1) -> None:
    row = _order(session, event, p.order_id)
    if p.whole_order:
        row.whole_order_cancelled = True
        if row.cancelled_at is None:
            row.cancelled_at = _at(event)
        session.execute(
            update(OrderItemFact)
            .where(OrderItemFact.tenant_id == event.tenant_id, OrderItemFact.order_id == p.order_id)
            .values(cancelled=True, updated_at=utcnow())
        )
    for item_id in p.order_item_ids:  # may arrive before order.submitted: placeholder rows
        item = _item(session, event, p.order_id, item_id)
        item.cancelled = True
        item.updated_at = utcnow()
    row.updated_at = utcnow()


# ---------------------------------------------------------------- bills & payments
def on_bill_settled(session: Session, event: EventEnvelope, p: BillSettledV1) -> None:
    at = _at(event)
    session.execute(
        pg_insert(BillFact)
        .values(
            tenant_id=event.tenant_id,
            bill_id=p.bill_id,
            location_id=event.location_id,
            table_session_id=p.table_session_id,
            currency=p.currency,
            total_minor=p.total_minor,
            paid_minor=p.paid_minor,
            tip_minor=p.tip_minor,
            settled_at=at,
            business_date=business_date(at, _tz(session, event)),
        )
        .on_conflict_do_nothing()  # a bill settles once: first fact wins
    )


def _payment(session: Session, event: EventEnvelope, payment_id: uuid.UUID) -> PaymentFact:
    return _lock(
        session,
        PaymentFact,
        {"tenant_id": event.tenant_id, "payment_id": payment_id},
        {"location_id": event.location_id, "status": "INITIATED", "updated_at": utcnow()},
    )


def on_payment_initiated(session: Session, event: EventEnvelope, p: PaymentInitiatedV1) -> None:
    row = _payment(session, event, p.payment_id)
    if row.initiated_at is None:
        row.initiated_at = _at(event)
    if row.succeeded_at is None:  # never overwrite the authoritative success values
        row.bill_id = p.bill_id
        row.table_session_id = p.table_session_id
        row.amount_minor = p.amount_minor
        row.tip_minor = p.tip_minor
        row.currency = p.currency
        row.provider = p.provider[:60]
    row.updated_at = utcnow()


def on_payment_succeeded(session: Session, event: EventEnvelope, p: PaymentSucceededV1) -> None:
    row = _payment(session, event, p.payment_id)
    if row.succeeded_at is not None:
        return  # duplicate success for the same payment_id: counted once
    row.status = "SUCCEEDED"
    row.succeeded_at = _at(event)
    row.business_date = business_date(row.succeeded_at, _tz(session, event))
    row.bill_id = p.bill_id
    row.table_session_id = p.table_session_id
    row.amount_minor = p.amount_minor
    row.tip_minor = p.tip_minor
    row.currency = p.currency
    row.method = p.method
    row.provider = p.provider[:60]
    row.updated_at = utcnow()


def on_payment_failed(session: Session, event: EventEnvelope, p: PaymentFailedV1) -> None:
    row = _payment(session, event, p.payment_id)
    if row.failed_at is None:
        row.failed_at = _at(event)
    row.bill_id = row.bill_id or p.bill_id
    row.table_session_id = row.table_session_id or p.table_session_id
    if row.status != "SUCCEEDED":  # success is final, even if a failure arrives late
        row.status = "FAILED"
        row.business_date = business_date(row.failed_at, _tz(session, event))
    row.updated_at = utcnow()


def on_payment_refunded(session: Session, event: EventEnvelope, p: PaymentRefundedV1) -> None:
    at = _at(event)
    session.execute(
        pg_insert(RefundFact)
        .values(
            tenant_id=event.tenant_id,
            refund_id=p.refund_id,
            location_id=event.location_id,
            payment_id=p.payment_id,
            bill_id=p.bill_id,
            amount_minor=p.amount_minor,
            currency=p.currency,
            refunded_at=at,
            business_date=business_date(at, _tz(session, event)),
        )
        .on_conflict_do_nothing()  # keyed by refund_id: duplicates counted once
    )


# ---------------------------------------------------------------- table sessions
def _session_fact(session: Session, event: EventEnvelope, sid: uuid.UUID) -> TableSessionFact:
    return _lock(
        session,
        TableSessionFact,
        {"tenant_id": event.tenant_id, "table_session_id": sid},
        {"location_id": event.location_id, "updated_at": utcnow()},
    )


def on_session_opened(session: Session, event: EventEnvelope, p: TableSessionOpenedV1) -> None:
    row = _session_fact(session, event, p.table_session_id)
    if row.opened_at is None:
        row.opened_at = _at(event)
        row.business_date = business_date(row.opened_at, _tz(session, event))
        row.table_id = p.table_id
        row.table_label = p.table_label[:60]
        row.updated_at = utcnow()


def on_session_closed(session: Session, event: EventEnvelope, p: TableSessionClosedV1) -> None:
    row = _session_fact(session, event, p.table_session_id)
    if row.closed_at is None:
        row.closed_at = _at(event)
        row.close_reason = p.reason[:60]
        row.table_id = row.table_id or p.table_id
        row.updated_at = utcnow()


# ---------------------------------------------------------------- wiring
def _wrap[P: BaseModel](
    schema: type[P], fn: Callable[[Session, EventEnvelope, P], None]
) -> Callable[[Session, EventEnvelope], None]:
    def handle(session: Session, event: EventEnvelope) -> None:
        if event.location_id is None:
            log.warning("event without location ignored", extra={"ctx": {"event_id": str(event.event_id)}})
            return
        try:
            payload = schema.model_validate(event.payload)
        except ValidationError:
            log.exception("invalid event payload ignored", extra={"ctx": {"event_id": str(event.event_id)}})
            return
        fn(session, event, payload)

    return handle


_HANDLERS: list[tuple[str, str, Callable[[Session, EventEnvelope], None]]] = [
    ("order.submitted.v1", "order_submitted", _wrap(OrderSubmittedV1, on_order_submitted)),
    ("order.rejected.v1", "order_rejected", _wrap(OrderRejectedV1, on_order_rejected)),
    ("order.ready.v1", "order_ready", _wrap(OrderReadyV1, on_order_ready)),
    ("order.served.v1", "order_served", _wrap(OrderServedV1, on_order_served)),
    ("order.cancelled.v1", "order_cancelled", _wrap(OrderCancelledV1, on_order_cancelled)),
    ("bill.settled.v1", "bill_settled", _wrap(BillSettledV1, on_bill_settled)),
    ("payment.initiated.v1", "payment_initiated", _wrap(PaymentInitiatedV1, on_payment_initiated)),
    ("payment.succeeded.v1", "payment_succeeded", _wrap(PaymentSucceededV1, on_payment_succeeded)),
    ("payment.failed.v1", "payment_failed", _wrap(PaymentFailedV1, on_payment_failed)),
    ("payment.refunded.v1", "payment_refunded", _wrap(PaymentRefundedV1, on_payment_refunded)),
    ("table.session_opened.v1", "session_opened", _wrap(TableSessionOpenedV1, on_session_opened)),
    ("table.session_closed.v1", "session_closed", _wrap(TableSessionClosedV1, on_session_closed)),
]


def subscribe(registry: ModuleRegistry) -> None:
    for event_type, purpose, handler in _HANDLERS:
        registry.subscribe(event_type, f"analytics.{purpose}", handler)
