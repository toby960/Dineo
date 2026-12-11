"""Tables application services: table records, QR tokens, sessions and lifecycle.

Every lifecycle change goes through `transition()`, which validates against the state
machine, locks are taken by the caller (`lock_table`), writes a history row and emits
`table.status_changed.v1` (+ `table.vacated.v1` / `table.available.v1`) in the same
transaction (transactional outbox). Nothing here commits.
"""

from __future__ import annotations

import hashlib
import re
import uuid
from dataclasses import dataclass

from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from contracts.events import (
    TableAssistanceClearedV1,
    TableAssistanceRequestedV1,
    TableAvailableV1,
    TableSessionClosedV1,
    TableSessionOpenedV1,
    TableStatusChangedV1,
    TableVacatedV1,
)
from modules.identity.public import get_location_info
from modules.restaurants.public import get_location_settings
from modules.tables.application.session_tokens import TableClaims
from modules.tables.domain.lifecycle import (
    JOINABLE,
    OCCUPIED,
    TABLE_LIFECYCLE,
    SessionStatus,
    TableStatus,
    is_self_transition,
)
from modules.tables.infrastructure.models import (
    SessionDeviceModel,
    StatusHistoryModel,
    TableModel,
    TableSessionModel,
)
from shared_kernel.audit import record_audit
from shared_kernel.clock import utcnow
from shared_kernel.errors import Conflict, NotFound
from shared_kernel.events import Actor, emit
from shared_kernel.ids import new_opaque_token

QR_TOKEN_BYTES = 32  # 256 bits of entropy
DEVICE_ID_BYTES = 12
# Random per-browser key (base64url). 43 chars = 32 random bytes; accept 22..128.
_DEVICE_KEY_RE = re.compile(r"[A-Za-z0-9_-]{22,128}")


def device_key_hash(device_key: str | None) -> str | None:
    """Hash of a well-formed device key, or None (ignored) for a missing or malformed one."""
    if not device_key or not _DEVICE_KEY_RE.fullmatch(device_key):
        return None
    return hashlib.sha256(device_key.encode("ascii")).hexdigest()


def _actor_ref(actor: Actor) -> str:
    return f"{actor.type}:{actor.id}"


# ---------------------------------------------------------------- lookups
def get_table(
    session: Session, tenant_id: uuid.UUID, location_id: uuid.UUID, table_id: uuid.UUID
) -> TableModel:
    row = session.get(TableModel, table_id)
    if row is None or row.tenant_id != tenant_id or row.location_id != location_id:
        raise NotFound("Table not found")
    return row


def lock_table(
    session: Session, tenant_id: uuid.UUID, table_id: uuid.UUID, location_id: uuid.UUID | None = None
) -> TableModel | None:
    q = select(TableModel).where(TableModel.id == table_id, TableModel.tenant_id == tenant_id)
    if location_id is not None:
        q = q.where(TableModel.location_id == location_id)
    return session.execute(q.with_for_update().execution_options(populate_existing=True)).scalar_one_or_none()


def lock_table_or_404(
    session: Session, tenant_id: uuid.UUID, location_id: uuid.UUID, table_id: uuid.UUID
) -> TableModel:
    row = lock_table(session, tenant_id, table_id, location_id)
    if row is None:
        raise NotFound("Table not found")
    return row


def list_tables(session: Session, tenant_id: uuid.UUID, location_id: uuid.UUID) -> list[TableModel]:
    return list(
        session.execute(
            select(TableModel)
            .where(TableModel.tenant_id == tenant_id, TableModel.location_id == location_id)
            .order_by(TableModel.label)
        ).scalars()
    )


def sessions_by_id(session: Session, ids: list[uuid.UUID]) -> dict[uuid.UUID, TableSessionModel]:
    if not ids:
        return {}
    rows = session.execute(select(TableSessionModel).where(TableSessionModel.id.in_(ids))).scalars()
    return {r.id: r for r in rows}


def device_counts(session: Session, session_ids: list[uuid.UUID]) -> dict[uuid.UUID, int]:
    if not session_ids:
        return {}
    rows = session.execute(
        select(SessionDeviceModel.session_id, func.count())
        .where(SessionDeviceModel.session_id.in_(session_ids))
        .group_by(SessionDeviceModel.session_id)
    ).all()
    return {r[0]: int(r[1]) for r in rows}


def open_session_of(session: Session, table: TableModel) -> TableSessionModel | None:
    if table.current_session_id is None:
        return None
    s = session.get(TableSessionModel, table.current_session_id)
    if s is None or s.status != SessionStatus.OPEN:
        return None
    return s


def status_history(
    session: Session, tenant_id: uuid.UUID, location_id: uuid.UUID, table_id: uuid.UUID, limit: int = 100
) -> list[StatusHistoryModel]:
    get_table(session, tenant_id, location_id, table_id)
    return list(
        session.execute(
            select(StatusHistoryModel)
            .where(StatusHistoryModel.tenant_id == tenant_id, StatusHistoryModel.table_id == table_id)
            .order_by(StatusHistoryModel.occurred_at.desc(), StatusHistoryModel.id)
            .limit(limit)
        ).scalars()
    )


# ---------------------------------------------------------------- lifecycle core
def transition(
    session: Session, table: TableModel, target: TableStatus, actor: Actor, reason: str | None = None
) -> bool:
    """Apply a lifecycle transition to a LOCKED table. Returns False for allowed self-loops."""
    current = TableStatus(table.status)
    if is_self_transition(current, target):
        return False
    TABLE_LIFECYCLE.check(current, target)
    session_id = table.current_session_id
    now = utcnow()
    session.add(
        StatusHistoryModel(
            tenant_id=table.tenant_id,
            table_id=table.id,
            session_id=session_id,
            from_status=current.value,
            to_status=target.value,
            actor_type=actor.type,
            actor_id=actor.id,
            reason=reason,
            occurred_at=now,
        )
    )
    table.status = target.value
    table.status_changed_at = now
    table.version += 1

    def _emit(event_type: str, payload: BaseModel) -> None:
        emit(
            session,
            event_type,
            tenant_id=table.tenant_id,
            location_id=table.location_id,
            aggregate_id=table.id,
            payload=payload,
            actor=actor,
            aggregate_version=table.version,
        )

    _emit(
        "table.status_changed.v1",
        TableStatusChangedV1(
            table_id=table.id,
            table_label=table.label,
            table_session_id=session_id,
            from_status=current.value,
            status=target.value,
        ),
    )
    if target is TableStatus.VACATED:
        _emit(
            "table.vacated.v1",
            TableVacatedV1(table_id=table.id, table_session_id=session_id, table_label=table.label),
        )
    if target in (TableStatus.AVAILABLE, TableStatus.OUT_OF_SERVICE):
        table.current_session_id = None
        table.assistance_requested_at = None
        table.assistance_reason = None
    if target is TableStatus.AVAILABLE:
        table.out_of_service_reason = None
        _emit("table.available.v1", TableAvailableV1(table_id=table.id, table_label=table.label))
    session.flush()
    return True


def _clear_assistance_flag(session: Session, table: TableModel, actor: Actor) -> None:
    """Staff-side clear. Emits table.assistance_cleared.v1 only if a request was pending."""
    if table.assistance_requested_at is None:
        return
    table.assistance_requested_at = None
    table.assistance_reason = None
    emit(
        session,
        "table.assistance_cleared.v1",
        tenant_id=table.tenant_id,
        location_id=table.location_id,
        aggregate_id=table.id,
        payload=TableAssistanceClearedV1(
            table_id=table.id, table_session_id=table.current_session_id, cleared_by=_actor_ref(actor)
        ),
        actor=actor,
        aggregate_version=table.version,
    )


def _close_session(
    session: Session, table: TableModel, sess: TableSessionModel, reason: str, actor: Actor
) -> None:
    sess.status = SessionStatus.CLOSED.value
    sess.closed_at = utcnow()
    sess.close_reason = reason
    sess.closed_by = _actor_ref(actor)
    _clear_assistance_flag(session, table, actor)
    emit(
        session,
        "table.session_closed.v1",
        tenant_id=table.tenant_id,
        location_id=table.location_id,
        aggregate_id=table.id,
        payload=TableSessionClosedV1(table_id=table.id, table_session_id=sess.id, reason=reason),
        actor=actor,
        aggregate_version=table.version,
    )
    session.flush()


# ---------------------------------------------------------------- table management
def create_table(
    session: Session, tenant_id: uuid.UUID, location_id: uuid.UUID, *, label: str, capacity: int, actor: Actor
) -> TableModel:
    row = TableModel(
        tenant_id=tenant_id,
        location_id=location_id,
        label=label,
        capacity=capacity,
        status=TableStatus.AVAILABLE.value,
        status_changed_at=utcnow(),
        version=1,
        qr_token=new_opaque_token(QR_TOKEN_BYTES),
    )
    try:
        with session.begin_nested():
            session.add(row)
            session.flush()
    except IntegrityError as exc:
        raise Conflict(f"A table labelled {label!r} already exists", code="TABLE_LABEL_TAKEN") from exc
    record_audit(
        session,
        tenant_id=tenant_id,
        location_id=location_id,
        actor=actor,
        action="table.created",
        resource_type="table",
        resource_id=row.id,
        details={"label": label},
    )
    return row


def update_table(
    session: Session,
    tenant_id: uuid.UUID,
    location_id: uuid.UUID,
    table_id: uuid.UUID,
    *,
    label: str | None,
    capacity: int | None,
) -> TableModel:
    row = lock_table_or_404(session, tenant_id, location_id, table_id)
    if capacity is not None:
        row.capacity = capacity
    if label is not None and label != row.label:
        row.label = label
        try:
            with session.begin_nested():
                session.flush()
        except IntegrityError as exc:
            raise Conflict(f"A table labelled {label!r} already exists", code="TABLE_LABEL_TAKEN") from exc
    session.flush()
    return row


def rotate_qr(
    session: Session, tenant_id: uuid.UUID, location_id: uuid.UUID, table_id: uuid.UUID, actor: Actor
) -> TableModel:
    """Old token stops resolving immediately. An open session (signed token) is unaffected."""
    row = lock_table_or_404(session, tenant_id, location_id, table_id)
    row.qr_token = new_opaque_token(QR_TOKEN_BYTES)
    row.qr_rotated_at = utcnow()
    record_audit(
        session,
        tenant_id=tenant_id,
        location_id=location_id,
        actor=actor,
        action="table.qr_rotated",
        resource_type="table",
        resource_id=row.id,
    )
    session.flush()
    return row


# ---------------------------------------------------------------- staff operations
def vacate(
    session: Session,
    tenant_id: uuid.UUID,
    location_id: uuid.UUID,
    table_id: uuid.UUID,
    actor: Actor,
    reason: str,
) -> TableModel:
    """Guests left. Closes the open session (if any) and moves the table to VACATED.

    Allowed from any occupied state; vacating an unpaid table is audited.
    """
    table = lock_table_or_404(session, tenant_id, location_id, table_id)
    status = TableStatus(table.status)
    if status not in OCCUPIED:
        raise Conflict(f"Table is {status.value}; nothing to vacate", code="TABLE_NOT_OCCUPIED")
    sess = open_session_of(session, table)
    if sess is not None:
        _close_session(session, table, sess, reason, actor)
    transition(session, table, TableStatus.VACATED, actor, reason)
    record_audit(
        session,
        tenant_id=tenant_id,
        location_id=location_id,
        actor=actor,
        action="table.vacated",
        resource_type="table",
        resource_id=table.id,
        details={
            "from_status": status.value,
            "reason": reason,
            "paid": status is TableStatus.PAID_AWAITING_CLEARANCE,
        },
    )
    return table


def start_cleaning(
    session: Session, tenant_id: uuid.UUID, location_id: uuid.UUID, table_id: uuid.UUID, actor: Actor
) -> TableModel:
    table = lock_table_or_404(session, tenant_id, location_id, table_id)
    transition(session, table, TableStatus.CLEANING, actor)
    return table


def complete_cleaning(
    session: Session, tenant_id: uuid.UUID, location_id: uuid.UUID, table_id: uuid.UUID, actor: Actor
) -> TableModel:
    table = lock_table_or_404(session, tenant_id, location_id, table_id)
    if TableStatus(table.status) not in (TableStatus.VACATED, TableStatus.CLEANING):
        raise Conflict("Table is not awaiting cleaning", code="INVALID_STATE_TRANSITION")
    transition(session, table, TableStatus.AVAILABLE, actor, "cleaning_completed")
    return table


def set_out_of_service(
    session: Session,
    tenant_id: uuid.UUID,
    location_id: uuid.UUID,
    table_id: uuid.UUID,
    actor: Actor,
    reason: str | None,
) -> TableModel:
    table = lock_table_or_404(session, tenant_id, location_id, table_id)
    if open_session_of(session, table) is not None:
        raise Conflict("Close or vacate the open session first", code="TABLE_HAS_OPEN_SESSION")
    transition(session, table, TableStatus.OUT_OF_SERVICE, actor, reason)
    table.out_of_service_reason = reason
    record_audit(
        session,
        tenant_id=tenant_id,
        location_id=location_id,
        actor=actor,
        action="table.out_of_service",
        resource_type="table",
        resource_id=table.id,
        details={"reason": reason},
    )
    return table


def return_to_service(
    session: Session, tenant_id: uuid.UUID, location_id: uuid.UUID, table_id: uuid.UUID, actor: Actor
) -> TableModel:
    table = lock_table_or_404(session, tenant_id, location_id, table_id)
    if TableStatus(table.status) is not TableStatus.OUT_OF_SERVICE:
        raise Conflict("Table is not out of service", code="INVALID_STATE_TRANSITION")
    transition(session, table, TableStatus.AVAILABLE, actor, "returned_to_service")
    return table


def clear_assistance(
    session: Session, tenant_id: uuid.UUID, location_id: uuid.UUID, table_id: uuid.UUID, actor: Actor
) -> TableModel:
    table = lock_table_or_404(session, tenant_id, location_id, table_id)
    _clear_assistance_flag(session, table, actor)
    session.flush()
    return table


def staff_close_session(
    session: Session,
    tenant_id: uuid.UUID,
    location_id: uuid.UUID,
    table_id: uuid.UUID,
    actor: Actor,
    reason: str,
) -> TableModel:
    """Force-close the open session (e.g. abandoned or suspicious). Revokes every customer
    token for that session and vacates the table so the clearance/cleaning flow follows."""
    table = lock_table_or_404(session, tenant_id, location_id, table_id)
    if open_session_of(session, table) is None:
        raise Conflict("Table has no open session", code="NO_OPEN_SESSION")
    return vacate(session, tenant_id, location_id, table_id, actor, reason)


# ---------------------------------------------------------------- customer operations
@dataclass(frozen=True)
class SessionAccess:
    table: TableModel
    session: TableSessionModel
    device_id: str
    location_name: str
    joined: bool  # False => this request opened the session


def open_or_join(
    session: Session, qr_token: str, existing: TableClaims | None, device_key: str | None = None
) -> SessionAccess:
    """Open a session on an AVAILABLE table or join the open one.

    The same browser is recognised either by its existing table token or by its device key,
    so a re-scan, or two concurrent scans from one browser (serialised by the table row
    lock below), never count as a second device and never hit TABLE_OCCUPIED."""
    key_hash = device_key_hash(device_key)
    table = session.execute(
        select(TableModel).where(TableModel.qr_token == qr_token).with_for_update()
    ).scalar_one_or_none()
    if table is None:
        raise NotFound("Not found")
    location = get_location_info(session, table.tenant_id, table.location_id)
    if location.status != "active":
        raise Conflict("This table is not available right now", code="TABLE_NOT_AVAILABLE")
    status = TableStatus(table.status)

    if status is TableStatus.AVAILABLE:
        sess = TableSessionModel(
            tenant_id=table.tenant_id,
            location_id=table.location_id,
            table_id=table.id,
            status=SessionStatus.OPEN.value,
            opened_at=utcnow(),
        )
        session.add(sess)
        session.flush()
        table.current_session_id = sess.id
        device_id = new_opaque_token(DEVICE_ID_BYTES)
        actor = Actor(type="customer", id=f"table_session:{sess.id}:{device_id}")
        transition(session, table, TableStatus.SESSION_OPEN, actor)
        emit(
            session,
            "table.session_opened.v1",
            tenant_id=table.tenant_id,
            location_id=table.location_id,
            aggregate_id=table.id,
            payload=TableSessionOpenedV1(
                table_id=table.id, table_session_id=sess.id, table_label=table.label
            ),
            actor=actor,
            aggregate_version=table.version,
        )
        session.add(
            SessionDeviceModel(
                tenant_id=table.tenant_id, session_id=sess.id, device_id=device_id, device_key_hash=key_hash
            )
        )
        session.flush()
        return SessionAccess(table, sess, device_id, location.name, joined=False)

    open_sess = open_session_of(session, table) if status in JOINABLE else None
    if open_sess is None:
        raise Conflict("This table is not available right now; please ask staff", code="TABLE_NOT_AVAILABLE")
    if existing is not None and existing.table_session_id == open_sess.id and existing.table_id == table.id:
        # the same device re-scanning: re-issue its token, never "occupied"
        return SessionAccess(table, open_sess, existing.device_id, location.name, joined=True)
    if key_hash is not None:
        known = (
            session.execute(
                select(SessionDeviceModel.device_id).where(
                    SessionDeviceModel.session_id == open_sess.id,
                    SessionDeviceModel.device_key_hash == key_hash,
                )
            )
            .scalars()
            .first()
        )
        if known is not None:  # same browser scanning again (or a concurrent duplicate request)
            return SessionAccess(table, open_sess, known, location.name, joined=True)
    settings = get_location_settings(session, table.tenant_id, table.location_id).data
    if not settings.shared_table_sessions:
        raise Conflict("This table already has an active session; please ask staff", code="TABLE_OCCUPIED")
    device_id = new_opaque_token(DEVICE_ID_BYTES)
    session.add(
        SessionDeviceModel(
            tenant_id=table.tenant_id, session_id=open_sess.id, device_id=device_id, device_key_hash=key_hash
        )
    )
    session.flush()
    return SessionAccess(table, open_sess, device_id, location.name, joined=True)


def request_assistance(
    session: Session,
    tenant_id: uuid.UUID,
    table_id: uuid.UUID,
    table_session_id: uuid.UUID,
    reason: str,
    actor: Actor,
) -> tuple[TableModel, bool]:
    """Flag the table. Emits table.assistance_requested only when not already pending."""
    table = lock_table(session, tenant_id, table_id)
    if table is None or table.current_session_id != table_session_id:
        raise NotFound("Table session not found")
    if table.assistance_requested_at is not None:
        return table, False
    table.assistance_requested_at = utcnow()
    table.assistance_reason = reason
    emit(
        session,
        "table.assistance_requested.v1",
        tenant_id=table.tenant_id,
        location_id=table.location_id,
        aggregate_id=table.id,
        payload=TableAssistanceRequestedV1(
            table_id=table.id, table_session_id=table_session_id, table_label=table.label, reason=reason
        ),
        actor=actor,
        aggregate_version=table.version,
    )
    session.flush()
    return table, True
