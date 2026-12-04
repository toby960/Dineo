from __future__ import annotations

import uuid
from collections.abc import Callable
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Query

from contracts.permissions import Permission
from modules.identity.public import StaffContext, require_location_staff
from modules.notifications.application import services as svc
from modules.tables.public import TableSessionContext, require_table_session
from shared_kernel.db import DbSession
from shared_kernel.errors import Unauthenticated
from shared_kernel.pagination import Page
from shared_kernel.schemas import ApiResponse

router = APIRouter(prefix="/api/v1", tags=["notifications"])


def _tables_unavailable() -> TableSessionContext:
    """Fail closed while the tables module is not enabled."""
    raise Unauthenticated("Table session required", code="TABLE_SESSION_REQUIRED")


# The single dependency object used by the customer route. Bound once by customer_router():
# the real tables dependency when tables is enabled, otherwise the fail-closed placeholder.
# Tests override exactly this object via app.dependency_overrides.
customer_session_dependency: Callable[..., TableSessionContext] = _tables_unavailable


def bind_customer_session(tables_enabled: bool) -> Callable[..., TableSessionContext]:
    global customer_session_dependency
    if tables_enabled and customer_session_dependency is _tables_unavailable:
        # imported only when enabled: importing it registers the tables ORM models
        customer_session_dependency = require_table_session()
    return customer_session_dependency


class StaffNotificationOut(ApiResponse):
    id: uuid.UUID
    kind: str
    title: str
    body: str
    created_at: datetime
    table_session_id: uuid.UUID | None
    read: bool


class CustomerNotificationOut(ApiResponse):
    id: uuid.UUID
    kind: str
    title: str
    body: str
    created_at: datetime


class CustomerNotificationsOut(ApiResponse):
    items: list[CustomerNotificationOut]


def _staff_out(v: svc.NotificationView) -> StaffNotificationOut:
    return StaffNotificationOut(
        id=v.id,
        kind=v.kind,
        title=v.title,
        body=v.body,
        created_at=v.created_at,
        table_session_id=v.table_session_id,
        read=v.read,
    )


@router.get("/locations/{location_id}/notifications", response_model=Page[StaffNotificationOut])
def list_notifications(
    location_id: uuid.UUID,
    ctx: Annotated[StaffContext, Depends(require_location_staff(Permission.NOTIFICATIONS_READ))],
    db: DbSession,
    unread_only: bool = False,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> Page[StaffNotificationOut]:
    views, total = svc.list_staff_notifications(
        db,
        tenant_id=ctx.tenant_id,
        location_id=ctx.location_id,
        user_id=ctx.principal.user_id,
        unread_only=unread_only,
        limit=limit,
        offset=offset,
    )
    return Page[StaffNotificationOut](
        items=[_staff_out(v) for v in views], total=total, limit=limit, offset=offset
    )


@router.post(
    "/locations/{location_id}/notifications/{notification_id}/read",
    response_model=StaffNotificationOut,
)
def read_notification(
    location_id: uuid.UUID,
    notification_id: uuid.UUID,
    ctx: Annotated[StaffContext, Depends(require_location_staff(Permission.NOTIFICATIONS_READ))],
    db: DbSession,
) -> StaffNotificationOut:
    """Idempotent: marking an already-read notification returns 200 again."""
    v = svc.mark_read(
        db,
        tenant_id=ctx.tenant_id,
        location_id=ctx.location_id,
        user_id=ctx.principal.user_id,
        notification_id=notification_id,
    )
    return _staff_out(v)


def customer_router(tables_enabled: bool) -> APIRouter:
    bind_customer_session(tables_enabled)
    customer = APIRouter(prefix="/api/v1", tags=["notifications"])

    @customer.get("/customer/notifications", response_model=CustomerNotificationsOut)
    def customer_notifications(
        # string annotation (PEP 563) is resolved now, against the freshly bound global
        session_ctx: Annotated[TableSessionContext, Depends(customer_session_dependency)],
        db: DbSession,
    ) -> CustomerNotificationsOut:
        """Notifications for the caller's own table session only (latest 50)."""
        views = svc.list_session_notifications(
            db,
            tenant_id=session_ctx.tenant_id,
            location_id=session_ctx.location_id,
            table_session_id=session_ctx.table_session_id,
        )
        return CustomerNotificationsOut(
            items=[
                CustomerNotificationOut(
                    id=v.id, kind=v.kind, title=v.title, body=v.body, created_at=v.created_at
                )
                for v in views
            ]
        )

    return customer
