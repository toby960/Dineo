"""QA regressions (workstream C): hand-computed metrics across DST changes, nearest-rank
percentiles, mandatory location scoping, duplicate/out-of-order delivery, and range edges."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session
from test_fixtures.plugin import TenantFixture

from contracts.events import PaymentRefundedV1, PaymentSucceededV1, TableSessionClosedV1, TableSessionOpenedV1
from modules.analytics.tests.api.test_reports_api import Emitter, get, item, ready, served, submitted
from shared_kernel.clock import FixedClock, reset_clock, set_clock
from shared_kernel.events import Actor, emit

pytestmark = pytest.mark.integration

DISH = uuid.uuid4()


def at(y: int, mo: int, d: int, h: int, mi: int = 0) -> datetime:
    return datetime(y, mo, d, h, mi, tzinfo=UTC)


def _order(e: Emitter, when: datetime, amount: int) -> uuid.UUID:
    oid = uuid.uuid4()
    e(when, "order.submitted.v1", oid, submitted(oid, [item(DISH, "Dish", 1, amount)]))
    return oid


def test_business_days_across_both_dst_changes(
    client: TestClient, tenant: TenantFixture, db: Session, dispatch: Any
) -> None:
    """America/New_York. Spring forward 2026-03-08 07:00Z; fall back 2026-11-01 06:00Z."""
    e = Emitter(db, tenant)
    # spring: the 8th is a 23-hour business day (05:00Z .. 04:00Z next day)
    _order(e, at(2026, 3, 8, 4, 59), 100)  # 23:59 EST on the 7th
    _order(e, at(2026, 3, 8, 5, 0), 200)  # 00:00 EST on the 8th
    _order(e, at(2026, 3, 8, 7, 30), 400)  # 03:30 EDT on the 8th (02:xx never exists)
    _order(e, at(2026, 3, 9, 3, 59), 800)  # 23:59 EDT on the 8th
    _order(e, at(2026, 3, 9, 4, 0), 1600)  # 00:00 EDT on the 9th
    # fall: the 1st is a 25-hour business day (04:00Z .. 05:00Z next day)
    _order(e, at(2026, 11, 1, 3, 59), 10)  # 23:59 EDT on Oct 31
    _order(e, at(2026, 11, 1, 4, 0), 20)  # 00:00 EDT on the 1st
    _order(e, at(2026, 11, 1, 5, 30), 40)  # 01:30 EDT (first pass)
    _order(e, at(2026, 11, 1, 6, 30), 80)  # 01:30 EST (second pass), same business day
    _order(e, at(2026, 11, 2, 4, 59), 160)  # 23:59 EST on the 1st
    _order(e, at(2026, 11, 2, 5, 0), 320)  # 00:00 EST on the 2nd
    dispatch()

    spring = get(client, tenant, "sales", **{"from": "2026-03-07", "to": "2026-03-09"})
    assert [(d["business_date"], d["orders_count"], d["net_sales_minor"]) for d in spring["days"]] == [
        ("2026-03-07", 1, 100),
        ("2026-03-08", 3, 1400),
        ("2026-03-09", 1, 1600),
    ]
    fall = get(client, tenant, "sales", **{"from": "2026-10-31", "to": "2026-11-02"})
    assert [(d["business_date"], d["orders_count"], d["net_sales_minor"]) for d in fall["days"]] == [
        ("2026-10-31", 1, 10),
        ("2026-11-01", 4, 300),
        ("2026-11-02", 1, 320),
    ]
    assert fall["totals"]["orders_count"] == 6 and fall["totals"]["net_sales_minor"] == 630
    assert fall["totals"]["average_order_value_minor"] == 105  # 630 / 6
    one = get(client, tenant, "sales", **{"from": "2026-11-01", "to": "2026-11-01"})
    assert one["totals"]["average_order_value_minor"] == 75  # 300 / 4
    assert get(client, tenant, "items", **{"from": "2026-11-01", "to": "2026-11-01"})["items"] == [
        {
            "menu_item_id": str(DISH),
            "name": "Dish",
            "quantity_sold": 4,
            "net_sales_minor": 300,
            "orders_count": 4,
        }
    ]


def test_service_time_percentiles_hand_computed(
    client: TestClient, tenant: TenantFixture, db: Session, dispatch: Any
) -> None:
    e = Emitter(db, tenant)
    base = at(2026, 6, 10, 16)  # 12:00 EDT
    # submitted->ready: 60, 120, 180, 240, 600 s; ready->served: 30 s each; one never served
    for i, secs in enumerate((60, 120, 180, 240, 600)):
        oid = _order(e, base.replace(minute=i), 500)
        start = base.replace(minute=i)
        e(start.replace(second=0) + _s(secs), "order.ready.v1", oid, ready(oid))
        if i < 4:
            e(start + _s(secs + 30), "order.served.v1", oid, served(oid))
            e(start + _s(secs + 90), "order.served.v1", oid, served(oid))  # duplicate: first wins
    # table sessions: 45 min and 90 min; one still open
    for minutes in (45, 90, None):
        sid, tid = uuid.uuid4(), uuid.uuid4()
        e(
            base,
            "table.session_opened.v1",
            sid,
            TableSessionOpenedV1(table_id=tid, table_session_id=sid, table_label="T"),
        )
        if minutes:
            e(
                base + _s(minutes * 60),
                "table.session_closed.v1",
                sid,
                TableSessionClosedV1(table_id=tid, table_session_id=sid, reason="r"),
            )
    dispatch()
    body = get(client, tenant, "service-times", **{"from": "2026-06-10"})
    assert body["submitted_to_ready"] == {
        "count": 5,
        "avg_seconds": 240,
        "p50_seconds": 180,
        "p90_seconds": 600,
    }
    assert body["ready_to_served"] == {"count": 4, "avg_seconds": 30, "p50_seconds": 30, "p90_seconds": 30}
    # 90, 150, 210, 270 -> avg 180, p50 rank 2 -> 150, p90 rank 4 -> 270
    assert body["submitted_to_served"] == {
        "count": 4,
        "avg_seconds": 180,
        "p50_seconds": 150,
        "p90_seconds": 270,
    }
    assert body["table_session_duration"] == {
        "count": 2,
        "avg_seconds": 4050,
        "p50_seconds": 2700,
        "p90_seconds": 5400,
    }


def _s(seconds: int) -> Any:
    from datetime import timedelta

    return timedelta(seconds=seconds)


def test_reports_are_scoped_to_one_location(
    client: TestClient, tenant: TenantFixture, db: Session, dispatch: Any
) -> None:
    r = client.post("/api/v1/locations", headers=tenant.admin.headers, json={"name": "Second"})
    assert r.status_code == 201, r.text
    second = uuid.UUID(r.json()["id"])
    when = at(2026, 6, 11, 16)

    def emit_at(location_id: uuid.UUID, event_type: str, agg: uuid.UUID, payload: Any) -> None:
        set_clock(FixedClock(when))
        try:
            emit(
                db,
                event_type,
                tenant_id=tenant.tenant_id,
                location_id=location_id,
                aggregate_id=agg,
                payload=payload,
                actor=Actor.system(),
            )
            db.commit()
        finally:
            reset_clock()

    a, b = uuid.uuid4(), uuid.uuid4()
    emit_at(tenant.location_id, "order.submitted.v1", a, submitted(a, [item(DISH, "Dish", 1, 700)]))
    emit_at(second, "order.submitted.v1", b, submitted(b, [item(DISH, "Dish", 2, 900)]))
    pid = uuid.uuid4()
    emit_at(
        second,
        "payment.succeeded.v1",
        pid,
        PaymentSucceededV1(
            payment_id=pid,
            bill_id=uuid.uuid4(),
            table_session_id=uuid.uuid4(),
            amount_minor=1800,
            tip_minor=0,
            currency="USD",
            provider="fake",
            provider_reference="r",
            method="card",
        ),
    )
    emit_at(
        second,
        "payment.refunded.v1",
        pid,
        PaymentRefundedV1(
            payment_id=pid,
            refund_id=uuid.uuid4(),
            bill_id=uuid.uuid4(),
            table_session_id=uuid.uuid4(),
            amount_minor=100,
            currency="USD",
        ),
    )
    dispatch()
    first = get(client, tenant, "sales", **{"from": "2026-06-11"})
    assert (first["totals"]["orders_count"], first["totals"]["net_sales_minor"]) == (1, 700)
    pay = get(client, tenant, "payments", **{"from": "2026-06-11"})
    assert (pay["payments_count"], pay["refunds_minor"]) == (0, 0)
    r = client.get(
        f"/api/v1/locations/{second}/reports/sales",
        headers=tenant.admin.headers,
        params={"from": "2026-06-11"},
    )
    assert r.status_code == 200 and r.json()["totals"]["net_sales_minor"] == 1800
    r = client.get(
        f"/api/v1/locations/{second}/reports/payments",
        headers=tenant.admin.headers,
        params={"from": "2026-06-11"},
    )
    assert r.json()["net_collected_minor"] == 1700
    # staff scoped to the first location cannot read the second location's reports
    auditor = tenant.staff("auditor")
    assert client.get(tenant.url("/reports/sales"), headers=auditor.headers).status_code == 200
    r = client.get(f"/api/v1/locations/{second}/reports/sales", headers=auditor.headers)
    assert r.status_code == 404


@pytest.mark.parametrize(
    ("params", "status"),
    [
        ({"from": "2026-01-01", "to": "2027-01-01"}, 200),  # 366 days inclusive
        ({"from": "2026-01-01", "to": "2027-01-02"}, 422),
        ({"from": "2026-02-30"}, 422),
        ({"from": "yesterday"}, 422),
        ({"from": "2026-01-02", "to": "2026-01-01"}, 422),
        ({"from": "0001-01-01", "to": "0001-01-01"}, 200),
        ({"from": "9999-12-31", "to": "9999-12-31"}, 200),
    ],
)
def test_range_edges(client: TestClient, tenant: TenantFixture, params: dict[str, str], status: int) -> None:
    for report in ("sales", "items", "service-times", "payments"):
        r = client.get(tenant.url(f"/reports/{report}"), headers=tenant.admin.headers, params=params)
        assert r.status_code == status, (report, params, r.text)
        if status == 422:
            assert r.json()["error"]["code"] in ("VALIDATION_FAILED", "REPORT_RANGE_INVALID")


def test_empty_range_is_all_zero_not_null(client: TestClient, tenant: TenantFixture) -> None:
    s = get(client, tenant, "sales", **{"from": "2020-01-01", "to": "2020-01-03"})
    assert len(s["days"]) == 3 and all(
        d["orders_count"] == 0 and d["average_order_value_minor"] == 0 for d in s["days"]
    )
    p = get(client, tenant, "payments", **{"from": "2020-01-01"})
    assert p["collected_minor"] == 0 and p["by_method"] == [] and p["net_collected_minor"] == 0
    st = get(client, tenant, "service-times", **{"from": "2020-01-01"})
    assert st["submitted_to_ready"] == {
        "count": 0,
        "avg_seconds": None,
        "p50_seconds": None,
        "p90_seconds": None,
    }
    assert get(client, tenant, "items", **{"from": "2020-01-01"})["items"] == []
