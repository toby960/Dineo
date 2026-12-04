"""Implementations behind modules.tables.public."""

from __future__ import annotations

import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from modules.tables.domain.lifecycle import ORDERABLE, SessionStatus, TableStatus
from modules.tables.infrastructure.models import TableModel, TableSessionModel
from modules.tables.public import TableSessionInfo
from shared_kernel.errors import Conflict, NotFound
from shared_kernel.events import Actor


def _info(sess: TableSessionModel, table: TableModel) -> TableSessionInfo:
    return TableSessionInfo(
        table_session_id=sess.id,
        tenant_id=sess.tenant_id,
        location_id=sess.location_id,
        table_id=table.id,
        table_label=table.label,
        status=sess.status,
        table_status=table.status,
        opened_at=sess.opened_at,
        closed_at=sess.closed_at,
    )


def _load(
    session: Session, tenant_id: uuid.UUID, table_session_id: uuid.UUID, *, lock: bool
) -> tuple[TableSessionModel, TableModel]:
    sess = session.get(TableSessionModel, table_session_id)
    if sess is None or sess.tenant_id != tenant_id:
        raise NotFound("Table session not found", code="TABLE_SESSION_NOT_FOUND")
    q = select(TableModel).where(TableModel.id == sess.table_id, TableModel.tenant_id == tenant_id)
    if lock:
        # FOR SHARE: serializes with lifecycle transitions (bill.created etc.) until the
        # caller's transaction ends, so an order can't slip in after the bill was opened.
        q = q.with_for_update(read=True).execution_options(populate_existing=True)
    table = session.execute(q).scalar_one_or_none()
    if table is None:
        raise NotFound("Table session not found", code="TABLE_SESSION_NOT_FOUND")
    if lock:
        session.refresh(sess)
    return sess, table


def get_table_session(
    session: Session, tenant_id: uuid.UUID, table_session_id: uuid.UUID
) -> TableSessionInfo:
    sess, table = _load(session, tenant_id, table_session_id, lock=False)
    return _info(sess, table)


def assert_session_accepts_orders(
    session: Session, tenant_id: uuid.UUID, table_session_id: uuid.UUID
) -> TableSessionInfo:
    sess, table = _load(session, tenant_id, table_session_id, lock=True)
    orderable = (
        sess.status == SessionStatus.OPEN
        and table.current_session_id == sess.id
        and TableStatus(table.status) in ORDERABLE
    )
    if not orderable:
        raise Conflict(
            "This table session is not accepting orders",
            code="TABLE_SESSION_NOT_ORDERABLE",
            details=[{"session_status": sess.status, "table_status": table.status}],
        )
    return _info(sess, table)


def stop_ordering_for_bill(
    session: Session,
    tenant_id: uuid.UUID,
    table_session_id: uuid.UUID,
    bill_id: uuid.UUID,
    actor: Actor,
) -> None:
    from modules.tables.application.services import lock_table, transition

    sess = session.get(TableSessionModel, table_session_id)
    if sess is None or sess.tenant_id != tenant_id or sess.status != SessionStatus.OPEN:
        return
    table = lock_table(session, tenant_id, sess.table_id)
    if table is None or table.current_session_id != table_session_id:
        return
    if TableStatus(table.status) in ORDERABLE:
        transition(session, table, TableStatus.PAYMENT_PENDING, actor, f"bill:{bill_id}")
