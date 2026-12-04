"""Customer table-session authentication (exported via modules.tables.public)."""

from __future__ import annotations

import hmac
import secrets
from collections.abc import Callable

from fastapi import Request, Response
from sqlalchemy.orm import Session

from modules.tables.application.session_tokens import TableClaims, decode_table_token
from modules.tables.domain.lifecycle import SessionStatus
from modules.tables.infrastructure.models import TableModel, TableSessionModel
from modules.tables.public import TableSessionContext
from shared_kernel.config import get_settings
from shared_kernel.db import DbSession
from shared_kernel.errors import AppError, Forbidden, Unauthenticated

TABLE_COOKIE = "ss_table"
TABLE_CSRF_COOKIE = "ss_table_csrf"
TABLE_HEADER = "x-table-session"
CSRF_HEADER = "x-csrf-token"
_UNSAFE = {"POST", "PUT", "PATCH", "DELETE"}


def set_table_cookies(response: Response, token: str) -> str:
    s = get_settings()
    csrf = secrets.token_urlsafe(24)
    for name, value, http_only in ((TABLE_COOKIE, token, True), (TABLE_CSRF_COOKIE, csrf, False)):
        response.set_cookie(
            name,
            value,
            httponly=http_only,
            secure=s.cookie_secure,
            samesite="lax",
            max_age=s.table_token_ttl_seconds,
            path="/",
        )
    return csrf


def extract_table_token(request: Request) -> str | None:
    """Header (non-browser clients, no CSRF needed) or httpOnly cookie (CSRF on writes)."""
    header = request.headers.get(TABLE_HEADER)
    if header:
        return header.strip()
    cookie = request.cookies.get(TABLE_COOKIE)
    if cookie:
        if request.method in _UNSAFE:
            sent = request.headers.get(CSRF_HEADER, "")
            expected = request.cookies.get(TABLE_CSRF_COOKIE, "")
            # bytes, not str: compare_digest raises TypeError for non-ASCII str (-> 500)
            if not expected or not hmac.compare_digest(
                sent.encode("utf-8", "surrogateescape"), expected.encode("utf-8", "surrogateescape")
            ):
                raise Forbidden("CSRF token missing or invalid", code="CSRF_FAILED")
        return cookie
    return None


def peek_claims(request: Request) -> TableClaims | None:
    """Best-effort read of an existing token (no CSRF / errors). Used to recognise a device
    re-scanning the QR of the table it is already seated at."""
    token = request.headers.get(TABLE_HEADER) or request.cookies.get(TABLE_COOKIE)
    if not token:
        return None
    try:
        return decode_table_token(token.strip())
    except AppError:
        return None


def resolve_context(session: Session, claims: TableClaims) -> TableSessionContext:
    """Token claims must match an OPEN session of the same tenant/location/table."""
    sess = session.get(TableSessionModel, claims.table_session_id)
    table = session.get(TableModel, claims.table_id)
    valid = (
        sess is not None
        and table is not None
        and sess.status == SessionStatus.OPEN
        and sess.tenant_id == claims.tenant_id
        and sess.location_id == claims.location_id
        and sess.table_id == claims.table_id
        and table.tenant_id == claims.tenant_id
        and table.location_id == claims.location_id
        and table.current_session_id == sess.id
    )
    if not valid or table is None:
        raise Unauthenticated(
            "This table session has ended; please scan the QR code again", code="TABLE_SESSION_CLOSED"
        )
    return TableSessionContext(
        tenant_id=claims.tenant_id,
        location_id=claims.location_id,
        table_id=claims.table_id,
        table_label=table.label,
        table_session_id=claims.table_session_id,
        device_id=claims.device_id,
    )


def require_table_session() -> Callable[..., TableSessionContext]:
    def dependency(request: Request, db: DbSession) -> TableSessionContext:
        cached = getattr(request.state, "table_session_ctx", None)
        if isinstance(cached, TableSessionContext):
            return cached
        token = extract_table_token(request)
        if not token:
            raise Unauthenticated(
                "Table session required; scan the table QR code", code="TABLE_SESSION_REQUIRED"
            )
        ctx = resolve_context(db, decode_table_token(token))
        request.state.table_session_ctx = ctx
        return ctx

    return dependency
