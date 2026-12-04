"""Ordering HTTP API (customer + staff). One transaction per request (DbSession)."""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timedelta
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Header, Query
from fastapi.responses import JSONResponse

from contracts.permissions import Permission
from modules.identity.public import StaffContext, require_location_staff
from modules.ordering.api.dependencies import CustomerSession
from modules.ordering.api.schemas import (
    CancelIn,
    CustomerOrderList,
    CustomerOrderOut,
    OrderOut,
    OrderPage,
    RejectIn,
    StaffOrderOut,
    StaffSubmitOrderIn,
    SubmitOrderIn,
)
from modules.ordering.application import services as svc
from modules.ordering.domain.model import CUSTOMER_CANCELLABLE, OrderSource, OrderStatus
from modules.ordering.infrastructure.models import OrderModel
from modules.restaurants.public import get_location_settings
from shared_kernel.clock import utcnow
from shared_kernel.db import DbSession
from shared_kernel.errors import ValidationFailed
from shared_kernel.events import Actor
from shared_kernel.idempotency import fingerprint, run_idempotent

router = APIRouter(prefix="/api/v1", tags=["ordering"])

IdempotencyKey = Annotated[str | None, Header(alias="Idempotency-Key")]
ReadStaff = Annotated[StaffContext, Depends(require_location_staff(Permission.ORDERS_READ))]
CreateStaff = Annotated[StaffContext, Depends(require_location_staff(Permission.ORDERS_CREATE))]
ManageStaff = Annotated[StaffContext, Depends(require_location_staff(Permission.ORDERS_MANAGE))]


def _fp(**parts: Any) -> str:
    return fingerprint(json.dumps(parts, sort_keys=True, default=str))


def _lines(body: SubmitOrderIn) -> list[svc.CartLine]:
    return [
        svc.CartLine(
            menu_item_id=ln.menu_item_id,
            quantity=ln.quantity,
            modifier_option_ids=tuple(ln.modifier_option_ids),
            special_instructions=ln.special_instructions,
        )
        for ln in body.items
    ]


def _cancellable_until(order: OrderModel, window_seconds: int) -> datetime | None:
    if order.status not in CUSTOMER_CANCELLABLE:
        return None
    until = order.submitted_at + timedelta(seconds=window_seconds)
    return until if utcnow() <= until else None


def _customer_out(db: DbSession, ctx: Any, order: OrderModel) -> CustomerOrderOut:
    window = get_location_settings(db, ctx.tenant_id, ctx.location_id).data.customer_cancel_window_seconds
    return CustomerOrderOut.build(order, _cancellable_until(order, window))


def _staff_out(db: DbSession, order: OrderModel) -> StaffOrderOut:
    return StaffOrderOut.build(order, svc.history_of(db, order.tenant_id, order.id))


# ------------------------------------------------------------------ customer
@router.post("/customer/orders", status_code=201, response_model=CustomerOrderOut)
def submit_customer_order(
    body: SubmitOrderIn,
    ctx: CustomerSession,
    db: DbSession,
    idempotency_key: IdempotencyKey = None,
) -> JSONResponse:
    """Submit the cart. Prices/totals are computed by the server only. `Idempotency-Key`
    is required (scope: the table session); a retry with the same key returns the same order."""

    def compute() -> dict[str, Any]:
        order = svc.submit_order(
            db,
            tenant_id=ctx.tenant_id,
            location_id=ctx.location_id,
            table_session_id=ctx.table_session_id,
            source=OrderSource.CUSTOMER_QR,
            actor=Actor(type="customer", id=ctx.actor_id),
            lines=_lines(body),
        )
        return _customer_out(db, ctx, order).model_dump(mode="json")

    result = run_idempotent(
        db,
        scope=f"ordering.customer:{ctx.tenant_id}:{ctx.table_session_id}",
        key=idempotency_key or "",
        request_fingerprint=_fp(**body.model_dump(mode="json")),
        compute=compute,
    )
    return JSONResponse(result.body, status_code=result.status_code)


@router.get("/customer/orders", response_model=CustomerOrderList)
def list_customer_orders(ctx: CustomerSession, db: DbSession) -> CustomerOrderList:
    """All orders of the caller's table session (every device of a shared session), newest first."""
    orders, _ = svc.list_orders(db, ctx.tenant_id, table_session_id=ctx.table_session_id, limit=200)
    window = get_location_settings(db, ctx.tenant_id, ctx.location_id).data.customer_cancel_window_seconds
    return CustomerOrderList(items=[CustomerOrderOut.build(o, _cancellable_until(o, window)) for o in orders])


@router.get("/customer/orders/{order_id}", response_model=CustomerOrderOut)
def get_customer_order(order_id: uuid.UUID, ctx: CustomerSession, db: DbSession) -> CustomerOrderOut:
    order = svc.get_order(db, ctx.tenant_id, order_id, table_session_id=ctx.table_session_id)
    return _customer_out(db, ctx, order)


@router.post("/customer/orders/{order_id}/cancel", response_model=CustomerOrderOut)
def cancel_customer_order(order_id: uuid.UUID, ctx: CustomerSession, db: DbSession) -> CustomerOrderOut:
    """Only SUBMITTED/ACCEPTED orders within `customer_cancel_window_seconds` of submission;
    otherwise 409 CANCEL_WINDOW_CLOSED (ask staff)."""
    order = svc.get_order(db, ctx.tenant_id, order_id, table_session_id=ctx.table_session_id, lock=True)
    window = get_location_settings(db, ctx.tenant_id, ctx.location_id).data.customer_cancel_window_seconds
    svc.customer_cancel(db, order, Actor(type="customer", id=ctx.actor_id), window)
    return CustomerOrderOut.build(order, None)


# ------------------------------------------------------------------ staff
@router.get("/locations/{location_id}/orders", response_model=OrderPage)
def list_orders(
    location_id: uuid.UUID,
    ctx: ReadStaff,
    db: DbSession,
    status: Annotated[list[str] | None, Query()] = None,
    table_session_id: uuid.UUID | None = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> OrderPage:
    """Newest first. `status` may repeat (`?status=SUBMITTED&status=ACCEPTED`) or be comma-separated."""
    statuses: list[str] = []
    for raw in status or []:
        for s in raw.split(","):
            s = s.strip().upper()
            if not s:
                continue
            if s not in OrderStatus.__members__:
                raise ValidationFailed(f"Unknown order status {s}", code="INVALID_STATUS_FILTER")
            statuses.append(s)
    orders, total = svc.list_orders(
        db,
        ctx.tenant_id,
        location_id=ctx.location_id,
        table_session_id=table_session_id,
        statuses=statuses,
        limit=limit,
        offset=offset,
    )
    return OrderPage(items=[OrderOut.of(o) for o in orders], total=total, limit=limit, offset=offset)


@router.get("/locations/{location_id}/orders/{order_id}", response_model=StaffOrderOut)
def get_order(location_id: uuid.UUID, order_id: uuid.UUID, ctx: ReadStaff, db: DbSession) -> StaffOrderOut:
    order = svc.get_order(db, ctx.tenant_id, order_id, location_id=ctx.location_id)
    return _staff_out(db, order)


@router.post("/locations/{location_id}/orders", status_code=201, response_model=StaffOrderOut)
def submit_staff_order(
    location_id: uuid.UUID,
    body: StaffSubmitOrderIn,
    ctx: CreateStaff,
    db: DbSession,
    idempotency_key: IdempotencyKey = None,
) -> JSONResponse:
    """Staff-assisted order for an open table session of this location (source "staff")."""

    def compute() -> dict[str, Any]:
        order = svc.submit_order(
            db,
            tenant_id=ctx.tenant_id,
            location_id=ctx.location_id,
            table_session_id=body.table_session_id,
            source=OrderSource.STAFF,
            actor=ctx.actor,
            lines=_lines(body),
        )
        return _staff_out(db, order).model_dump(mode="json")

    result = run_idempotent(
        db,
        scope=f"ordering.staff:{ctx.tenant_id}:{ctx.location_id}",
        key=idempotency_key or "",
        request_fingerprint=_fp(**body.model_dump(mode="json")),
        compute=compute,
    )
    return JSONResponse(result.body, status_code=result.status_code)


def _locked(db: DbSession, ctx: StaffContext, order_id: uuid.UUID) -> OrderModel:
    return svc.get_order(db, ctx.tenant_id, order_id, location_id=ctx.location_id, lock=True)


@router.post("/locations/{location_id}/orders/{order_id}/accept", response_model=StaffOrderOut)
def accept_order(
    location_id: uuid.UUID, order_id: uuid.UUID, ctx: ManageStaff, db: DbSession
) -> StaffOrderOut:
    order = svc.accept_order(db, _locked(db, ctx, order_id), ctx.actor)
    return _staff_out(db, order)


@router.post("/locations/{location_id}/orders/{order_id}/reject", response_model=StaffOrderOut)
def reject_order(
    location_id: uuid.UUID, order_id: uuid.UUID, body: RejectIn, ctx: ManageStaff, db: DbSession
) -> StaffOrderOut:
    order = svc.reject_order(db, _locked(db, ctx, order_id), ctx.actor, body.reason)
    return _staff_out(db, order)


@router.post("/locations/{location_id}/orders/{order_id}/cancel", response_model=StaffOrderOut)
def cancel_order(
    location_id: uuid.UUID, order_id: uuid.UUID, body: CancelIn, ctx: ManageStaff, db: DbSession
) -> StaffOrderOut:
    """Whole order (no `order_item_ids`) or selected items. Audited."""
    order = svc.staff_cancel(db, _locked(db, ctx, order_id), ctx.actor, body.reason, body.order_item_ids)
    return _staff_out(db, order)


@router.post("/locations/{location_id}/orders/{order_id}/serve", response_model=StaffOrderOut)
def serve_order(
    location_id: uuid.UUID, order_id: uuid.UUID, ctx: ManageStaff, db: DbSession
) -> StaffOrderOut:
    order = svc.serve_order(db, _locked(db, ctx, order_id), ctx.actor)
    return _staff_out(db, order)
