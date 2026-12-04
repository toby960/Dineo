"""Reports over a small synthetic day at a location in America/New_York (EST, UTC-5)."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

import pytest
from fastapi.testclient import TestClient
from pydantic import BaseModel
from sqlalchemy.orm import Session
from test_fixtures.plugin import TenantFixture

from contracts.events import (
    BillSettledV1,
    OrderCancelledV1,
    OrderItemV1,
    OrderReadyV1,
    OrderRejectedV1,
    OrderServedV1,
    OrderSubmittedV1,
    PaymentFailedV1,
    PaymentInitiatedV1,
    PaymentRefundedV1,
    PaymentSucceededV1,
    TableSessionClosedV1,
    TableSessionOpenedV1,
)
from shared_kernel.clock import FixedClock, reset_clock, set_clock
from shared_kernel.events import Actor, emit

pytestmark = pytest.mark.integration

BURGER, FRIES, SALAD, WATER = (uuid.uuid4() for _ in range(4))
DAY = "2026-11-20"
NEXT = "2026-11-21"


def utc(day: int, hour: int, minute: int = 0) -> datetime:
    return datetime(2026, 11, day, hour, minute, tzinfo=UTC)


class Emitter:
    def __init__(self, db: Session, t: TenantFixture) -> None:
        self.db, self.t = db, t

    def __call__(self, at: datetime, event_type: str, aggregate_id: uuid.UUID, payload: BaseModel) -> None:
        set_clock(FixedClock(at))
        try:
            emit(
                self.db,
                event_type,
                tenant_id=self.t.tenant_id,
                location_id=self.t.location_id,
                aggregate_id=aggregate_id,
                payload=payload,
                actor=Actor.system(),
            )
            self.db.commit()
        finally:
            reset_clock()


def item(
    menu_item_id: uuid.UUID, name: str, qty: int, unit: int, item_id: uuid.UUID | None = None
) -> OrderItemV1:
    return OrderItemV1(
        order_item_id=item_id or uuid.uuid4(),
        menu_item_id=menu_item_id,
        name=name,
        quantity=qty,
        unit_price_minor=unit,
        line_total_minor=qty * unit,
        modifiers=[],
        special_instructions=None,
        station_ids=[],
        tax_category="standard",
    )


def submitted(order_id: uuid.UUID, items: list[OrderItemV1], currency: str = "USD") -> OrderSubmittedV1:
    return OrderSubmittedV1(
        order_id=order_id,
        order_number="N1",
        table_session_id=uuid.uuid4(),
        table_id=uuid.uuid4(),
        table_label="4",
        source="customer_qr",
        menu_version_id=uuid.uuid4(),
        currency=currency,
        subtotal_minor=sum(i.line_total_minor for i in items),
        items=items,
        requires_acceptance=False,
    )


def ready(order_id: uuid.UUID) -> OrderReadyV1:
    return OrderReadyV1(
        order_id=order_id, order_number="N1", table_session_id=None, table_id=None, table_label=None
    )


def served(order_id: uuid.UUID) -> OrderServedV1:
    return OrderServedV1(order_id=order_id, order_number="N1", table_session_id=None, table_id=None)


def succeeded(pid: uuid.UUID, amount: int, tip: int, method: Any, bill_id: uuid.UUID) -> PaymentSucceededV1:
    return PaymentSucceededV1(
        payment_id=pid,
        bill_id=bill_id,
        table_session_id=uuid.uuid4(),
        amount_minor=amount,
        tip_minor=tip,
        currency="USD",
        provider="fake",
        provider_reference="ref",
        method=method,
    )


def seed_day(e: Emitter) -> None:
    # A: 18:00 local, 2x burger + fries = 2900; ready +10m, served +15m. Submitted twice (duplicate fact).
    a = uuid.uuid4()
    a_items = [item(BURGER, "Burger", 2, 1200), item(FRIES, "Fries", 1, 500)]
    e(utc(20, 23), "order.submitted.v1", a, submitted(a, a_items))
    e(utc(20, 23, 1), "order.submitted.v1", a, submitted(a, a_items))
    e(utc(20, 23, 10), "order.ready.v1", a, ready(a))
    e(utc(20, 23, 15), "order.served.v1", a, served(a))
    e(utc(20, 23, 20), "order.served.v1", a, served(a))  # duplicate: first wins

    # B: 23:30 local on the 20th (04:30Z on the 21st) -> business date 20th. Salad cancelled.
    b = uuid.uuid4()
    salad_id = uuid.uuid4()
    e(
        utc(21, 4, 30),
        "order.submitted.v1",
        b,
        submitted(b, [item(BURGER, "Burger", 1, 1200), item(SALAD, "Salad", 1, 800, salad_id)]),
    )
    e(
        utc(21, 4, 32),
        "order.cancelled.v1",
        b,
        OrderCancelledV1(
            order_id=b, table_session_id=None, reason="86", order_item_ids=[salad_id], whole_order=False
        ),
    )
    e(utc(21, 4, 35), "order.ready.v1", b, ready(b))
    e(utc(21, 4, 37), "order.served.v1", b, served(b))

    # C: whole order cancelled -> excluded from sales
    c = uuid.uuid4()
    c_items = [item(BURGER, "Burger", 1, 1200)]
    e(utc(20, 20), "order.submitted.v1", c, submitted(c, c_items))
    e(
        utc(20, 20, 2),
        "order.cancelled.v1",
        c,
        OrderCancelledV1(
            order_id=c,
            table_session_id=None,
            reason="guest left",
            order_item_ids=[c_items[0].order_item_id],
            whole_order=True,
        ),
    )

    # D: rejected
    d = uuid.uuid4()
    e(utc(20, 21), "order.submitted.v1", d, submitted(d, [item(FRIES, "Fries", 3, 500)]))
    e(
        utc(20, 21, 1),
        "order.rejected.v1",
        d,
        OrderRejectedV1(order_id=d, table_session_id=None, reason="closed"),
    )

    # E: 00:30 local on the 21st -> next business date
    o_e = uuid.uuid4()
    e(utc(21, 5, 30), "order.submitted.v1", o_e, submitted(o_e, [item(BURGER, "Burger", 1, 1200)]))

    # F: out of order (served, ready, then submitted). Submitted 14:00 local.
    f = uuid.uuid4()
    e(utc(20, 19, 8), "order.served.v1", f, served(f))
    e(utc(20, 19, 3), "order.ready.v1", f, ready(f))
    e(utc(20, 19), "order.submitted.v1", f, submitted(f, [item(WATER, "Water", 1, 300)]))

    # G: another currency is excluded from money metrics
    g = uuid.uuid4()
    e(utc(20, 22), "order.submitted.v1", g, submitted(g, [item(BURGER, "Burger", 1, 999)], currency="EUR"))

    # table session 17:00 -> 19:30 local, opened twice (duplicate)
    sid, tid = uuid.uuid4(), uuid.uuid4()
    e(
        utc(20, 22),
        "table.session_opened.v1",
        sid,
        TableSessionOpenedV1(table_id=tid, table_session_id=sid, table_label="4"),
    )
    e(
        utc(20, 22, 5),
        "table.session_opened.v1",
        sid,
        TableSessionOpenedV1(table_id=tid, table_session_id=sid, table_label="4"),
    )
    e(
        utc(21, 0, 30),
        "table.session_closed.v1",
        sid,
        TableSessionClosedV1(table_id=tid, table_session_id=sid, reason="vacated"),
    )

    # payments
    bill = uuid.uuid4()
    p1, p2, p3, p4 = (uuid.uuid4() for _ in range(4))
    e(utc(21, 1), "payment.succeeded.v1", p1, succeeded(p1, 2900, 500, "card", bill))
    e(utc(21, 1, 1), "payment.succeeded.v1", p1, succeeded(p1, 2900, 500, "card", bill))  # same payment_id
    e(
        utc(21, 0, 59),
        "payment.initiated.v1",
        p1,
        PaymentInitiatedV1(
            payment_id=p1,
            bill_id=bill,
            table_session_id=uuid.uuid4(),
            amount_minor=1,
            tip_minor=1,
            currency="USD",
            provider="fake",
        ),
    )  # late
    e(utc(21, 2), "payment.succeeded.v1", p2, succeeded(p2, 1500, 0, "cash", bill))
    e(
        utc(21, 1, 30),
        "payment.failed.v1",
        p3,
        PaymentFailedV1(payment_id=p3, bill_id=bill, table_session_id=uuid.uuid4(), reason="declined"),
    )
    e(utc(21, 6), "payment.succeeded.v1", p4, succeeded(p4, 999, 0, "card", bill))  # 01:00 local on 21st
    r1 = uuid.uuid4()
    refund = PaymentRefundedV1(
        payment_id=p1,
        refund_id=r1,
        bill_id=bill,
        table_session_id=uuid.uuid4(),
        amount_minor=1000,
        currency="USD",
    )
    e(utc(21, 3), "payment.refunded.v1", p1, refund)
    e(utc(21, 3, 1), "payment.refunded.v1", p1, refund)
    settled = BillSettledV1(
        bill_id=bill,
        table_session_id=sid,
        table_id=tid,
        currency="USD",
        total_minor=4400,
        paid_minor=4400,
        tip_minor=500,
    )
    e(utc(21, 2, 5), "bill.settled.v1", bill, settled)
    e(utc(21, 2, 6), "bill.settled.v1", bill, settled)


@pytest.fixture
def seeded(tenant: TenantFixture, db: Session, dispatch: Any) -> TenantFixture:
    seed_day(Emitter(db, tenant))
    dispatch()
    dispatch()
    return tenant


def get(client: TestClient, t: TenantFixture, path: str, **params: str) -> dict[str, Any]:
    r = client.get(t.url(f"/reports/{path}"), headers=t.admin.headers, params=params)
    assert r.status_code == 200, r.text
    return r.json()  # type: ignore[no-any-return]


def test_sales_report(client: TestClient, seeded: TenantFixture) -> None:
    body = get(client, seeded, "sales", **{"from": DAY, "to": DAY})
    assert body["timezone"] == "America/New_York" and body["currency"] == "USD"
    assert body["freshness"].startswith("near-real-time")
    assert body["totals"] == {
        "orders_count": 3,  # A, B, F
        "net_sales_minor": 4400,  # 2900 + 1200 (salad cancelled) + 300
        "items_sold": 5,
        "average_order_value_minor": 1467,
        "cancelled_orders_count": 1,
        "rejected_orders_count": 1,
        "cancelled_items_count": 1,
    }
    two = get(client, seeded, "sales", **{"from": DAY, "to": NEXT})
    assert [d["business_date"] for d in two["days"]] == [DAY, NEXT]
    assert two["days"][1]["orders_count"] == 1 and two["days"][1]["net_sales_minor"] == 1200
    assert two["totals"]["orders_count"] == 4 and two["totals"]["net_sales_minor"] == 5600
    assert two["totals"]["average_order_value_minor"] == 1400
    empty = get(client, seeded, "sales", **{"from": "2026-11-19", "to": "2026-11-19"})
    assert empty["totals"]["orders_count"] == 0 and empty["totals"]["average_order_value_minor"] == 0


def test_items_report(client: TestClient, seeded: TenantFixture) -> None:
    items = get(client, seeded, "items", **{"from": DAY, "to": DAY})["items"]
    assert [(i["name"], i["quantity_sold"], i["net_sales_minor"], i["orders_count"]) for i in items] == [
        ("Burger", 3, 3600, 2),
        ("Fries", 1, 500, 1),
        ("Water", 1, 300, 1),
    ]
    assert items[0]["menu_item_id"] == str(BURGER)


def test_service_times_report(client: TestClient, seeded: TenantFixture) -> None:
    body = get(client, seeded, "service-times", **{"from": DAY, "to": DAY})
    # submitted->ready: A 600, B 300, F 180
    assert body["submitted_to_ready"] == {
        "count": 3,
        "avg_seconds": 360,
        "p50_seconds": 300,
        "p90_seconds": 600,
    }
    # ready->served: A 300, B 120, F 300
    assert body["ready_to_served"] == {"count": 3, "avg_seconds": 240, "p50_seconds": 300, "p90_seconds": 300}
    # submitted->served: A 900, B 420, F 480
    assert body["submitted_to_served"] == {
        "count": 3,
        "avg_seconds": 600,
        "p50_seconds": 480,
        "p90_seconds": 900,
    }
    assert body["table_session_duration"] == {
        "count": 1,
        "avg_seconds": 9000,
        "p50_seconds": 9000,
        "p90_seconds": 9000,
    }


def test_payments_report(client: TestClient, seeded: TenantFixture) -> None:
    body = get(client, seeded, "payments", **{"from": DAY, "to": DAY})
    assert {k: body[k] for k in body if k.endswith(("_minor", "_count"))} == {
        "payments_count": 2,
        "amount_minor": 4400,
        "tips_minor": 500,
        "collected_minor": 4900,
        "refunds_count": 1,
        "refunds_minor": 1000,
        "net_collected_minor": 3900,
        "failed_payments_count": 1,
        "bills_settled_count": 1,
        "bills_settled_total_minor": 4400,
    }
    assert body["by_method"] == [
        {
            "method": "card",
            "payments_count": 1,
            "amount_minor": 2900,
            "tips_minor": 500,
            "collected_minor": 3400,
        },
        {
            "method": "cash",
            "payments_count": 1,
            "amount_minor": 1500,
            "tips_minor": 0,
            "collected_minor": 1500,
        },
    ]
    nxt = get(client, seeded, "payments", **{"from": NEXT, "to": NEXT})
    assert nxt["payments_count"] == 1 and nxt["amount_minor"] == 999


def test_redelivery_is_idempotent(client: TestClient, seeded: TenantFixture, dispatch: Any) -> None:
    before = get(client, seeded, "payments", **{"from": DAY, "to": DAY})
    dispatch()
    after = get(client, seeded, "payments", **{"from": DAY, "to": DAY})
    before.pop("generated_at"), after.pop("generated_at")
    assert before == after


def test_auth_permissions_isolation_and_validation(
    client: TestClient, seeded: TenantFixture, other_tenant: TenantFixture
) -> None:
    url = seeded.url("/reports/sales")
    assert client.get(url).status_code == 401
    assert client.get(url, headers=seeded.staff("kitchen").headers).status_code == 403
    assert client.get(url, headers=seeded.staff("server").headers).status_code == 403
    assert client.get(url, headers=seeded.staff("auditor").headers).status_code == 200
    for path in ("sales", "items", "service-times", "payments"):
        r = client.get(seeded.url(f"/reports/{path}"), headers=other_tenant.admin.headers)
        assert r.status_code == 404, path
    # the other tenant's own reports do not include this tenant's data
    theirs = get(client, other_tenant, "sales", **{"from": DAY, "to": DAY})
    assert theirs["totals"]["orders_count"] == 0
    assert get(client, other_tenant, "payments", **{"from": DAY, "to": DAY})["collected_minor"] == 0

    h = seeded.admin.headers
    assert client.get(url, headers=h, params={"from": NEXT, "to": DAY}).status_code == 422
    assert client.get(url, headers=h, params={"from": "2025-01-01", "to": "2026-12-31"}).status_code == 422
    bad = client.get(url, headers=h, params={"from": "not-a-date"})
    assert bad.status_code == 422 and bad.json()["error"]["code"] == "VALIDATION_FAILED"
    rng = client.get(url, headers=h, params={"from": NEXT, "to": DAY})
    assert rng.json()["error"]["code"] == "REPORT_RANGE_INVALID"
    assert client.get(f"/api/v1/locations/{uuid.uuid4()}/reports/sales", headers=h).status_code == 404


def test_default_range_is_today_in_location_timezone(
    client: TestClient, tenant: TenantFixture, db: Session
) -> None:
    from modules.analytics.application.reports import resolve_scope

    set_clock(FixedClock(datetime(2026, 11, 21, 4, 30, tzinfo=UTC)))  # 23:30 on the 20th in New York
    try:
        scope = resolve_scope(db, tenant.tenant_id, tenant.location_id, None, None)
    finally:
        reset_clock()
    assert str(scope.start) == DAY == str(scope.end)
    body = get(client, tenant, "sales")
    assert body["date_from"] == body["date_to"] and len(body["days"]) == 1


def test_one_sided_range(client: TestClient, seeded: TenantFixture) -> None:
    body = get(client, seeded, "sales", **{"from": NEXT})
    assert body["date_from"] == NEXT == body["date_to"]
