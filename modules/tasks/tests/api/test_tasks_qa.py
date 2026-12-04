"""QA regressions (workstream C): concurrency, closed/terminal actions, assignee checks,
malformed input and consumer idempotency."""

from __future__ import annotations

import threading
import time
import uuid
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session
from test_fixtures.plugin import TenantFixture

from contracts.events import OrderReadyV1, TablePaymentCompletedV1
from modules.tasks.application import services as svc
from modules.tasks.application.consumers import on_order_ready, on_payment_completed
from shared_kernel.events import Actor, OutboxRecord, build_event

pytestmark = pytest.mark.integration


@pytest.fixture
def slow_task_read(monkeypatch: pytest.MonkeyPatch) -> None:
    """Pause after loading the task so concurrent requests really overlap: without the row
    lock every request would see the task unclaimed and all of them would "win"."""
    original = svc.get_task

    def slow(*args: Any, **kwargs: Any) -> Any:
        task = original(*args, **kwargs)
        time.sleep(0.2)
        return task

    monkeypatch.setattr(svc, "get_task", slow)


def _manual_task(client: TestClient, tenant: TenantFixture, title: str = "Wipe menus") -> str:
    h = {**tenant.admin.headers, "Idempotency-Key": f"qa-{uuid.uuid4().hex}"}
    r = client.post(tenant.url("/tasks"), headers=h, json={"title": title})
    assert r.status_code == 201, r.text
    return str(r.json()["id"])


def test_two_staff_claiming_concurrently_have_exactly_one_winner(
    app: FastAPI, client: TestClient, tenant: TenantFixture, slow_task_read: None
) -> None:
    staff = [tenant.staff("server") for _ in range(6)]
    task_id = _manual_task(client, tenant)
    barrier = threading.Barrier(len(staff))
    results: list[tuple[uuid.UUID, int, str]] = []
    lock = threading.Lock()

    def claim(user: Any) -> None:
        c = TestClient(app)  # one client per thread: separate requests, separate DB sessions
        barrier.wait()
        r = c.post(tenant.url(f"/tasks/{task_id}/claim"), headers=user.headers)
        with lock:
            results.append((user.user_id, r.status_code, r.text))

    threads = [threading.Thread(target=claim, args=(u,)) for u in staff]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)

    winners = [r for r in results if r[1] == 200]
    losers = [r for r in results if r[1] != 200]
    assert len(results) == len(staff)
    assert len(winners) == 1, results
    assert all(code == 409 and "TASK_ASSIGNED_TO_OTHER" in body for _, code, body in losers), losers
    task = client.get(tenant.url(f"/tasks/{task_id}"), headers=tenant.admin.headers).json()
    assert task["assigned_to"] == str(winners[0][0]) and task["status"] == "ACKNOWLEDGED"
    assert [h["action"] for h in task["history"]] == ["created", "claimed"]


def test_concurrent_complete_emits_task_completed_once(
    app: FastAPI, client: TestClient, tenant: TenantFixture, db: Session, slow_task_read: None
) -> None:
    task_id = _manual_task(client, tenant)
    barrier = threading.Barrier(4)
    codes: list[int] = []

    def complete() -> None:
        c = TestClient(app)
        barrier.wait()
        codes.append(
            c.post(tenant.url(f"/tasks/{task_id}/complete"), headers=tenant.admin.headers).status_code
        )

    threads = [threading.Thread(target=complete) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)
    assert codes == [200] * 4  # idempotent for the same actor
    n = db.execute(
        select(func.count())
        .select_from(OutboxRecord)
        .where(
            OutboxRecord.event_type == "task.completed.v1", OutboxRecord.aggregate_id == uuid.UUID(task_id)
        )
    ).scalar_one()
    assert n == 1


def test_terminal_tasks_reject_further_actions(client: TestClient, tenant: TenantFixture) -> None:
    h = tenant.admin.headers
    done = _manual_task(client, tenant)
    assert client.post(tenant.url(f"/tasks/{done}/complete"), headers=h).status_code == 200
    for action in ("claim", "start", "release"):
        r = client.post(tenant.url(f"/tasks/{done}/{action}"), headers=h)
        assert r.status_code == 409 and r.json()["error"]["code"] == "TASK_CLOSED", (action, r.text)
    r = client.post(tenant.url(f"/tasks/{done}/cancel"), headers=h, json={"reason": "late"})
    assert r.status_code == 409 and r.json()["error"]["code"] == "TASK_CLOSED"

    cancelled = _manual_task(client, tenant)
    assert (
        client.post(tenant.url(f"/tasks/{cancelled}/cancel"), headers=h, json={"reason": "x"}).status_code
        == 200
    )
    r = client.post(tenant.url(f"/tasks/{cancelled}/complete"), headers=h)
    assert r.status_code == 409 and r.json()["error"]["code"] == "TASK_CLOSED"


def test_reassign_to_deactivated_user_is_rejected(client: TestClient, tenant: TenantFixture) -> None:
    task_id = _manual_task(client, tenant)
    gone = tenant.staff("server")
    r = client.patch(
        f"/api/v1/users/{gone.user_id}", headers=tenant.admin.headers, json={"status": "deactivated"}
    )
    assert r.status_code == 200, r.text
    r = client.post(
        tenant.url(f"/tasks/{task_id}/reassign"),
        headers=tenant.admin.headers,
        json={"user_id": str(gone.user_id)},
    )
    assert r.status_code == 422 and r.json()["error"]["code"] == "INVALID_ASSIGNEE"


def test_assignee_only_and_manager_override(client: TestClient, tenant: TenantFixture) -> None:
    a, b = tenant.staff("server"), tenant.staff("server")
    task_id = _manual_task(client, tenant)
    assert client.post(tenant.url(f"/tasks/{task_id}/claim"), headers=a.headers).status_code == 200
    for action in ("start", "complete", "release"):
        r = client.post(tenant.url(f"/tasks/{task_id}/{action}"), headers=b.headers)
        assert r.status_code == 409 and r.json()["error"]["code"] == "TASK_ASSIGNED_TO_OTHER"
    # assignment never implies completion
    assert client.get(tenant.url(f"/tasks/{task_id}"), headers=a.headers).json()["completed_at"] is None
    r = client.post(tenant.url(f"/tasks/{task_id}/complete"), headers=tenant.admin.headers)
    assert r.status_code == 200 and r.json()["completed_by"] == f"staff:{tenant.admin.user_id}"


@pytest.mark.parametrize(
    ("path", "body"),
    [
        ("", {"title": "a\x00b"}),
        ("", {"title": "ok", "notes": "\x00"}),
        ("", {"title": "ok", "table_label": "\x00"}),
        ("", {"title": "x" * 201}),
        ("", {"title": "ok", "unknown": 1}),
        ("", {"title": "ok", "table_id": "not-a-uuid"}),
        ("", ["not", "an", "object"]),
    ],
)
def test_malformed_create_is_422_never_500(
    client: TestClient, tenant: TenantFixture, path: str, body: Any
) -> None:
    h = {**tenant.admin.headers, "Idempotency-Key": f"qa-{uuid.uuid4().hex}"}
    r = client.post(tenant.url(f"/tasks{path}"), headers=h, json=body)
    assert r.status_code == 422, r.text
    assert r.json()["error"]["code"] == "VALIDATION_FAILED"


def test_malformed_cancel_reason_and_ids(client: TestClient, tenant: TenantFixture) -> None:
    task_id = _manual_task(client, tenant)
    h = tenant.admin.headers
    r = client.post(tenant.url(f"/tasks/{task_id}/cancel"), headers=h, json={"reason": "a\x00b"})
    assert r.status_code == 422
    assert client.post(tenant.url("/tasks/not-a-uuid/claim"), headers=h).status_code == 422
    assert client.get(tenant.url("/tasks?status=bogus"), headers=h).status_code == 422
    assert client.get(tenant.url("/tasks?kind=NOPE"), headers=h).status_code == 422


def test_consumers_are_idempotent_on_direct_redelivery(
    client: TestClient, tenant: TenantFixture, db: Session
) -> None:
    """Bypass the dispatcher inbox: the same fact delivered twice still yields one task."""
    order_id, table_id, sid = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    ready = build_event(
        "order.ready.v1",
        tenant_id=tenant.tenant_id,
        location_id=tenant.location_id,
        aggregate_id=order_id,
        payload=OrderReadyV1(
            order_id=order_id, order_number="Q-1", table_session_id=sid, table_id=table_id, table_label="Q1"
        ),
        actor=Actor.system("test"),
    )
    paid = build_event(
        "table.payment_completed.v1",
        tenant_id=tenant.tenant_id,
        location_id=tenant.location_id,
        aggregate_id=table_id,
        payload=TablePaymentCompletedV1(table_id=table_id, table_session_id=sid, bill_id=uuid.uuid4()),
        actor=Actor.system("test"),
    )
    for _ in range(2):
        on_order_ready(db, ready)
        on_payment_completed(db, paid)
        db.commit()
    tasks = client.get(tenant.url("/tasks?status=all"), headers=tenant.admin.headers).json()["tasks"]
    mine = [t["kind"] for t in tasks if t["table_id"] == str(table_id)]
    assert sorted(mine) == ["CLEAR_TABLE", "SERVE_ORDER"]
