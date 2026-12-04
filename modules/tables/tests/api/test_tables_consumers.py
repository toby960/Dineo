"""Lifecycle driven by other modules' contract events (emitted directly, then dispatched)."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session
from test_fixtures.plugin import TenantFixture

from contracts.events import (
    BillCreatedV1,
    BillSettledV1,
    OrderServedV1,
    OrderSubmittedV1,
    TaskCompletedV1,
)
from modules.tables.application.consumers import on_bill_settled
from modules.tables.public import assert_session_accepts_orders
from modules.tables.tests.support import get_table, open_session, publish_event
from shared_kernel.errors import Conflict
from shared_kernel.events import Actor, OutboxRecord, build_event

pytestmark = pytest.mark.integration
Dispatch = Callable[[], int]


def _submitted(s: dict[str, Any], order_id: uuid.UUID | None = None) -> OrderSubmittedV1:
    return OrderSubmittedV1(
        order_id=order_id or uuid.uuid4(),
        order_number="A1",
        table_session_id=s["session_id"],
        table_id=s["table"]["id"],
        table_label=s["table"]["label"],
        source="customer_qr",
        menu_version_id=uuid.uuid4(),
        currency="USD",
        subtotal_minor=1000,
        items=[],
        requires_acceptance=False,
    )


def _served(s: dict[str, Any]) -> OrderServedV1:
    return OrderServedV1(
        order_id=uuid.uuid4(), order_number="A1", table_session_id=s["session_id"], table_id=s["table"]["id"]
    )


def _bill_created(s: dict[str, Any], bill_id: uuid.UUID) -> BillCreatedV1:
    return BillCreatedV1(
        bill_id=bill_id,
        table_session_id=s["session_id"],
        table_id=s["table"]["id"],
        currency="USD",
        total_minor=1000,
    )


def _bill_settled(s: dict[str, Any], bill_id: uuid.UUID) -> BillSettledV1:
    return BillSettledV1(
        bill_id=bill_id,
        table_session_id=s["session_id"],
        table_id=s["table"]["id"],
        currency="USD",
        total_minor=1000,
        paid_minor=1000,
        tip_minor=0,
    )


def _task(s: dict[str, Any], kind: str, session_id: str | None = None) -> TaskCompletedV1:
    return TaskCompletedV1.model_validate(
        {
            "task_id": uuid.uuid4(),
            "kind": kind,
            "table_id": s["table"]["id"],
            "table_session_id": session_id or s["session_id"],
            "order_id": None,
            "completed_by": "staff:x",
        }
    )


def _count(db: Session, event_type: str, table_id: str) -> int:
    db.rollback()
    return int(
        db.execute(
            select(func.count())
            .select_from(OutboxRecord)
            .where(OutboxRecord.event_type == event_type, OutboxRecord.aggregate_id == uuid.UUID(table_id))
        ).scalar_one()
    )


def _status(client: TestClient, tenant: TenantFixture, s: dict[str, Any]) -> str:
    return str(get_table(client, tenant, s["table"]["id"])["status"])


def test_full_lifecycle_from_events(
    client: TestClient, tenant: TenantFixture, db: Session, dispatch: Dispatch
) -> None:
    s = open_session(client, tenant)
    tid = s["table"]["id"]
    publish_event(db, "order.submitted.v1", tenant, uuid.uuid4(), _submitted(s))
    dispatch()
    assert _status(client, tenant, s) == "ORDERING"

    # a second order re-enters ORDERING without a new transition
    publish_event(db, "order.submitted.v1", tenant, uuid.uuid4(), _submitted(s))
    dispatch()
    assert _status(client, tenant, s) == "ORDERING"
    assert _count(db, "table.status_changed.v1", tid) == 2  # SESSION_OPEN, ORDERING

    publish_event(db, "order.served.v1", tenant, uuid.uuid4(), _served(s))
    dispatch()
    assert _status(client, tenant, s) == "ACTIVE_DINING"
    # a late order.submitted (another round) does not move the table backwards
    publish_event(db, "order.submitted.v1", tenant, uuid.uuid4(), _submitted(s))
    dispatch()
    assert _status(client, tenant, s) == "ACTIVE_DINING"

    bill_id = uuid.uuid4()
    publish_event(db, "bill.created.v1", tenant, bill_id, _bill_created(s, bill_id))
    dispatch()
    assert _status(client, tenant, s) == "PAYMENT_PENDING"
    db.rollback()
    with pytest.raises(Conflict):
        assert_session_accepts_orders(db, tenant.tenant_id, uuid.UUID(s["session_id"]))
    db.rollback()
    # customers can still join (e.g. to pay) and see their session
    assert (
        client.get("/api/v1/customer/session", headers=s["headers"]).json()["table_status"]
        == "PAYMENT_PENDING"
    )

    publish_event(db, "bill.settled.v1", tenant, bill_id, _bill_settled(s, bill_id))
    dispatch()
    assert _status(client, tenant, s) == "PAID_AWAITING_CLEARANCE"  # NOT available
    assert _count(db, "table.payment_completed.v1", tid) == 1
    paid = db.execute(
        select(OutboxRecord).where(
            OutboxRecord.event_type == "table.payment_completed.v1",
            OutboxRecord.aggregate_id == uuid.UUID(tid),
        )
    ).scalar_one()
    assert paid.envelope["payload"]["table_label"] == s["table"]["label"]
    # a duplicate settlement (new event id, same fact) changes nothing
    publish_event(db, "bill.settled.v1", tenant, bill_id, _bill_settled(s, bill_id))
    dispatch()
    assert _status(client, tenant, s) == "PAID_AWAITING_CLEARANCE"
    assert _count(db, "table.payment_completed.v1", tid) == 1

    r = client.post(tenant.url(f"/tables/{tid}/vacate"), headers=tenant.admin.headers)
    assert r.json()["status"] == "VACATED"
    publish_event(db, "task.completed.v1", tenant, uuid.uuid4(), _task(s, "CLEAN_TABLE"))
    dispatch()
    assert _status(client, tenant, s) == "AVAILABLE"
    assert _count(db, "table.available.v1", tid) == 1
    # duplicate cleaning completion is a no-op
    publish_event(db, "task.completed.v1", tenant, uuid.uuid4(), _task(s, "CLEAN_TABLE"))
    dispatch()
    assert _count(db, "table.available.v1", tid) == 1


def test_duplicate_delivery_of_same_envelope_is_idempotent(
    client: TestClient, tenant: TenantFixture, db: Session
) -> None:
    s = open_session(client, tenant)
    bill_id = uuid.uuid4()
    envelope = build_event(
        "bill.settled.v1",
        tenant_id=tenant.tenant_id,
        location_id=tenant.location_id,
        aggregate_id=bill_id,
        payload=_bill_settled(s, bill_id),
        actor=Actor.system("test"),
    )
    on_bill_settled(db, envelope)
    db.commit()
    on_bill_settled(db, envelope)
    db.commit()
    assert _status(client, tenant, s) == "PAID_AWAITING_CLEARANCE"
    assert _count(db, "table.payment_completed.v1", s["table"]["id"]) == 1


def test_out_of_order_settlement_steps_through_payment_pending(
    client: TestClient, tenant: TenantFixture, db: Session, dispatch: Dispatch
) -> None:
    s = open_session(client, tenant)
    bill_id = uuid.uuid4()
    publish_event(db, "bill.settled.v1", tenant, bill_id, _bill_settled(s, bill_id))
    dispatch()
    assert _status(client, tenant, s) == "PAID_AWAITING_CLEARANCE"
    # the late bill.created does not move the table back
    publish_event(db, "bill.created.v1", tenant, bill_id, _bill_created(s, bill_id))
    dispatch()
    assert _status(client, tenant, s) == "PAID_AWAITING_CLEARANCE"
    # served-before-submitted also works
    s2 = open_session(client, tenant)
    publish_event(db, "order.served.v1", tenant, uuid.uuid4(), _served(s2))
    dispatch()
    assert _status(client, tenant, s2) == "ACTIVE_DINING"


def test_stale_session_and_other_tenant_events_are_ignored(
    client: TestClient, tenant: TenantFixture, other_tenant: TenantFixture, db: Session, dispatch: Dispatch
) -> None:
    s = open_session(client, tenant)
    stale = {**s, "session_id": str(uuid.uuid4())}
    publish_event(db, "order.submitted.v1", tenant, uuid.uuid4(), _submitted(stale))
    # same table id, but published under another tenant
    publish_event(db, "order.submitted.v1", other_tenant, uuid.uuid4(), _submitted(s))
    bill_id = uuid.uuid4()
    publish_event(db, "bill.settled.v1", tenant, bill_id, _bill_settled(stale, bill_id))
    dispatch()
    assert _status(client, tenant, s) == "SESSION_OPEN"

    # after vacating, a cleaning task for an OLD session is ignored
    client.post(tenant.url(f"/tables/{s['table']['id']}/vacate"), headers=tenant.admin.headers)
    publish_event(db, "task.completed.v1", tenant, uuid.uuid4(), _task(s, "CLEAN_TABLE", str(uuid.uuid4())))
    dispatch()
    assert _status(client, tenant, s) == "VACATED"


def test_cleaning_task_respects_auto_available_setting(
    client: TestClient, tenant: TenantFixture, db: Session, dispatch: Dispatch
) -> None:
    settings = client.get(tenant.url("/settings"), headers=tenant.admin.headers).json()["settings"]
    client.put(
        tenant.url("/settings"),
        headers=tenant.admin.headers,
        json={**settings, "auto_available_after_cleaning": False},
    )
    s = open_session(client, tenant)
    client.post(tenant.url(f"/tables/{s['table']['id']}/vacate"), headers=tenant.admin.headers)
    publish_event(db, "task.completed.v1", tenant, uuid.uuid4(), _task(s, "CLEAN_TABLE"))
    dispatch()
    assert _status(client, tenant, s) == "VACATED"  # staff confirms manually
    r = client.post(tenant.url(f"/tables/{s['table']['id']}/cleaning/complete"), headers=tenant.admin.headers)
    assert r.json()["status"] == "AVAILABLE"


def test_assist_task_completion_clears_flag(
    client: TestClient, tenant: TenantFixture, db: Session, dispatch: Dispatch
) -> None:
    s = open_session(client, tenant)
    client.post("/api/v1/customer/assistance", json={"reason": "help"}, headers=s["headers"])
    assert get_table(client, tenant, s["table"]["id"])["assistance_requested"] is True
    publish_event(db, "task.completed.v1", tenant, uuid.uuid4(), _task(s, "ASSIST_TABLE"))
    dispatch()
    assert get_table(client, tenant, s["table"]["id"])["assistance_requested"] is False
    assert _status(client, tenant, s) == "SESSION_OPEN"
