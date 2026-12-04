"""Event consumers that create and auto-complete staff tasks.

Idempotent (dedup_key unique per tenant + markers) and tolerant of late/out-of-order events.
Handlers never commit.
"""

from __future__ import annotations

from pydantic import BaseModel, ValidationError
from sqlalchemy.orm import Session

from contracts.events import (
    OrderReadyV1,
    OrderServedV1,
    TableAssistanceClearedV1,
    TableAssistanceRequestedV1,
    TableAvailableV1,
    TablePaymentCompletedV1,
    TableVacatedV1,
)
from modules.tasks.application import services as svc
from modules.tasks.domain.model import (
    OPEN_STATUSES,
    TaskKind,
    assist_key,
    clean_key,
    clear_key,
    serve_key,
    table_available_marker,
)
from modules.tasks.infrastructure.models import TaskModel
from shared_kernel.events import Actor, EventEnvelope
from shared_kernel.logging import get_logger
from shared_kernel.registry import ModuleRegistry

log = get_logger("smartserve.tasks.consumers")
SYSTEM = Actor.system("tasks")


def _parse[P: BaseModel](model: type[P], event: EventEnvelope) -> P | None:
    if event.location_id is None:
        log.error(
            "tasks: event without location_id; ignored",
            extra={"ctx": {"event_id": str(event.event_id), "event_type": event.event_type}},
        )
        return None
    try:
        return model.model_validate(event.payload)
    except ValidationError:
        log.exception(
            "tasks: invalid event payload; ignored",
            extra={"ctx": {"event_id": str(event.event_id), "event_type": event.event_type}},
        )
        return None


def _open() -> list[str]:
    return [str(s) for s in OPEN_STATUSES]


def _table_title(prefix: str, label: str | None) -> str:
    return f"{prefix} {label}" if label else prefix


def on_order_ready(session: Session, event: EventEnvelope) -> None:
    p = _parse(OrderReadyV1, event)
    if p is None or event.location_id is None:
        return
    where = f" for table {p.table_label}" if p.table_label else ""
    svc.create_task(
        session,
        tenant_id=event.tenant_id,
        location_id=event.location_id,
        kind=TaskKind.SERVE_ORDER,
        title=f"Serve order {p.order_number}{where}",
        dedup_key=serve_key(p.order_id),
        actor=SYSTEM,
        table_id=p.table_id,
        table_label=p.table_label,
        table_session_id=p.table_session_id,
        order_id=p.order_id,
    )


def on_order_served(session: Session, event: EventEnvelope) -> None:
    p = _parse(OrderServedV1, event)
    if p is None:
        return
    key = serve_key(p.order_id)
    svc.complete_open_tasks(
        session,
        event.tenant_id,
        TaskModel.dedup_key == key,
        completed_by="system:order.served",
        actor=SYSTEM,
    )
    # served before ready (or ready never came): never create a stale serve task later
    svc.put_marker(session, event.tenant_id, key, "order.served", event.occurred_at)


def on_assistance_requested(session: Session, event: EventEnvelope) -> None:
    p = _parse(TableAssistanceRequestedV1, event)
    if p is None or event.location_id is None:
        return
    existing = svc.find_tasks(
        session,
        event.tenant_id,
        TaskModel.kind == TaskKind.ASSIST_TABLE,
        TaskModel.table_session_id == p.table_session_id,
        TaskModel.status.in_(_open()),
    )
    reason = p.reason[:60]
    if existing:
        return  # one open assistance task per session; the repeat is already visible to staff
    svc.create_task(
        session,
        tenant_id=event.tenant_id,
        location_id=event.location_id,
        kind=TaskKind.ASSIST_TABLE,
        title=_table_title("Assist table", p.table_label) + f" ({reason})",
        notes=reason,
        dedup_key=assist_key(event.event_id),
        actor=SYSTEM,
        table_id=p.table_id,
        table_label=p.table_label,
        table_session_id=p.table_session_id,
    )


def on_payment_completed(session: Session, event: EventEnvelope) -> None:
    p = _parse(TablePaymentCompletedV1, event)
    if p is None or event.location_id is None:
        return
    label = p.table_label or svc.last_known_table_label(session, event.tenant_id, p.table_id)
    svc.create_task(
        session,
        tenant_id=event.tenant_id,
        location_id=event.location_id,
        kind=TaskKind.CLEAR_TABLE,
        title=_table_title("Clear table", label),
        dedup_key=clear_key(p.table_session_id),
        actor=SYSTEM,
        table_id=p.table_id,
        table_label=label,
        table_session_id=p.table_session_id,
    )


def on_table_vacated(session: Session, event: EventEnvelope) -> None:
    p = _parse(TableVacatedV1, event)
    if p is None or event.location_id is None:
        return
    if p.table_session_id is not None:
        clear_scope = TaskModel.table_session_id == p.table_session_id
        # vacated without (or before) payment_completed: a later clear task would be stale
        svc.put_marker(
            session, event.tenant_id, clear_key(p.table_session_id), "table.vacated", event.occurred_at
        )
    else:
        clear_scope = TaskModel.table_id == p.table_id
    svc.complete_open_tasks(
        session,
        event.tenant_id,
        TaskModel.kind == TaskKind.CLEAR_TABLE,
        clear_scope,
        completed_by="system:table.vacated",
        actor=SYSTEM,
    )
    available = svc.has_marker(session, event.tenant_id, table_available_marker(p.table_id))
    if available is not None and available.occurred_at > event.occurred_at:
        return  # table already became available after this vacate (late delivery)
    svc.create_task(
        session,
        tenant_id=event.tenant_id,
        location_id=event.location_id,
        kind=TaskKind.CLEAN_TABLE,
        title=_table_title("Clean table", p.table_label),
        dedup_key=clean_key(p.table_id, p.table_session_id, event.event_id),
        actor=SYSTEM,
        table_id=p.table_id,
        table_label=p.table_label,
        table_session_id=p.table_session_id,
    )


def on_table_available(session: Session, event: EventEnvelope) -> None:
    p = _parse(TableAvailableV1, event)
    if p is None:
        return
    svc.complete_open_tasks(
        session,
        event.tenant_id,
        TaskModel.kind.in_([TaskKind.CLEAN_TABLE, TaskKind.CLEAR_TABLE]),
        TaskModel.table_id == p.table_id,
        completed_by="system:table.available",
        actor=SYSTEM,
    )
    svc.put_marker(
        session, event.tenant_id, table_available_marker(p.table_id), "table.available", event.occurred_at
    )


def on_assistance_cleared(session: Session, event: EventEnvelope) -> None:
    p = _parse(TableAssistanceClearedV1, event)
    if p is None:
        return
    svc.complete_open_tasks(
        session,
        event.tenant_id,
        TaskModel.kind == TaskKind.ASSIST_TABLE,
        TaskModel.table_id == p.table_id,
        completed_by="system:table.assistance_cleared",
        actor=SYSTEM,
    )


def subscribe(registry: ModuleRegistry) -> None:
    registry.subscribe("table.assistance_cleared.v1", "tasks.complete_assist_table", on_assistance_cleared)
    registry.subscribe("order.ready.v1", "tasks.create_serve_order", on_order_ready)
    registry.subscribe("order.served.v1", "tasks.complete_serve_order", on_order_served)
    registry.subscribe("table.assistance_requested.v1", "tasks.create_assist_table", on_assistance_requested)
    registry.subscribe("table.payment_completed.v1", "tasks.create_clear_table", on_payment_completed)
    registry.subscribe("table.vacated.v1", "tasks.vacated", on_table_vacated)
    registry.subscribe("table.available.v1", "tasks.complete_clean_table", on_table_available)
