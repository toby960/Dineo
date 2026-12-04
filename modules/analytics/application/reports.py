"""Report queries over the analytics read models. Metric definitions: README.md.

All reports are mandatory-scoped by tenant AND location, filter by business date in the
location timezone, and only include money in the location currency.
"""

from __future__ import annotations

import uuid
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime

from pydantic import BaseModel
from sqlalchemy import and_, func, select
from sqlalchemy.orm import Session

from modules.analytics.domain.metrics import (
    DurationStats,
    average_order_value_minor,
    business_date,
    days,
    duration_stats,
    seconds_between,
    validate_range,
)
from modules.analytics.infrastructure.models import (
    BillFact,
    OrderFact,
    OrderItemFact,
    PaymentFact,
    RefundFact,
    TableSessionFact,
)
from modules.restaurants.public import get_location_settings
from shared_kernel.clock import utcnow
from shared_kernel.errors import ValidationFailed

FRESHNESS = "near-real-time; eventual (event-driven read model, typically seconds behind)"


@dataclass(frozen=True)
class Scope:
    tenant_id: uuid.UUID
    location_id: uuid.UUID
    start: date
    end: date
    timezone: str
    currency: str


def resolve_scope(
    session: Session, tenant_id: uuid.UUID, location_id: uuid.UUID, start: date | None, end: date | None
) -> Scope:
    """Defaults to today (location timezone). Caller has verified location ownership."""
    settings = get_location_settings(session, tenant_id, location_id).data
    today = business_date(utcnow(), settings.timezone)
    s = start or end or today
    e = end or start or today
    try:
        validate_range(s, e)
    except ValueError as exc:
        raise ValidationFailed(str(exc), code="REPORT_RANGE_INVALID") from exc
    return Scope(tenant_id, location_id, s, e, settings.timezone, settings.currency)


class ReportMeta(BaseModel):
    location_id: uuid.UUID
    date_from: date
    date_to: date
    timezone: str
    currency: str
    generated_at: datetime
    freshness: str


def _meta(scope: Scope) -> ReportMeta:
    return ReportMeta(
        location_id=scope.location_id,
        date_from=scope.start,
        date_to=scope.end,
        timezone=scope.timezone,
        currency=scope.currency,
        generated_at=utcnow(),
        freshness=FRESHNESS,
    )


def _orders_in_scope(scope: Scope):  # type: ignore[no-untyped-def]
    return (
        OrderFact.tenant_id == scope.tenant_id,
        OrderFact.location_id == scope.location_id,
        OrderFact.submitted_at.is_not(None),
        OrderFact.business_date >= scope.start,
        OrderFact.business_date <= scope.end,
        OrderFact.currency == scope.currency,
    )


def _counted_order():  # type: ignore[no-untyped-def]
    return and_(OrderFact.rejected_at.is_(None), OrderFact.whole_order_cancelled.is_(False))


def _sold_item():  # type: ignore[no-untyped-def]
    return and_(OrderItemFact.cancelled.is_(False), OrderItemFact.name.is_not(None))


# ---------------------------------------------------------------- sales
class SalesFigures(BaseModel):
    orders_count: int
    net_sales_minor: int
    items_sold: int
    average_order_value_minor: int
    cancelled_orders_count: int
    rejected_orders_count: int
    cancelled_items_count: int


class SalesDay(SalesFigures):
    business_date: date


class SalesReport(ReportMeta):
    totals: SalesFigures
    days: list[SalesDay]


def sales_report(session: Session, scope: Scope) -> SalesReport:
    item_sums = (
        select(
            OrderItemFact.order_id.label("order_id"),
            func.coalesce(func.sum(OrderItemFact.line_total_minor).filter(_sold_item()), 0).label(
                "net_minor"
            ),
            func.coalesce(func.sum(OrderItemFact.quantity).filter(_sold_item()), 0).label("qty"),
            func.count().filter(OrderItemFact.cancelled.is_(True)).label("cancelled_items"),
        )
        .where(OrderItemFact.tenant_id == scope.tenant_id, OrderItemFact.location_id == scope.location_id)
        .group_by(OrderItemFact.order_id)
        .subquery()
    )
    rows = session.execute(
        select(
            OrderFact.business_date,
            OrderFact.rejected_at.is_not(None),
            OrderFact.whole_order_cancelled,
            func.coalesce(item_sums.c.net_minor, 0),
            func.coalesce(item_sums.c.qty, 0),
            func.coalesce(item_sums.c.cancelled_items, 0),
        )
        .outerjoin(item_sums, item_sums.c.order_id == OrderFact.order_id)
        .where(*_orders_in_scope(scope))
    ).all()

    acc: dict[date, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    for bdate, rejected, cancelled, net, qty, cancelled_items in rows:
        a = acc[bdate]
        if rejected:
            a["rejected_orders_count"] += 1
        elif cancelled:
            a["cancelled_orders_count"] += 1
        else:
            a["orders_count"] += 1
            a["net_sales_minor"] += int(net)
            a["items_sold"] += int(qty)
            a["cancelled_items_count"] += int(cancelled_items)

    def figures(a: dict[str, int]) -> dict[str, int]:
        keys = (
            "orders_count",
            "net_sales_minor",
            "items_sold",
            "cancelled_orders_count",
            "rejected_orders_count",
            "cancelled_items_count",
        )
        out = {k: a.get(k, 0) for k in keys}
        out["average_order_value_minor"] = average_order_value_minor(
            out["net_sales_minor"], out["orders_count"]
        )
        return out

    total: dict[str, int] = defaultdict(int)
    day_rows = []
    for d in days(scope.start, scope.end):
        f = figures(acc.get(d, {}))
        for k, v in f.items():
            total[k] += v
        day_rows.append(SalesDay(business_date=d, **f))
    return SalesReport(**_meta(scope).model_dump(), totals=SalesFigures(**figures(total)), days=day_rows)


# ---------------------------------------------------------------- items
class ItemLine(BaseModel):
    menu_item_id: uuid.UUID
    name: str
    quantity_sold: int
    net_sales_minor: int
    orders_count: int


class ItemsReport(ReportMeta):
    items: list[ItemLine]


def items_report(session: Session, scope: Scope) -> ItemsReport:
    qty = func.sum(OrderItemFact.quantity)
    net = func.sum(OrderItemFact.line_total_minor)
    rows = session.execute(
        select(
            OrderItemFact.menu_item_id,
            func.max(OrderItemFact.name),
            qty,
            net,
            func.count(func.distinct(OrderItemFact.order_id)),
        )
        .join(
            OrderFact,
            and_(
                OrderFact.tenant_id == OrderItemFact.tenant_id,
                OrderFact.order_id == OrderItemFact.order_id,
            ),
        )
        .where(
            OrderItemFact.tenant_id == scope.tenant_id,
            OrderItemFact.location_id == scope.location_id,
            *_orders_in_scope(scope),
            _counted_order(),
            _sold_item(),
        )
        .group_by(OrderItemFact.menu_item_id)
        .order_by(qty.desc(), net.desc(), func.max(OrderItemFact.name))
    ).all()
    return ItemsReport(
        **_meta(scope).model_dump(),
        items=[
            ItemLine(
                menu_item_id=mid,
                name=name,
                quantity_sold=int(q or 0),
                net_sales_minor=int(n or 0),
                orders_count=int(c),
            )
            for mid, name, q, n, c in rows
        ],
    )


# ---------------------------------------------------------------- service times
class Durations(BaseModel):
    count: int
    avg_seconds: int | None
    p50_seconds: int | None
    p90_seconds: int | None

    @classmethod
    def of(cls, s: DurationStats) -> Durations:
        return cls(
            count=s.count, avg_seconds=s.avg_seconds, p50_seconds=s.p50_seconds, p90_seconds=s.p90_seconds
        )


class ServiceTimesReport(ReportMeta):
    submitted_to_ready: Durations
    ready_to_served: Durations
    submitted_to_served: Durations
    table_session_duration: Durations


def service_times_report(session: Session, scope: Scope) -> ServiceTimesReport:
    rows = session.execute(
        select(OrderFact.submitted_at, OrderFact.ready_at, OrderFact.served_at).where(
            *_orders_in_scope(scope), _counted_order()
        )
    ).all()
    to_ready: list[float] = []
    to_served_from_ready: list[float] = []
    to_served: list[float] = []
    for sub, ready, served in rows:
        for bucket, value in (
            (to_ready, seconds_between(sub, ready)),
            (to_served_from_ready, seconds_between(ready, served)),
            (to_served, seconds_between(sub, served)),
        ):
            if value is not None:
                bucket.append(value)
    sessions = session.execute(
        select(TableSessionFact.opened_at, TableSessionFact.closed_at).where(
            TableSessionFact.tenant_id == scope.tenant_id,
            TableSessionFact.location_id == scope.location_id,
            TableSessionFact.business_date >= scope.start,
            TableSessionFact.business_date <= scope.end,
            TableSessionFact.opened_at.is_not(None),
            TableSessionFact.closed_at.is_not(None),
        )
    ).all()
    session_durations = [d for o, c in sessions if (d := seconds_between(o, c)) is not None]
    return ServiceTimesReport(
        **_meta(scope).model_dump(),
        submitted_to_ready=Durations.of(duration_stats(to_ready)),
        ready_to_served=Durations.of(duration_stats(to_served_from_ready)),
        submitted_to_served=Durations.of(duration_stats(to_served)),
        table_session_duration=Durations.of(duration_stats(session_durations)),
    )


# ---------------------------------------------------------------- payments
class MethodLine(BaseModel):
    method: str
    payments_count: int
    amount_minor: int
    tips_minor: int
    collected_minor: int


class PaymentsReport(ReportMeta):
    payments_count: int
    amount_minor: int
    tips_minor: int
    collected_minor: int
    refunds_count: int
    refunds_minor: int
    net_collected_minor: int
    failed_payments_count: int
    bills_settled_count: int
    bills_settled_total_minor: int
    by_method: list[MethodLine]


def payments_report(session: Session, scope: Scope) -> PaymentsReport:
    pay_scope = (
        PaymentFact.tenant_id == scope.tenant_id,
        PaymentFact.location_id == scope.location_id,
        PaymentFact.business_date >= scope.start,
        PaymentFact.business_date <= scope.end,
    )
    method_rows = session.execute(
        select(
            PaymentFact.method,
            func.count(),
            func.coalesce(func.sum(PaymentFact.amount_minor), 0),
            func.coalesce(func.sum(PaymentFact.tip_minor), 0),
        )
        .where(*pay_scope, PaymentFact.status == "SUCCEEDED", PaymentFact.currency == scope.currency)
        .group_by(PaymentFact.method)
        .order_by(PaymentFact.method)
    ).all()
    by_method = [
        MethodLine(
            method=m or "other",
            payments_count=int(c),
            amount_minor=int(a or 0),
            tips_minor=int(t or 0),
            collected_minor=int(a or 0) + int(t or 0),
        )
        for m, c, a, t in method_rows
    ]
    failed = session.execute(
        select(func.count()).where(*pay_scope, PaymentFact.status == "FAILED")
    ).scalar_one()
    refunds_count, refunds_minor = session.execute(
        select(func.count(), func.coalesce(func.sum(RefundFact.amount_minor), 0)).where(
            RefundFact.tenant_id == scope.tenant_id,
            RefundFact.location_id == scope.location_id,
            RefundFact.business_date >= scope.start,
            RefundFact.business_date <= scope.end,
            RefundFact.currency == scope.currency,
        )
    ).one()
    bills_count, bills_total = session.execute(
        select(func.count(), func.coalesce(func.sum(BillFact.total_minor), 0)).where(
            BillFact.tenant_id == scope.tenant_id,
            BillFact.location_id == scope.location_id,
            BillFact.business_date >= scope.start,
            BillFact.business_date <= scope.end,
            BillFact.currency == scope.currency,
        )
    ).one()
    amount = sum(m.amount_minor for m in by_method)
    tips = sum(m.tips_minor for m in by_method)
    collected = amount + tips
    return PaymentsReport(
        **_meta(scope).model_dump(),
        payments_count=sum(m.payments_count for m in by_method),
        amount_minor=amount,
        tips_minor=tips,
        collected_minor=collected,
        refunds_count=int(refunds_count),
        refunds_minor=int(refunds_minor),
        net_collected_minor=collected - int(refunds_minor),
        failed_payments_count=int(failed),
        bills_settled_count=int(bills_count),
        bills_settled_total_minor=int(bills_total),
        by_method=by_method,
    )
