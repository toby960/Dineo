"""Event consumers that drive the table lifecycle.

Rules (EVENT_CATALOG.md): parse with the contract model, scope by event.tenant_id, check
current state (events can be late, duplicated or out of order), ignore events whose
session is no longer the table's current session, never raise for permanently invalid
input. Payment success never makes a table AVAILABLE.
"""

from __future__ import annotations

import uuid

from sqlalchemy.orm import Session

from contracts.events import (
    BillCreatedV1,
    BillSettledV1,
    OrderServedV1,
    OrderSubmittedV1,
    TablePaymentCompletedV1,
    TaskCompletedV1,
)
from modules.restaurants.public import get_location_settings
from modules.tables.application.services import lock_table, open_session_of, transition
from modules.tables.domain.lifecycle import ORDERABLE, TableStatus
from modules.tables.infrastructure.models import TableModel
from shared_kernel.events import Actor, EventEnvelope, emit
from shared_kernel.logging import get_logger
from shared_kernel.registry import ModuleRegistry

log = get_logger("smartserve.tables.consumers")
S = TableStatus


def _actor(event: EventEnvelope) -> Actor:
    return Actor.system(f"event:{event.event_type}")


def _table_for_open_session(
    session: Session, event: EventEnvelope, table_id: uuid.UUID | None, table_session_id: uuid.UUID | None
) -> TableModel | None:
    """Locked table whose OPEN session is `table_session_id`, else None (ignore event)."""
    if table_id is None or table_session_id is None:
        return None
    table = lock_table(session, event.tenant_id, table_id)
    if table is None or table.current_session_id != table_session_id:
        log.info("ignoring %s for stale/unknown table session", event.event_type)
        return None
    if open_session_of(session, table) is None:
        return None
    return table


def on_order_submitted(session: Session, event: EventEnvelope) -> None:
    p = OrderSubmittedV1.model_validate(event.payload)
    table = _table_for_open_session(session, event, p.table_id, p.table_session_id)
    if table is not None and S(table.status) in (S.SESSION_OPEN, S.ORDERING):
        transition(session, table, S.ORDERING, _actor(event), f"order:{p.order_id}")


def on_order_served(session: Session, event: EventEnvelope) -> None:
    p = OrderServedV1.model_validate(event.payload)
    table = _table_for_open_session(session, event, p.table_id, p.table_session_id)
    if table is None:
        return
    status = S(table.status)
    actor = _actor(event)
    if status is S.SESSION_OPEN:  # order.submitted not yet applied (out of order)
        transition(session, table, S.ORDERING, actor, f"order:{p.order_id}")
        status = S.ORDERING
    if status in (S.ORDERING, S.ACTIVE_DINING):
        transition(session, table, S.ACTIVE_DINING, actor, f"order:{p.order_id}")


def on_bill_created(session: Session, event: EventEnvelope) -> None:
    p = BillCreatedV1.model_validate(event.payload)
    table = _table_for_open_session(session, event, p.table_id, p.table_session_id)
    if table is not None and S(table.status) in ORDERABLE:
        transition(session, table, S.PAYMENT_PENDING, _actor(event), f"bill:{p.bill_id}")


def on_bill_settled(session: Session, event: EventEnvelope) -> None:
    p = BillSettledV1.model_validate(event.payload)
    table = _table_for_open_session(session, event, p.table_id, p.table_session_id)
    if table is None:
        return
    status = S(table.status)
    actor = _actor(event)
    if status in ORDERABLE:  # bill.created not yet applied (out of order): step through
        transition(session, table, S.PAYMENT_PENDING, actor, f"bill:{p.bill_id}")
        status = S.PAYMENT_PENDING
    if status not in (S.PAYMENT_PENDING, S.PAYMENT_EXCEPTION):
        return  # already paid / vacated: duplicate or late event
    transition(session, table, S.PAID_AWAITING_CLEARANCE, actor, f"bill:{p.bill_id}")
    emit(
        session,
        "table.payment_completed.v1",
        tenant_id=table.tenant_id,
        location_id=table.location_id,
        aggregate_id=table.id,
        payload=TablePaymentCompletedV1(
            table_id=table.id, table_session_id=p.table_session_id, bill_id=p.bill_id, table_label=table.label
        ),
        actor=actor,
        aggregate_version=table.version,
    )


def on_task_completed(session: Session, event: EventEnvelope) -> None:
    p = TaskCompletedV1.model_validate(event.payload)
    if p.table_id is None or p.kind not in ("CLEAN_TABLE", "ASSIST_TABLE"):
        return
    table = lock_table(session, event.tenant_id, p.table_id)
    if table is None:
        return
    if p.table_session_id is not None and table.current_session_id != p.table_session_id:
        log.info("ignoring %s task for a previous session", p.kind)
        return
    if p.kind == "ASSIST_TABLE":
        table.assistance_requested_at = None
        table.assistance_reason = None
        session.flush()
        return
    if S(table.status) not in (S.VACATED, S.CLEANING):
        return
    settings = get_location_settings(session, table.tenant_id, table.location_id).data
    if settings.auto_available_after_cleaning:
        transition(session, table, S.AVAILABLE, _actor(event), f"task:{p.task_id}")


def subscribe(registry: ModuleRegistry) -> None:
    registry.subscribe("order.submitted.v1", "tables.order_submitted", on_order_submitted)
    registry.subscribe("order.served.v1", "tables.order_served", on_order_served)
    registry.subscribe("bill.created.v1", "tables.bill_created", on_bill_created)
    registry.subscribe("bill.settled.v1", "tables.bill_settled", on_bill_settled)
    registry.subscribe("task.completed.v1", "tables.task_completed", on_task_completed)
