"""Tables HTTP API.

Staff:    /api/v1/locations/{location_id}/tables/...   (TABLES_MANAGE / TABLES_OPERATE)
Customer: POST /api/v1/tables/qr/{qr_token}/sessions   (no auth; rate-limited)
          GET  /api/v1/customer/session, POST /api/v1/customer/assistance
"""

from __future__ import annotations

import io
import re
import uuid
from typing import Annotated

import segno
from fastapi import APIRouter, Depends, Request, Response
from sqlalchemy.orm import Session

from contracts.permissions import Permission
from modules.identity.public import StaffContext, get_location_info, require_location_staff
from modules.tables.api.dependencies import peek_claims, require_table_session, set_table_cookies
from modules.tables.api.schemas import (
    AssistanceIn,
    AssistanceOut,
    CustomerSessionOut,
    HistoryOut,
    QrOut,
    ReasonIn,
    RequiredReasonIn,
    SessionOpenedOut,
    SessionSummaryOut,
    TableIn,
    TableOut,
    TablePatch,
)
from modules.tables.application import services as svc
from modules.tables.application.session_tokens import TableClaims, issue_table_token
from modules.tables.infrastructure.models import TableModel
from modules.tables.public import TableSessionContext
from shared_kernel.clock import utcnow
from shared_kernel.config import get_settings
from shared_kernel.db import DbSession
from shared_kernel.errors import NotFound
from shared_kernel.events import Actor
from shared_kernel.ratelimit import limiter

router = APIRouter(prefix="/api/v1", tags=["tables"])
_STAFF = "/locations/{location_id}/tables"

Manager = Annotated[StaffContext, Depends(require_location_staff(Permission.TABLES_MANAGE))]
Operator = Annotated[StaffContext, Depends(require_location_staff(Permission.TABLES_OPERATE))]
Customer = Annotated[TableSessionContext, Depends(require_table_session())]

# QR scans are unauthenticated: limit per client IP and per token (anti-enumeration/abuse).
_scan_ip_limiter = limiter(30, 60)
_scan_token_limiter = limiter(20, 60)
_assistance_limiter = limiter(5, 60)
_MIN_TOKEN_LEN, _MAX_TOKEN_LEN = 20, 100
# QR tokens are URL-safe base64 (shared_kernel.ids.new_opaque_token). Anything else cannot
# match, and must not reach the database (e.g. a NUL byte makes PostgreSQL raise).
_TOKEN_RE = re.compile(r"[A-Za-z0-9_-]+")


# ---------------------------------------------------------------- mappers
def _tables_out(db: Session, tables: list[TableModel]) -> list[TableOut]:
    session_ids = [t.current_session_id for t in tables if t.current_session_id]
    sessions = svc.sessions_by_id(db, session_ids)
    devices = svc.device_counts(db, session_ids)
    now = utcnow()
    out: list[TableOut] = []
    for t in tables:
        s = sessions.get(t.current_session_id) if t.current_session_id else None
        out.append(
            TableOut(
                id=t.id,
                label=t.label,
                capacity=t.capacity,
                status=t.status,
                status_changed_at=t.status_changed_at,
                minutes_in_status=max(0, int((now - t.status_changed_at).total_seconds() // 60)),
                version=t.version,
                current_session=SessionSummaryOut(
                    id=s.id,
                    status=s.status,
                    opened_at=s.opened_at,
                    closed_at=s.closed_at,
                    close_reason=s.close_reason,
                    device_count=devices.get(s.id, 0),
                )
                if s
                else None,
                assistance_requested=t.assistance_requested_at is not None,
                assistance_requested_at=t.assistance_requested_at,
                assistance_reason=t.assistance_reason,
                out_of_service_reason=t.out_of_service_reason,
                qr_rotated_at=t.qr_rotated_at,
            )
        )
    return out


def _table_out(db: Session, table: TableModel) -> TableOut:
    return _tables_out(db, [table])[0]


def qr_url(qr_token: str) -> str:
    return f"{get_settings().public_web_url.rstrip('/')}/t/{qr_token}"


def _qr_out(table: TableModel) -> QrOut:
    url = qr_url(table.qr_token)
    buf = io.BytesIO()
    # standalone SVG incl. xmlns so it also renders as an <img> data URL
    segno.make(url, error="m").save(buf, kind="svg", xmldecl=False, scale=8, border=4)
    svg = buf.getvalue().decode()
    return QrOut(
        table_id=table.id, table_label=table.label, url=url, svg=svg, qr_rotated_at=table.qr_rotated_at
    )


# ---------------------------------------------------------------- staff: tables
@router.get(_STAFF, response_model=list[TableOut])
def list_tables(location_id: uuid.UUID, ctx: Operator, db: DbSession) -> list[TableOut]:
    return _tables_out(db, svc.list_tables(db, ctx.tenant_id, ctx.location_id))


@router.post(_STAFF, response_model=TableOut, status_code=201)
def create_table(location_id: uuid.UUID, body: TableIn, ctx: Manager, db: DbSession) -> TableOut:
    table = svc.create_table(
        db,
        ctx.tenant_id,
        ctx.location_id,
        label=body.label,
        capacity=body.capacity,
        actor=ctx.principal.actor,
    )
    return _table_out(db, table)


@router.get(_STAFF + "/{table_id}", response_model=TableOut)
def get_table(location_id: uuid.UUID, table_id: uuid.UUID, ctx: Operator, db: DbSession) -> TableOut:
    return _table_out(db, svc.get_table(db, ctx.tenant_id, ctx.location_id, table_id))


@router.patch(_STAFF + "/{table_id}", response_model=TableOut)
def update_table(
    location_id: uuid.UUID, table_id: uuid.UUID, body: TablePatch, ctx: Manager, db: DbSession
) -> TableOut:
    table = svc.update_table(
        db, ctx.tenant_id, ctx.location_id, table_id, label=body.label, capacity=body.capacity
    )
    return _table_out(db, table)


@router.get(_STAFF + "/{table_id}/history", response_model=list[HistoryOut])
def table_history(
    location_id: uuid.UUID, table_id: uuid.UUID, ctx: Operator, db: DbSession
) -> list[HistoryOut]:
    return [
        HistoryOut(
            from_status=h.from_status,
            to_status=h.to_status,
            session_id=h.session_id,
            actor_type=h.actor_type,
            actor_id=h.actor_id,
            reason=h.reason,
            occurred_at=h.occurred_at,
        )
        for h in svc.status_history(db, ctx.tenant_id, ctx.location_id, table_id)
    ]


@router.get(_STAFF + "/{table_id}/qr", response_model=QrOut)
def get_qr(location_id: uuid.UUID, table_id: uuid.UUID, ctx: Manager, db: DbSession) -> QrOut:
    return _qr_out(svc.get_table(db, ctx.tenant_id, ctx.location_id, table_id))


@router.post(_STAFF + "/{table_id}/qr/rotate", response_model=QrOut)
def rotate_qr(location_id: uuid.UUID, table_id: uuid.UUID, ctx: Manager, db: DbSession) -> QrOut:
    return _qr_out(svc.rotate_qr(db, ctx.tenant_id, ctx.location_id, table_id, ctx.principal.actor))


@router.post(_STAFF + "/{table_id}/out-of-service", response_model=TableOut)
def out_of_service(
    location_id: uuid.UUID, table_id: uuid.UUID, ctx: Manager, db: DbSession, body: ReasonIn | None = None
) -> TableOut:
    reason = body.reason if body else None
    return _table_out(
        db, svc.set_out_of_service(db, ctx.tenant_id, ctx.location_id, table_id, ctx.principal.actor, reason)
    )


@router.post(_STAFF + "/{table_id}/return-to-service", response_model=TableOut)
def return_to_service(location_id: uuid.UUID, table_id: uuid.UUID, ctx: Manager, db: DbSession) -> TableOut:
    return _table_out(
        db, svc.return_to_service(db, ctx.tenant_id, ctx.location_id, table_id, ctx.principal.actor)
    )


# ---------------------------------------------------------------- staff: operations
@router.post(_STAFF + "/{table_id}/vacate", response_model=TableOut)
def vacate(
    location_id: uuid.UUID, table_id: uuid.UUID, ctx: Operator, db: DbSession, body: ReasonIn | None = None
) -> TableOut:
    reason = (body.reason if body else None) or "guests_left"
    return _table_out(
        db, svc.vacate(db, ctx.tenant_id, ctx.location_id, table_id, ctx.principal.actor, reason)
    )


@router.post(_STAFF + "/{table_id}/cleaning/start", response_model=TableOut)
def start_cleaning(location_id: uuid.UUID, table_id: uuid.UUID, ctx: Operator, db: DbSession) -> TableOut:
    return _table_out(
        db, svc.start_cleaning(db, ctx.tenant_id, ctx.location_id, table_id, ctx.principal.actor)
    )


@router.post(_STAFF + "/{table_id}/cleaning/complete", response_model=TableOut)
def complete_cleaning(location_id: uuid.UUID, table_id: uuid.UUID, ctx: Operator, db: DbSession) -> TableOut:
    return _table_out(
        db, svc.complete_cleaning(db, ctx.tenant_id, ctx.location_id, table_id, ctx.principal.actor)
    )


@router.post(_STAFF + "/{table_id}/assistance/clear", response_model=TableOut)
def clear_assistance(location_id: uuid.UUID, table_id: uuid.UUID, ctx: Operator, db: DbSession) -> TableOut:
    return _table_out(
        db, svc.clear_assistance(db, ctx.tenant_id, ctx.location_id, table_id, ctx.principal.actor)
    )


@router.post(_STAFF + "/{table_id}/session/close", response_model=TableOut)
def close_session(
    location_id: uuid.UUID, table_id: uuid.UUID, body: RequiredReasonIn, ctx: Operator, db: DbSession
) -> TableOut:
    return _table_out(
        db,
        svc.staff_close_session(
            db, ctx.tenant_id, ctx.location_id, table_id, ctx.principal.actor, body.reason
        ),
    )


# ---------------------------------------------------------------- customer
@router.post("/tables/qr/{qr_token}/sessions", response_model=SessionOpenedOut, tags=["customer"])
def scan_qr(qr_token: str, request: Request, response: Response, db: DbSession) -> SessionOpenedOut:
    client = request.client.host if request.client else "unknown"
    _scan_ip_limiter.hit(f"ip:{client}")
    _scan_token_limiter.hit(f"tok:{qr_token[:_MAX_TOKEN_LEN]}")
    if not (_MIN_TOKEN_LEN <= len(qr_token) <= _MAX_TOKEN_LEN) or not _TOKEN_RE.fullmatch(qr_token):
        raise NotFound("Not found")
    access = svc.open_or_join(db, qr_token, peek_claims(request), request.headers.get("x-device-key"))
    claims = TableClaims(
        tenant_id=access.table.tenant_id,
        location_id=access.table.location_id,
        table_id=access.table.id,
        table_session_id=access.session.id,
        device_id=access.device_id,
    )
    token = issue_table_token(claims)
    csrf = set_table_cookies(response, token)
    response.status_code = 200 if access.joined else 201
    return SessionOpenedOut(
        table_session_id=access.session.id,
        table_label=access.table.label,
        location_id=access.table.location_id,
        location_name=access.location_name,
        token=token,
        csrf_token=csrf,
        joined=access.joined,
    )


@router.get("/customer/session", response_model=CustomerSessionOut, tags=["customer"])
def customer_session(table: Customer, db: DbSession) -> CustomerSessionOut:
    row = svc.get_table(db, table.tenant_id, table.location_id, table.table_id)
    sess = svc.sessions_by_id(db, [table.table_session_id])[table.table_session_id]
    location = get_location_info(db, table.tenant_id, table.location_id)
    return CustomerSessionOut(
        table_session_id=sess.id,
        table_label=row.label,
        location_id=table.location_id,
        location_name=location.name,
        status=sess.status,
        table_status=row.status,
        opened_at=sess.opened_at,
        assistance_requested=row.assistance_requested_at is not None,
    )


@router.post("/customer/assistance", response_model=AssistanceOut, tags=["customer"])
def request_assistance(body: AssistanceIn, table: Customer, db: DbSession) -> AssistanceOut:
    _assistance_limiter.hit(f"session:{table.table_session_id}")
    row, created = svc.request_assistance(
        db,
        table.tenant_id,
        table.table_id,
        table.table_session_id,
        body.reason,
        Actor(type="customer", id=table.actor_id),
    )
    return AssistanceOut(
        assistance_requested=True,
        assistance_requested_at=row.assistance_requested_at,
        already_pending=not created,
    )
