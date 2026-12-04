"""Public interface of the tables module.  CONTRACT — signatures fixed by the lead."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy.orm import Session

from shared_kernel.events import Actor
from shared_kernel.registry import ModuleRegistry


@dataclass(frozen=True)
class TableSessionContext:
    """Authenticated customer device bound to an open table session.

    Built ONLY from a verified signed token + DB check, never from request input.
    """

    tenant_id: uuid.UUID
    location_id: uuid.UUID
    table_id: uuid.UUID
    table_label: str
    table_session_id: uuid.UUID
    device_id: str

    @property
    def actor_id(self) -> str:
        return f"table_session:{self.table_session_id}:{self.device_id}"


@dataclass(frozen=True)
class TableSessionInfo:
    table_session_id: uuid.UUID
    tenant_id: uuid.UUID
    location_id: uuid.UUID
    table_id: uuid.UUID
    table_label: str
    status: str  # "OPEN" | "CLOSED"
    table_status: str  # current table lifecycle status
    opened_at: datetime
    closed_at: datetime | None


def require_table_session() -> Callable[..., TableSessionContext]:
    """FastAPI dependency factory for customer routes.

    Reads the `ss_table` httpOnly cookie or `X-Table-Session` header, verifies signature,
    expiry and that the session is still OPEN. Raises Unauthenticated otherwise.
    Cookie-authenticated unsafe requests must pass the CSRF double-submit check
    (`ss_table_csrf` cookie == `X-CSRF-Token` header).
    """
    from modules.tables.api.dependencies import require_table_session as impl

    return impl()


def get_table_session(
    session: Session, tenant_id: uuid.UUID, table_session_id: uuid.UUID
) -> TableSessionInfo:
    """Raises NotFound for unknown or other-tenant sessions."""
    from modules.tables.application.public_queries import get_table_session as impl

    return impl(session, tenant_id, table_session_id)


def assert_session_accepts_orders(
    session: Session, tenant_id: uuid.UUID, table_session_id: uuid.UUID
) -> TableSessionInfo:
    """Raises Conflict(code="TABLE_SESSION_NOT_ORDERABLE") unless the session is OPEN and the
    table is in an ordering-capable state (not PAYMENT_PENDING/PAID/VACATED/...)."""
    from modules.tables.application.public_queries import assert_session_accepts_orders as impl

    return impl(session, tenant_id, table_session_id)


def stop_ordering_for_bill(
    session: Session, tenant_id: uuid.UUID, table_session_id: uuid.UUID, bill_id: uuid.UUID, actor: Actor
) -> None:
    """Synchronously move the session's table to PAYMENT_PENDING in the caller's transaction.

    Billing calls this when it opens a bill, so no order can be accepted between "bill opened"
    and the asynchronous bill.created consumer (an order there could be settled unbilled).
    Callers hold the session's advisory lock; this takes the table row lock (same order as
    ordering's submit, so no deadlock). No-op for unknown/closed sessions or non-orderable tables.
    """
    from modules.tables.application.public_queries import stop_ordering_for_bill as impl

    impl(session, tenant_id, table_session_id, bill_id, actor)


def register(registry: ModuleRegistry) -> None:
    from modules.tables.api.routes import router
    from modules.tables.application.consumers import subscribe

    registry.add_router(router)
    subscribe(registry)
