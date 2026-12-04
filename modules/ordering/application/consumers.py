"""Ordering event consumers (EVENT_CATALOG.md rules: idempotent, out-of-order safe, tenant-scoped).

- order.item_preparation_started.v1 (kitchen): item PREPARING; ACCEPTED ⇒ IN_PREPARATION.
- order.item_ready.v1 (kitchen): item READY (even if preparation_started never arrived); when all
  non-cancelled items are READY ⇒ order READY + order.ready.v1 (once).
- bill.settled.v1 (billing): SERVED / PARTIALLY_FULFILLED orders of the session ⇒ COMPLETED.
"""

from __future__ import annotations

from pydantic import BaseModel, ValidationError
from sqlalchemy.orm import Session

from contracts.events import BillSettledV1, OrderItemPreparationStartedV1, OrderItemReadyV1
from modules.ordering.application import services as svc
from shared_kernel.events import Actor, EventEnvelope
from shared_kernel.logging import get_logger
from shared_kernel.registry import ModuleRegistry

log = get_logger("smartserve.ordering.consumers")


def _parse[P: BaseModel](model: type[P], event: EventEnvelope) -> P | None:
    try:
        return model.model_validate(event.payload)
    except ValidationError:
        log.exception(
            "ordering: invalid event payload; ignored",
            extra={"ctx": {"event_id": str(event.event_id), "event_type": event.event_type}},
        )
        return None


def _actor(event: EventEnvelope) -> Actor:
    return Actor.system(f"event:{event.event_type}")


def on_item_preparation_started(session: Session, event: EventEnvelope) -> None:
    p = _parse(OrderItemPreparationStartedV1, event)
    if p is not None:
        svc.apply_item_preparation_started(
            session, event.tenant_id, p.order_id, p.order_item_id, _actor(event)
        )


def on_item_ready(session: Session, event: EventEnvelope) -> None:
    p = _parse(OrderItemReadyV1, event)
    if p is not None:
        svc.apply_item_ready(session, event.tenant_id, p.order_id, p.order_item_id, _actor(event))


def on_bill_settled(session: Session, event: EventEnvelope) -> None:
    p = _parse(BillSettledV1, event)
    if p is not None:
        svc.complete_served_orders(session, event.tenant_id, p.table_session_id, _actor(event))


def subscribe(registry: ModuleRegistry) -> None:
    registry.subscribe(
        "order.item_preparation_started.v1", "ordering.item_preparation_started", on_item_preparation_started
    )
    registry.subscribe("order.item_ready.v1", "ordering.item_ready", on_item_ready)
    registry.subscribe("bill.settled.v1", "ordering.complete_on_bill_settled", on_bill_settled)
