"""Billing HTTP API (customer + staff). One transaction per request (DbSession)."""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query
from fastapi.responses import JSONResponse

from contracts.permissions import Permission
from modules.billing.api.dependencies import CustomerSession
from modules.billing.api.schemas import (
    AllocationOut,
    BillOut,
    BillPage,
    CustomerBillOut,
    DiscountIn,
    SplitIn,
    SplitOut,
)
from modules.billing.application import services as svc
from modules.billing.domain.calculation import DiscountKind
from modules.billing.domain.model import BillStatus, balance_due
from modules.billing.infrastructure.models import BillModel
from modules.identity.public import StaffContext, require_location_staff
from modules.restaurants.public import get_location_settings
from shared_kernel.db import DbSession
from shared_kernel.errors import NotFound, ValidationFailed
from shared_kernel.events import Actor

router = APIRouter(prefix="/api/v1", tags=["billing"])

ReadStaff = Annotated[StaffContext, Depends(require_location_staff(Permission.BILLING_READ))]
ManageStaff = Annotated[StaffContext, Depends(require_location_staff(Permission.BILLING_MANAGE))]


def _customer_out(db: DbSession, bill: BillModel) -> CustomerBillOut:
    policy = get_location_settings(db, bill.tenant_id, bill.location_id).data.split_bill_policy
    return CustomerBillOut.model_validate(
        {**BillOut.of(bill).model_dump(), "split_allowed": policy != "disabled"}
    )


def _customer_bill(db: DbSession, ctx: CustomerSession) -> BillModel:
    bill = svc.session_bill(db, ctx.tenant_id, ctx.table_session_id)
    if bill is None:
        raise NotFound("No bill has been requested for this table yet", code="BILL_NOT_FOUND")
    return bill


# ------------------------------------------------------------------ customer
@router.get("/customer/bill/preview", response_model=CustomerBillOut)
def preview_bill(ctx: CustomerSession, db: DbSession) -> CustomerBillOut:
    """What the bill looks like now. Read-only: does NOT create a bill or change the table.
    If the bill was already requested, that bill is returned (status != PREVIEW)."""
    bill = svc.session_bill(db, ctx.tenant_id, ctx.table_session_id)
    if bill is not None:
        return _customer_out(db, bill)
    data, version, computed = svc.preview(db, ctx.tenant_id, ctx.location_id, ctx.table_session_id)
    out = BillOut.preview(
        table_session_id=ctx.table_session_id, settings=data, settings_version=version, computed=computed
    )
    return CustomerBillOut.model_validate(
        {
            **out.model_dump(),
            "table_id": ctx.table_id,
            "table_label": ctx.table_label,
            "split_allowed": data.split_bill_policy != "disabled",
        }
    )


@router.post(
    "/customer/bill",
    response_model=CustomerBillOut,
    status_code=201,
    responses={200: {"model": CustomerBillOut, "description": "The bill already existed"}},
)
def request_bill(ctx: CustomerSession, db: DbSession) -> JSONResponse:
    """Request the bill: creates the session's bill (201, emits bill.created ⇒ the table moves to
    PAYMENT_PENDING and stops taking orders) or returns the existing one (200)."""
    bill, created = svc.create_or_get_bill(
        db,
        tenant_id=ctx.tenant_id,
        location_id=ctx.location_id,
        table_session_id=ctx.table_session_id,
        actor=Actor(type="customer", id=ctx.actor_id),
    )
    return JSONResponse(_customer_out(db, bill).model_dump(mode="json"), status_code=201 if created else 200)


@router.get("/customer/bill", response_model=CustomerBillOut)
def get_customer_bill(ctx: CustomerSession, db: DbSession) -> CustomerBillOut:
    return _customer_out(db, _customer_bill(db, ctx))


@router.post("/customer/bill/split", response_model=SplitOut)
def split_bill(body: SplitIn, ctx: CustomerSession, db: DbSession) -> SplitOut:
    """Equal split of the balance due; allocations sum exactly to it (remainder to the first
    parts). Nothing is stored; each guest pays an allocation via /customer/payments."""
    bill = _customer_bill(db, ctx)
    amounts = svc.split_bill_equal(db, bill, body.parts)
    return SplitOut(
        bill_id=bill.id,
        mode=body.mode,
        parts=body.parts,
        currency=bill.currency,
        balance_due_minor=balance_due(bill.total_minor, bill.paid_minor),
        allocations=[AllocationOut(part=i + 1, amount_minor=a) for i, a in enumerate(amounts)],
    )


# ------------------------------------------------------------------ staff
@router.get("/locations/{location_id}/bills", response_model=BillPage)
def list_bills(
    location_id: uuid.UUID,
    ctx: ReadStaff,
    db: DbSession,
    status: Annotated[list[str] | None, Query()] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> BillPage:
    """Newest first. `status` may repeat or be comma-separated."""
    statuses: list[str] = []
    for raw in status or []:
        for s in raw.split(","):
            s = s.strip().upper()
            if not s:
                continue
            if s not in BillStatus.__members__:
                raise ValidationFailed(f"Unknown bill status {s}", code="INVALID_STATUS_FILTER")
            statuses.append(s)
    bills, total = svc.list_bills(db, ctx.tenant_id, ctx.location_id, statuses, limit, offset)
    return BillPage(items=[BillOut.of(b) for b in bills], total=total, limit=limit, offset=offset)


@router.get("/locations/{location_id}/bills/{bill_id}", response_model=BillOut)
def get_bill(location_id: uuid.UUID, bill_id: uuid.UUID, ctx: ReadStaff, db: DbSession) -> BillOut:
    return BillOut.of(svc.get_bill(db, ctx.tenant_id, bill_id, location_id=ctx.location_id))


@router.post(
    "/locations/{location_id}/table-sessions/{table_session_id}/bill",
    response_model=BillOut,
    status_code=201,
    responses={200: {"model": BillOut, "description": "The bill already existed"}},
)
def staff_request_bill(
    location_id: uuid.UUID, table_session_id: uuid.UUID, ctx: ReadStaff, db: DbSession
) -> JSONResponse:
    bill, created = svc.create_or_get_bill(
        db,
        tenant_id=ctx.tenant_id,
        location_id=ctx.location_id,
        table_session_id=table_session_id,
        actor=ctx.actor,
    )
    return JSONResponse(BillOut.of(bill).model_dump(mode="json"), status_code=201 if created else 200)


@router.post("/locations/{location_id}/bills/{bill_id}/discounts", response_model=BillOut, status_code=201)
def add_discount(
    location_id: uuid.UUID, bill_id: uuid.UUID, body: DiscountIn, ctx: ManageStaff, db: DbSession
) -> BillOut:
    """Only while the bill is OPEN with nothing paid (409 BILL_HAS_PAYMENTS / BILL_NOT_OPEN). Audited."""
    bill = svc.get_bill(db, ctx.tenant_id, bill_id, location_id=ctx.location_id, lock=True)
    svc.add_discount(
        db,
        bill,
        kind=DiscountKind(body.kind),
        percent=body.percent,
        amount_minor=body.amount_minor,
        reason=body.reason,
        actor=ctx.actor,
    )
    return BillOut.of(bill)
