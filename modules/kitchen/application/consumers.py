"""Event consumers: build and maintain KDS tickets from ordering events.

All handlers are idempotent and order-independent (see KitchenOrderModel). They never commit.
"""

from __future__ import annotations

from pydantic import BaseModel, ValidationError
from sqlalchemy.orm import Session

from contracts.events import (
    OrderAcceptedV1,
    OrderCancelledV1,
    OrderRejectedV1,
    OrderServedV1,
    OrderSubmittedV1,
)
from modules.kitchen.application import services as svc
from shared_kernel.events import EventEnvelope
from shared_kernel.logging import get_logger
from shared_kernel.registry import ModuleRegistry

log = get_logger("smartserve.kitchen.consumers")


def _parse[P: BaseModel](model: type[P], event: EventEnvelope) -> P | None:
    """Permanently invalid input is logged and dropped (retrying cannot fix it)."""
    if event.location_id is None:
        log.error(
            "kitchen: order event without location_id; ignored",
            extra={"ctx": {"event_id": str(event.event_id), "event_type": event.event_type}},
        )
        return None
    try:
        return model.model_validate(event.payload)
    except ValidationError:
        log.exception(
            "kitchen: invalid event payload; ignored",
            extra={"ctx": {"event_id": str(event.event_id), "event_type": event.event_type}},
        )
        return None


def on_order_submitted(session: Session, event: EventEnvelope) -> None:
    p = _parse(OrderSubmittedV1, event)
    if p is None or event.location_id is None:
        return
    svc.project_order_submitted(
        session,
        tenant_id=event.tenant_id,
        location_id=event.location_id,
        order_id=p.order_id,
        order_number=p.order_number,
        table_label=p.table_label,
        table_session_id=p.table_session_id,
        requires_acceptance=p.requires_acceptance,
        items=p.items,
    )


def on_order_accepted(session: Session, event: EventEnvelope) -> None:
    p = _parse(OrderAcceptedV1, event)
    if p is None or event.location_id is None:
        return
    svc.project_order_accepted(
        session, tenant_id=event.tenant_id, location_id=event.location_id, order_id=p.order_id
    )


def on_order_rejected(session: Session, event: EventEnvelope) -> None:
    p = _parse(OrderRejectedV1, event)
    if p is None or event.location_id is None:
        return
    svc.project_order_voided(
        session,
        tenant_id=event.tenant_id,
        location_id=event.location_id,
        order_id=p.order_id,
        rejected=True,
    )


def on_order_cancelled(session: Session, event: EventEnvelope) -> None:
    p = _parse(OrderCancelledV1, event)
    if p is None or event.location_id is None:
        return
    svc.project_order_voided(
        session,
        tenant_id=event.tenant_id,
        location_id=event.location_id,
        order_id=p.order_id,
        whole_order=p.whole_order,
        order_item_ids=p.order_item_ids,
    )


def on_order_served(session: Session, event: EventEnvelope) -> None:
    p = _parse(OrderServedV1, event)
    if p is None or event.location_id is None:
        return
    svc.project_order_served(
        session, tenant_id=event.tenant_id, location_id=event.location_id, order_id=p.order_id
    )


def subscribe(registry: ModuleRegistry) -> None:
    registry.subscribe("order.submitted.v1", "kitchen.create_tickets", on_order_submitted)
    registry.subscribe("order.accepted.v1", "kitchen.activate_tickets", on_order_accepted)
    registry.subscribe("order.rejected.v1", "kitchen.void_rejected", on_order_rejected)
    registry.subscribe("order.cancelled.v1", "kitchen.void_cancelled", on_order_cancelled)
    registry.subscribe("order.served.v1", "kitchen.mark_served", on_order_served)
