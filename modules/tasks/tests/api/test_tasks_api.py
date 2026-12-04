from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session
from test_fixtures.plugin import TenantFixture

from contracts.events import (
    OrderReadyV1,
    OrderServedV1,
    TableAssistanceRequestedV1,
    TableAvailableV1,
    TablePaymentCompletedV1,
    TableVacatedV1,
    validate_payload,
)
from modules.tasks.application.consumers import on_order_ready
from shared_kernel.clock import FixedClock, reset_clock, set_clock
from shared_kernel.events import Actor, EventEnvelope, OutboxRecord, build_event, emit, publish

pytestmark = pytest.mark.integration


def _emit(
    db: Session, tenant: TenantFixture, event_type: str, aggregate_id: uuid.UUID, payload: BaseModel
) -> EventEnvelope:
    env = emit(
        db,
        event_type,
        tenant_id=tenant.tenant_id,
        location_id=tenant.location_id,
        aggregate_id=aggregate_id,
        payload=payload,
        actor=Actor.system("test"),
    )
    db.commit()
    return env


def _ready(
    db: Session, tenant: TenantFixture, order_id: uuid.UUID, session_id: uuid.UUID | None = None
) -> EventEnvelope:
    return _emit(
        db,
        tenant,
        "order.ready.v1",
        order_id,
        OrderReadyV1(
            order_id=order_id,
            order_number="A-7",
            table_session_id=session_id,
            table_id=uuid.uuid4(),
            table_label="T7",
        ),
    )


def _served(db: Session, tenant: TenantFixture, order_id: uuid.UUID) -> None:
    _emit(
        db,
        tenant,
        "order.served.v1",
        order_id,
        OrderServedV1(order_id=order_id, order_number="A-7", table_session_id=None, table_id=None),
    )


def _tasks(
    client: TestClient, tenant: TenantFixture, headers: dict[str, str] | None = None, **params: Any
) -> list[dict[str, Any]]:
    r = client.get(tenant.url("/tasks"), headers=headers or tenant.admin.headers, params=params)
    assert r.status_code == 200, r.text
    assert r.json()["server_time"]
    tasks: list[dict[str, Any]] = r.json()["tasks"]
    return tasks


def _outbox(db: Session, event_type: str, task_id: str) -> list[dict[str, Any]]:
    db.rollback()
    rows = db.execute(
        select(OutboxRecord).where(
            OutboxRecord.event_type == event_type, OutboxRecord.aggregate_id == uuid.UUID(task_id)
        )
    ).scalars()
    out = []
    for r in rows:
        validate_payload(event_type, r.envelope["payload"])
        out.append(r.envelope["payload"])
    return out


def _act(
    client: TestClient,
    tenant: TenantFixture,
    task_id: str,
    action: str,
    headers: dict[str, str],
    json: Any = None,
) -> Any:
    return client.post(tenant.url(f"/tasks/{task_id}/{action}"), headers=headers, json=json)


def test_serve_order_created_once_and_auto_completed(
    client: TestClient, tenant: TenantFixture, db: Session, dispatch: Any
) -> None:
    order_id = uuid.uuid4()
    env = _ready(db, tenant, order_id)
    _ready(db, tenant, order_id)  # second, distinct event for the same fact
    dispatch()
    on_order_ready(db, env)  # duplicate handler invocation
    db.commit()
    serve = [t for t in _tasks(client, tenant, kind="SERVE_ORDER") if t["order_id"] == str(order_id)]
    assert len(serve) == 1
    task = serve[0]
    assert task["status"] == "OPEN" and task["table_label"] == "T7" and "A-7" in task["title"]
    created = _outbox(db, "task.created.v1", task["id"])
    assert len(created) == 1 and created[0]["kind"] == "SERVE_ORDER"

    _served(db, tenant, order_id)
    dispatch()
    r = client.get(tenant.url(f"/tasks/{task['id']}"), headers=tenant.admin.headers)
    body = r.json()
    assert body["status"] == "COMPLETED" and body["completed_by"] == "system:order.served"
    assert [h["action"] for h in body["history"]] == ["created", "completed"]
    [done] = _outbox(db, "task.completed.v1", task["id"])
    assert done["completed_by"] == "system:order.served" and done["order_id"] == str(order_id)


def test_served_before_ready_creates_no_task(
    client: TestClient, tenant: TenantFixture, db: Session, dispatch: Any
) -> None:
    order_id = uuid.uuid4()
    _served(db, tenant, order_id)
    dispatch()
    _ready(db, tenant, order_id)
    dispatch()
    assert [t for t in _tasks(client, tenant, status="all") if t["order_id"] == str(order_id)] == []


def test_assistance_claim_start_complete(
    client: TestClient, tenant: TenantFixture, db: Session, dispatch: Any
) -> None:
    session_id, table_id = uuid.uuid4(), uuid.uuid4()
    payload = TableAssistanceRequestedV1(
        table_id=table_id, table_session_id=session_id, table_label="T3", reason="help"
    )
    _emit(db, tenant, "table.assistance_requested.v1", table_id, payload)
    _emit(db, tenant, "table.assistance_requested.v1", table_id, payload)  # repeated button press
    dispatch()
    server = tenant.staff("server")
    [task] = _tasks(client, tenant, server.headers, kind="ASSIST_TABLE")
    assert task["status"] == "OPEN" and task["assigned_to"] is None

    r = _act(client, tenant, task["id"], "claim", server.headers)
    assert (
        r.status_code == 200
        and r.json()["status"] == "ACKNOWLEDGED"
        and r.json()["assigned_to"] == str(server.user_id)
    )
    assert r.json()["completed_at"] is None  # assignment is not completion
    assert _act(client, tenant, task["id"], "claim", server.headers).status_code == 200  # idempotent
    assert [t["id"] for t in _tasks(client, tenant, server.headers, status="mine")] == [task["id"]]
    r = _act(client, tenant, task["id"], "start", server.headers)
    assert r.json()["status"] == "IN_PROGRESS" and r.json()["started_at"]
    r = _act(client, tenant, task["id"], "complete", server.headers)
    assert r.status_code == 200 and r.json()["status"] == "COMPLETED"
    assert _act(client, tenant, task["id"], "complete", server.headers).status_code == 200  # idempotent
    [done] = _outbox(db, "task.completed.v1", task["id"])
    assert done == {
        "task_id": task["id"],
        "kind": "ASSIST_TABLE",
        "table_id": str(table_id),
        "table_session_id": str(session_id),
        "order_id": None,
        "completed_by": f"staff:{server.user_id}",
    }
    # a new request after completion creates a new task
    _emit(db, tenant, "table.assistance_requested.v1", table_id, payload)
    dispatch()
    assert len(_tasks(client, tenant, kind="ASSIST_TABLE")) == 1


def test_table_clearance_and_cleaning_flow(
    client: TestClient, tenant: TenantFixture, db: Session, dispatch: Any
) -> None:
    table_id, session_id = uuid.uuid4(), uuid.uuid4()
    _ready(db, tenant, uuid.uuid4(), session_id)  # gives us a remembered table label
    _emit(
        db,
        tenant,
        "table.payment_completed.v1",
        table_id,
        TablePaymentCompletedV1(table_id=table_id, table_session_id=session_id, bill_id=uuid.uuid4()),
    )
    dispatch()
    [clear] = _tasks(client, tenant, kind="CLEAR_TABLE")
    assert clear["table_session_id"] == str(session_id)

    _emit(
        db,
        tenant,
        "table.vacated.v1",
        table_id,
        TableVacatedV1(table_id=table_id, table_session_id=session_id, table_label="T9"),
    )
    dispatch()
    r = client.get(tenant.url(f"/tasks/{clear['id']}"), headers=tenant.admin.headers)
    assert r.json()["status"] == "COMPLETED" and r.json()["completed_by"] == "system:table.vacated"
    [clean] = _tasks(client, tenant, kind="CLEAN_TABLE")
    assert clean["table_label"] == "T9" and clean["status"] == "OPEN"

    # late payment_completed for the vacated session does not resurrect a clear task
    _emit(
        db,
        tenant,
        "table.payment_completed.v1",
        table_id,
        TablePaymentCompletedV1(table_id=table_id, table_session_id=session_id, bill_id=uuid.uuid4()),
    )
    dispatch()
    assert _tasks(client, tenant, kind="CLEAR_TABLE") == []

    _emit(db, tenant, "table.available.v1", table_id, TableAvailableV1(table_id=table_id, table_label="T9"))
    dispatch()
    assert _tasks(client, tenant, kind="CLEAN_TABLE") == []
    [done] = _outbox(db, "task.completed.v1", clean["id"])
    assert done["kind"] == "CLEAN_TABLE" and done["completed_by"] == "system:table.available"


def test_late_vacated_after_available_creates_no_clean_task(
    client: TestClient, tenant: TenantFixture, db: Session, dispatch: Any
) -> None:
    table_id = uuid.uuid4()
    t0 = datetime(2026, 12, 4, 12, 0, tzinfo=UTC)
    set_clock(FixedClock(t0))
    late = build_event(
        "table.vacated.v1",
        tenant_id=tenant.tenant_id,
        location_id=tenant.location_id,
        aggregate_id=table_id,
        payload=TableVacatedV1(table_id=table_id, table_session_id=None, table_label="T2"),
        actor=Actor.system("test"),
    )
    set_clock(FixedClock(t0 + timedelta(minutes=5)))
    _emit(db, tenant, "table.available.v1", table_id, TableAvailableV1(table_id=table_id, table_label="T2"))
    dispatch()
    publish(db, late)
    db.commit()
    dispatch()
    reset_clock()
    assert [t for t in _tasks(client, tenant, status="all") if t["table_id"] == str(table_id)] == []


def test_claim_conflicts_release_reassign_and_history(
    client: TestClient, tenant: TenantFixture, db: Session, dispatch: Any
) -> None:
    _ready(db, tenant, uuid.uuid4())
    dispatch()
    [task] = _tasks(client, tenant)
    a, b = tenant.staff("server"), tenant.staff("cashier")

    assert _act(client, tenant, task["id"], "claim", a.headers).status_code == 200
    r = _act(client, tenant, task["id"], "claim", b.headers)
    assert r.status_code == 409 and r.json()["error"]["code"] == "TASK_ASSIGNED_TO_OTHER"
    assert _act(client, tenant, task["id"], "complete", b.headers).status_code == 409
    assert _act(client, tenant, task["id"], "release", b.headers).status_code == 409
    r = _act(client, tenant, task["id"], "release", a.headers)
    assert r.json()["status"] == "OPEN" and r.json()["assigned_to"] is None

    assert (
        _act(client, tenant, task["id"], "reassign", a.headers, {"user_id": str(b.user_id)}).status_code
        == 403
    )
    assert (
        _act(client, tenant, task["id"], "reassign", tenant.admin.headers, {"user_id": "nope"}).status_code
        == 422
    )
    r = _act(client, tenant, task["id"], "reassign", tenant.admin.headers, {"user_id": str(b.user_id)})
    assert r.status_code == 200 and r.json()["status"] == "OPEN" and r.json()["assigned_to"] == str(b.user_id)
    assert [t["id"] for t in _tasks(client, tenant, b.headers, status="mine")] == [task["id"]]
    assert _tasks(client, tenant, a.headers, status="mine") == []
    # manager can complete a task assigned to someone else
    r = _act(client, tenant, task["id"], "complete", tenant.admin.headers)
    assert r.json()["status"] == "COMPLETED"
    assert _act(client, tenant, task["id"], "start", b.headers).status_code == 409

    hist = client.get(tenant.url(f"/tasks/{task['id']}"), headers=a.headers).json()["history"]
    assert [h["action"] for h in hist] == ["created", "claimed", "released", "assigned", "completed"]
    assert hist[3]["assigned_to"] == str(b.user_id)


def test_manual_task_create_idempotent_cancel(client: TestClient, tenant: TenantFixture, db: Session) -> None:
    server = tenant.staff("server")
    body = {"title": "Restock napkins", "notes": "station 2"}
    r = client.post(
        tenant.url("/tasks"), headers={**server.headers, "Idempotency-Key": "k-12345678"}, json=body
    )
    assert r.status_code == 403
    r = client.post(tenant.url("/tasks"), headers=tenant.admin.headers, json=body)
    assert r.status_code == 422 and r.json()["error"]["code"] == "IDEMPOTENCY_KEY_REQUIRED"
    r = client.post(
        tenant.url("/tasks"),
        headers={**tenant.admin.headers, "Idempotency-Key": "k-12345678"},
        json={"title": ""},
    )
    assert r.status_code == 422
    h = {**tenant.admin.headers, "Idempotency-Key": "k-abcdefgh"}
    r1 = client.post(tenant.url("/tasks"), headers=h, json=body)
    r2 = client.post(tenant.url("/tasks"), headers=h, json=body)
    assert r1.status_code == r2.status_code == 201 and r1.json()["id"] == r2.json()["id"]
    assert r1.json()["kind"] == "OTHER"
    assert len(_outbox(db, "task.created.v1", r1.json()["id"])) == 1

    tid = r1.json()["id"]
    assert _act(client, tenant, tid, "cancel", server.headers, {"reason": "dup"}).status_code == 403
    assert _act(client, tenant, tid, "cancel", tenant.admin.headers, {}).status_code == 422
    r = _act(client, tenant, tid, "cancel", tenant.admin.headers, {"reason": "not needed"})
    assert r.json()["status"] == "CANCELLED"
    r = _act(client, tenant, tid, "complete", tenant.admin.headers)
    assert r.status_code == 409 and r.json()["error"]["code"] == "TASK_CLOSED"
    assert _outbox(db, "task.completed.v1", tid) == []


def test_auth_permissions_and_tenant_isolation(
    client: TestClient, tenant: TenantFixture, other_tenant: TenantFixture, db: Session, dispatch: Any
) -> None:
    _ready(db, tenant, uuid.uuid4())
    dispatch()
    [task] = _tasks(client, tenant)
    assert client.get(tenant.url("/tasks")).status_code == 401
    kitchen = tenant.staff("kitchen")  # no TASKS_OPERATE
    assert client.get(tenant.url("/tasks"), headers=kitchen.headers).status_code == 403
    assert _act(client, tenant, task["id"], "claim", kitchen.headers).status_code == 403
    assert client.get(tenant.url(f"/tasks/{uuid.uuid4()}"), headers=tenant.admin.headers).status_code == 404
    assert _act(client, tenant, str(uuid.uuid4()), "claim", tenant.admin.headers).status_code == 404
    assert (
        client.get(tenant.url("/tasks"), headers=tenant.admin.headers, params={"status": "bad"}).status_code
        == 422
    )

    assert client.get(tenant.url("/tasks"), headers=other_tenant.admin.headers).status_code == 404
    r = client.post(other_tenant.url(f"/tasks/{task['id']}/claim"), headers=other_tenant.admin.headers)
    assert r.status_code == 404
    assert (
        client.get(other_tenant.url(f"/tasks/{task['id']}"), headers=other_tenant.admin.headers).status_code
        == 404
    )
    assert _tasks(client, other_tenant, other_tenant.admin.headers, status="all") == []


def test_cancel_emits_task_cancelled_once(client: TestClient, tenant: TenantFixture, db: Session) -> None:
    h = {**tenant.admin.headers, "Idempotency-Key": f"k-{uuid.uuid4().hex[:10]}"}
    tid = client.post(tenant.url("/tasks"), headers=h, json={"title": "Wipe menus"}).json()["id"]
    _act(client, tenant, tid, "cancel", tenant.admin.headers, {"reason": "done already"})
    _act(client, tenant, tid, "cancel", tenant.admin.headers, {"reason": "again"})  # no-op
    events = _outbox(db, "task.cancelled.v1", tid)
    assert len(events) == 1 and events[0]["reason"] == "done already"


def test_reassign_requires_active_staff_at_location(
    client: TestClient, tenant: TenantFixture, other_tenant: TenantFixture
) -> None:
    h = {**tenant.admin.headers, "Idempotency-Key": f"k-{uuid.uuid4().hex[:10]}"}
    tid = client.post(tenant.url("/tasks"), headers=h, json={"title": "Check patio"}).json()["id"]
    outsider = other_tenant.staff("server")
    for user_id in (str(outsider.user_id), str(uuid.uuid4())):
        r = _act(client, tenant, tid, "reassign", tenant.admin.headers, {"user_id": user_id})
        assert r.status_code == 422 and r.json()["error"]["code"] == "INVALID_ASSIGNEE"
    insider = tenant.staff("server")
    r = _act(client, tenant, tid, "reassign", tenant.admin.headers, {"user_id": str(insider.user_id)})
    assert r.status_code == 200


def test_assistance_cleared_completes_assist_task(
    client: TestClient, tenant: TenantFixture, db: Session, dispatch: Any
) -> None:
    from contracts.events import TableAssistanceClearedV1, TableAssistanceRequestedV1

    table_id, sid = uuid.uuid4(), uuid.uuid4()
    _emit(
        db,
        tenant,
        "table.assistance_requested.v1",
        table_id,
        TableAssistanceRequestedV1(table_id=table_id, table_session_id=sid, table_label="9", reason="help"),
    )
    dispatch()
    assert [
        t["kind"] for t in _tasks(client, tenant, status="open") if t.get("table_id") == str(table_id)
    ] == ["ASSIST_TABLE"]
    _emit(
        db,
        tenant,
        "table.assistance_cleared.v1",
        table_id,
        TableAssistanceClearedV1(table_id=table_id, table_session_id=sid, cleared_by="staff:x"),
    )
    dispatch()
    assert [t for t in _tasks(client, tenant, status="open") if t.get("table_id") == str(table_id)] == []
