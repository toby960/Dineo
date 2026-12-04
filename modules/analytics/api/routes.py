from __future__ import annotations

import uuid
from datetime import date
from typing import Annotated

from fastapi import APIRouter, Depends, Query

from contracts.permissions import Permission
from modules.analytics.application import reports as r
from modules.identity.public import StaffContext, require_location_staff
from shared_kernel.db import DbSession

router = APIRouter(prefix="/api/v1/locations/{location_id}/reports", tags=["analytics"])

Staff = Annotated[StaffContext, Depends(require_location_staff(Permission.REPORTS_READ))]
DateFrom = Annotated[
    date | None, Query(alias="from", description="First business date (location timezone), inclusive")
]
DateTo = Annotated[date | None, Query(alias="to", description="Last business date, inclusive")]


def _scope(db: DbSession, ctx: StaffContext, start: date | None, end: date | None) -> r.Scope:
    return r.resolve_scope(db, ctx.tenant_id, ctx.location_id, start, end)


@router.get("/sales", response_model=r.SalesReport)
def sales(
    location_id: uuid.UUID, ctx: Staff, db: DbSession, start: DateFrom = None, end: DateTo = None
) -> r.SalesReport:
    """Orders, net item sales, AOV, cancellations and rejections per business day."""
    return r.sales_report(db, _scope(db, ctx, start, end))


@router.get("/items", response_model=r.ItemsReport)
def items(
    location_id: uuid.UUID, ctx: Staff, db: DbSession, start: DateFrom = None, end: DateTo = None
) -> r.ItemsReport:
    """Item mix: quantity and net sales per menu item (cancelled items excluded)."""
    return r.items_report(db, _scope(db, ctx, start, end))


@router.get("/service-times", response_model=r.ServiceTimesReport)
def service_times(
    location_id: uuid.UUID, ctx: Staff, db: DbSession, start: DateFrom = None, end: DateTo = None
) -> r.ServiceTimesReport:
    """Average, p50 and p90 (nearest-rank) durations in seconds."""
    return r.service_times_report(db, _scope(db, ctx, start, end))


@router.get("/payments", response_model=r.PaymentsReport)
def payments(
    location_id: uuid.UUID, ctx: Staff, db: DbSession, start: DateFrom = None, end: DateTo = None
) -> r.PaymentsReport:
    """Collected amounts, tips, refunds, net, by method, failed payments and settled bills."""
    return r.payments_report(db, _scope(db, ctx, start, end))
