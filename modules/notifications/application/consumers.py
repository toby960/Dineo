"""Event consumers. Each turns one contract event into deduplicated notifications."""

from __future__ import annotations

from collections.abc import Callable

from pydantic import BaseModel, ValidationError
from sqlalchemy.orm import Session

from contracts.events import (
    OrderAcceptedV1,
    OrderCancelledV1,
    OrderReadyV1,
    OrderRejectedV1,
    OrderSubmittedV1,
    PaymentFailedV1,
    PaymentSucceededV1,
    TableAssistanceRequestedV1,
    TablePaymentCompletedV1,
    TaskCreatedV1,
)
from modules.notifications.application.services import deliver_due, record_notifications
from modules.notifications.domain import templates as t
from modules.notifications.domain.templates import NotificationDraft
from shared_kernel.events import EventEnvelope
from shared_kernel.logging import get_logger
from shared_kernel.registry import ModuleRegistry

log = get_logger("smartserve.notifications")

DELIVERY_JOB_INTERVAL_SECONDS = 2.0

Builder = Callable[[EventEnvelope], list[NotificationDraft]]


def _simple[P: BaseModel](schema: type[P], fn: Callable[[P], list[NotificationDraft]]) -> Builder:
    return lambda env: fn(schema.model_validate(env.payload))


_BUILDERS: dict[str, tuple[str, Builder]] = {
    "order.submitted.v1": ("order_submitted", _simple(OrderSubmittedV1, t.order_submitted)),
    "order.accepted.v1": ("order_accepted", _simple(OrderAcceptedV1, t.order_accepted)),
    "order.rejected.v1": ("order_rejected", _simple(OrderRejectedV1, t.order_rejected)),
    "order.ready.v1": ("order_ready", _simple(OrderReadyV1, t.order_ready)),
    "order.cancelled.v1": ("order_cancelled", _simple(OrderCancelledV1, t.order_cancelled)),
    "payment.succeeded.v1": ("payment_succeeded", _simple(PaymentSucceededV1, t.payment_succeeded)),
    "payment.failed.v1": ("payment_failed", _simple(PaymentFailedV1, t.payment_failed)),
    "table.assistance_requested.v1": (
        "assistance_requested",
        lambda env: t.assistance_requested(
            TableAssistanceRequestedV1.model_validate(env.payload), env.event_id
        ),
    ),
    "table.payment_completed.v1": (
        "table_payment_completed",
        _simple(TablePaymentCompletedV1, t.table_payment_completed),
    ),
    "task.created.v1": ("task_created", _simple(TaskCreatedV1, t.task_created)),
}


def _handler(builder: Builder) -> Callable[[Session, EventEnvelope], None]:
    def handle(session: Session, event: EventEnvelope) -> None:
        if event.location_id is None:
            log.warning("event without location ignored", extra={"ctx": {"event_id": str(event.event_id)}})
            return
        try:
            drafts = builder(event)
        except ValidationError:
            # permanently invalid input: do not retry forever
            log.exception("invalid event payload ignored", extra={"ctx": {"event_id": str(event.event_id)}})
            return
        record_notifications(
            session,
            tenant_id=event.tenant_id,
            location_id=event.location_id,
            drafts=drafts,
            source_event_id=event.event_id,
        )

    return handle


def subscribe(registry: ModuleRegistry) -> None:
    for event_type, (purpose, builder) in _BUILDERS.items():
        registry.subscribe(event_type, f"notifications.{purpose}", _handler(builder))
    registry.add_job("notifications.deliver_due", DELIVERY_JOB_INTERVAL_SECONDS, _delivery_job)


def _delivery_job(session: Session) -> None:
    deliver_due(session)
