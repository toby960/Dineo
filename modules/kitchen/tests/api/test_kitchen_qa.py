"""QA regressions (workstream C): station isolation, ready-twice, concurrent cross-station ready,
bump/recall races, cancellation during preparation, reconnect snapshot under duplicate and
out-of-order delivery, malformed input."""

from __future__ import annotations

import threading
import time
import uuid
from collections.abc import Callable
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session
from test_fixtures.plugin import TenantFixture

from contracts.events import OrderAcceptedV1, OrderCancelledV1, OrderRejectedV1, OrderServedV1
from modules.kitchen.application import services as svc
from modules.kitchen.application.consumers import on_order_cancelled, on_order_submitted
from modules.kitchen.tests.api.test_kitchen_api import (
    _emit,
    _events,
    _item,
    _order_tickets,
    _post,
    _snapshot,
    _station,
    _submit,
)

pytestmark = pytest.mark.integration


@pytest.fixture
def slow_order_lock(monkeypatch: pytest.MonkeyPatch) -> None:
    """Hold the per-order lock a little longer so concurrent requests really overlap
    (without it the requests are fast enough to run one after another)."""
    original = svc._lock_order

    def slow(*args: Any, **kwargs: Any) -> Any:
        row = original(*args, **kwargs)
        time.sleep(0.2)
        return row

    monkeypatch.setattr(svc, "_lock_order", slow)


def _by_station(client: TestClient, tenant: TenantFixture, order_id: uuid.UUID) -> dict[str, dict[str, Any]]:
    return {t["station_id"]: t for t in _order_tickets(client, tenant, order_id)}


def _concurrently(app: FastAPI, n: int, fn: Callable[[TestClient, int], int]) -> list[int]:
    barrier = threading.Barrier(n)
    codes: list[int] = []
    lock = threading.Lock()

    def run(i: int) -> None:
        c = TestClient(app)
        barrier.wait()
        code = fn(c, i)
        with lock:
            codes.append(code)

    threads = [threading.Thread(target=run, args=(i,)) for i in range(n)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)
    return codes


def test_station_action_never_touches_other_stations_or_orders(
    client: TestClient, tenant: TenantFixture, db: Session, dispatch: Any
) -> None:
    grill, bar = _station(client, tenant, "Grill"), _station(client, tenant, "Bar")
    combo = _item("Combo", [grill, bar])
    steak = _item("Steak", [grill])
    beer = _item("Beer", [bar])
    order_id, _ = _submit(db, tenant, [combo, steak, beer])
    other_order, _ = _submit(db, tenant, [_item("Other steak", [grill])])
    dispatch()
    t = _by_station(client, tenant, order_id)

    r = _post(client, tenant, f"/kitchen/tickets/{t[str(grill)]['id']}/ready")
    assert r.status_code == 200 and r.json()["status"] == "READY"
    after = _by_station(client, tenant, order_id)
    assert {i["name"]: i["status"] for i in after[str(bar)]["items"]} == {"Combo": "QUEUED", "Beer": "QUEUED"}
    assert after[str(bar)]["status"] == "QUEUED"
    assert all(i["status"] == "QUEUED" for i in _order_tickets(client, tenant, other_order)[0]["items"])
    # steak is complete; combo still waits for the bar
    ready = {e["order_item_id"] for e in _events(db, "order.item_ready.v1", order_id)}
    assert ready == {str(steak.order_item_id)}

    # a single line action on the bar affects only that line
    beer_line = next(i for i in after[str(bar)]["items"] if i["name"] == "Beer")
    r = _post(client, tenant, f"/kitchen/ticket-items/{beer_line['id']}/ready")
    assert {i["name"]: i["status"] for i in r.json()["items"]} == {"Combo": "QUEUED", "Beer": "READY"}
    assert r.json()["status"] == "IN_PROGRESS"


def test_ready_twice_emits_item_ready_once(
    client: TestClient, tenant: TenantFixture, db: Session, dispatch: Any
) -> None:
    soup = _item("Soup", [])
    order_id, _ = _submit(db, tenant, [soup])
    dispatch()
    ticket = _order_tickets(client, tenant, order_id)[0]
    line = ticket["items"][0]["id"]
    for path in (
        f"/kitchen/ticket-items/{line}/ready",
        f"/kitchen/ticket-items/{line}/ready",
        f"/kitchen/tickets/{ticket['id']}/ready",
        f"/kitchen/ticket-items/{line}/start",  # starting a ready line is a no-op
        f"/kitchen/tickets/{ticket['id']}/start",
    ):
        r = _post(client, tenant, path)
        assert r.status_code == 200 and r.json()["items"][0]["status"] == "READY", (path, r.text)
    assert len(_events(db, "order.item_ready.v1", order_id)) == 1
    assert len(_events(db, "order.item_preparation_started.v1", order_id)) == 1


def test_concurrent_ready_on_two_stations_emits_item_ready_exactly_once(
    app: FastAPI, client: TestClient, tenant: TenantFixture, db: Session, dispatch: Any, slow_order_lock: None
) -> None:
    grill, bar = _station(client, tenant, "Grill"), _station(client, tenant, "Bar")
    combo = _item("Combo", [grill, bar])
    order_id, _ = _submit(db, tenant, [combo])
    dispatch()
    tickets = [t["id"] for t in _order_tickets(client, tenant, order_id)]
    assert len(tickets) == 2
    codes = _concurrently(
        app,
        2,
        lambda c, i: (
            c.post(
                tenant.url(f"/kitchen/tickets/{tickets[i]}/ready"), headers=tenant.admin.headers
            ).status_code
        ),
    )
    assert codes == [200, 200]
    assert [e["order_item_id"] for e in _events(db, "order.item_ready.v1", order_id)] == [
        str(combo.order_item_id)
    ]
    assert len(_events(db, "order.item_preparation_started.v1", order_id)) == 1


def test_concurrent_bump_and_recall_settle_consistently(
    app: FastAPI, client: TestClient, tenant: TenantFixture, db: Session, dispatch: Any, slow_order_lock: None
) -> None:
    order_id, _ = _submit(db, tenant, [_item("Fries", [])])
    dispatch()
    tid = _order_tickets(client, tenant, order_id)[0]["id"]
    _post(client, tenant, f"/kitchen/tickets/{tid}/ready")
    codes = _concurrently(
        app,
        4,
        lambda c, i: (
            c.post(tenant.url(f"/kitchen/tickets/{tid}/bump"), headers=tenant.admin.headers).status_code
        ),
    )
    assert codes == [200] * 4
    recent = _order_tickets(client, tenant, order_id, view="recent")
    assert [t["status"] for t in recent] == ["BUMPED"] and _order_tickets(client, tenant, order_id) == []
    codes = _concurrently(
        app,
        4,
        lambda c, i: (
            c.post(tenant.url(f"/kitchen/tickets/{tid}/recall"), headers=tenant.admin.headers).status_code
        ),
    )
    assert codes == [200] * 4
    active = _order_tickets(client, tenant, order_id)
    assert [t["status"] for t in active] == ["READY"] and active[0]["recalled_at"]
    # mixed race: bump vs recall resolves to one of the two valid states, never an error
    codes = _concurrently(
        app,
        2,
        lambda c, i: (
            c.post(
                tenant.url(f"/kitchen/tickets/{tid}/{'bump' if i == 0 else 'recall'}"),
                headers=tenant.admin.headers,
            ).status_code
        ),
    )
    assert all(code in (200, 409) for code in codes)
    status = (
        _snapshot(client, tenant, view="active")["tickets"]
        + _snapshot(client, tenant, view="recent")["tickets"]
    )
    assert {t["status"] for t in status if t["id"] == tid} <= {"READY", "BUMPED"}
    assert len(_events(db, "order.item_ready.v1", order_id)) == 1


def test_cancel_and_reject_while_in_preparation(
    client: TestClient, tenant: TenantFixture, db: Session, dispatch: Any
) -> None:
    a, b = _item("Pasta", []), _item("Pizza", [])
    order_id, _ = _submit(db, tenant, [a, b])
    dispatch()
    ticket = _order_tickets(client, tenant, order_id)[0]
    _post(client, tenant, f"/kitchen/tickets/{ticket['id']}/start")
    _emit(
        db,
        tenant,
        "order.cancelled.v1",
        order_id,
        OrderCancelledV1(
            order_id=order_id,
            table_session_id=None,
            reason="guest left",
            order_item_ids=[a.order_item_id],
            whole_order=False,
        ),
    )
    dispatch()
    t = _order_tickets(client, tenant, order_id)[0]
    assert {i["name"]: i["status"] for i in t["items"]} == {"Pasta": "VOID", "Pizza": "PREPARING"}
    assert t["status"] == "IN_PROGRESS"
    void_line = next(i for i in t["items"] if i["name"] == "Pasta")
    r = _post(client, tenant, f"/kitchen/ticket-items/{void_line['id']}/ready")
    assert r.status_code == 409 and r.json()["error"]["code"] == "TICKET_ITEM_VOID"
    # finishing the remaining line completes the ticket; the cancelled item is never "ready"
    _post(client, tenant, f"/kitchen/tickets/{t['id']}/ready")
    assert [e["order_item_id"] for e in _events(db, "order.item_ready.v1", order_id)] == [
        str(b.order_item_id)
    ]

    # a rejected order in preparation is voided entirely and leaves the active view
    order2, _ = _submit(db, tenant, [_item("Salad", [])])
    dispatch()
    t2 = _order_tickets(client, tenant, order2)[0]
    _post(client, tenant, f"/kitchen/tickets/{t2['id']}/start")
    _emit(
        db,
        tenant,
        "order.rejected.v1",
        order2,
        OrderRejectedV1(order_id=order2, table_session_id=None, reason="x"),
    )
    dispatch()
    assert _order_tickets(client, tenant, order2) == []
    for action in ("start", "ready", "bump", "recall"):
        r = _post(client, tenant, f"/kitchen/tickets/{t2['id']}/{action}")
        assert r.status_code == 409 and r.json()["error"]["code"] == "TICKET_VOID", action
    assert _events(db, "order.item_ready.v1", order2) == []


def test_snapshot_converges_under_duplicate_and_out_of_order_delivery(
    client: TestClient, tenant: TenantFixture, db: Session, dispatch: Any
) -> None:
    """Reconnect contract: whatever order/duplication events arrive in, the snapshot is the same."""
    grill = _station(client, tenant, "Grill")
    a, b = _item("A", [grill]), _item("B", [])
    order_id = uuid.uuid4()
    # out of order: accepted, partial cancel and served before submitted
    _emit(
        db,
        tenant,
        "order.accepted.v1",
        order_id,
        OrderAcceptedV1(order_id=order_id, order_number="Z-9", table_session_id=None),
    )
    cancel_env = _emit(
        db,
        tenant,
        "order.cancelled.v1",
        order_id,
        OrderCancelledV1(
            order_id=order_id,
            table_session_id=None,
            reason="x",
            order_item_ids=[b.order_item_id],
            whole_order=False,
        ),
    )
    _, submit_env = _submit(db, tenant, [a, b], requires_acceptance=True, order_id=order_id)
    dispatch()
    first = _snapshot(client, tenant)
    # duplicates bypassing the dispatcher inbox (e.g. a replay tool) change nothing
    on_order_submitted(db, submit_env)
    on_order_cancelled(db, cancel_env)
    db.commit()
    second = _snapshot(client, tenant)
    strip = lambda s: [{k: v for k, v in t.items()} for t in s["tickets"]]  # noqa: E731
    assert strip(first) == strip(second)
    tickets = {t["station_id"]: t for t in first["tickets"] if t["order_id"] == str(order_id)}
    assert tickets[str(grill)]["status"] == "QUEUED"  # accepted earlier: visible
    assert [t for sid, t in tickets.items() if sid != str(grill)] == []  # B's only line is void
    _emit(
        db,
        tenant,
        "order.served.v1",
        order_id,
        OrderServedV1(order_id=order_id, order_number="Z-9", table_session_id=None, table_id=None),
    )
    dispatch()
    assert _order_tickets(client, tenant, order_id)[0]["served_at"]


@pytest.mark.parametrize(
    ("method", "path", "body", "code"),
    [
        ("POST", "/kitchen/stations", {"name": "Gr\x00ill"}, 422),
        ("POST", "/kitchen/stations", {"name": "x" * 101}, 422),
        ("POST", "/kitchen/stations", {"name": "ok", "sort": -1}, 422),
        ("POST", "/kitchen/stations", ["x"], 422),
        ("GET", "/kitchen/tickets?view=everything", None, 422),
        ("GET", "/kitchen/tickets?station_id=nope", None, 422),
        ("GET", f"/kitchen/tickets?station_id={uuid.uuid4()}", None, 404),
        ("POST", "/kitchen/tickets/not-a-uuid/ready", None, 422),
        ("POST", f"/kitchen/tickets/{uuid.uuid4()}/ready", None, 404),
        ("POST", f"/kitchen/ticket-items/{uuid.uuid4()}/start", None, 404),
    ],
)
def test_malformed_kitchen_requests(
    client: TestClient, tenant: TenantFixture, method: str, path: str, body: Any, code: int
) -> None:
    r = client.request(method, tenant.url(path), headers=tenant.admin.headers, json=body)
    assert r.status_code == code, r.text
    assert "error" in r.json()


def test_other_tenant_cannot_see_or_act_on_tickets(
    client: TestClient, tenant: TenantFixture, other_tenant: TenantFixture, db: Session, dispatch: Any
) -> None:
    order_id, _ = _submit(db, tenant, [_item("Wings", [])])
    dispatch()
    t = _order_tickets(client, tenant, order_id)[0]
    oh = other_tenant.admin.headers
    assert all(
        x["order_id"] != str(order_id)
        for x in client.get(other_tenant.url("/kitchen/tickets"), headers=oh).json()["tickets"]
    )
    for path in (f"/kitchen/tickets/{t['id']}/ready", f"/kitchen/ticket-items/{t['items'][0]['id']}/ready"):
        assert client.post(other_tenant.url(path), headers=oh).status_code == 404
    assert (
        client.get(
            tenant.url(f"/kitchen/tickets?station_id={t['station_id']}"), headers=tenant.admin.headers
        ).status_code
        == 200
    )
    r = client.get(other_tenant.url(f"/kitchen/tickets?station_id={t['station_id']}"), headers=oh)
    assert r.status_code == 404 and r.json()["error"]["code"] == "STATION_NOT_FOUND"
    assert _order_tickets(client, tenant, order_id)[0]["items"][0]["status"] == "QUEUED"


def test_concurrent_station_creation_with_same_name_is_409_not_500(
    app: FastAPI, client: TestClient, tenant: TenantFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    original = svc._name_taken

    def slow_check(*args: Any, **kwargs: Any) -> bool:
        taken = original(*args, **kwargs)
        time.sleep(0.3)  # every request passes the check before any of them inserts
        return taken

    monkeypatch.setattr(svc, "_name_taken", slow_check)
    client.get(tenant.url("/kitchen/stations"), headers=tenant.admin.headers)  # default exists
    codes = _concurrently(
        app,
        4,
        lambda c, i: (
            c.post(
                tenant.url("/kitchen/stations"), headers=tenant.admin.headers, json={"name": "Pastry"}
            ).status_code
        ),
    )
    assert sorted(codes) == [201, 409, 409, 409]
