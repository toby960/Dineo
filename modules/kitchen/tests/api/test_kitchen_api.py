from __future__ import annotations

import uuid
from typing import Any

import pytest
from fastapi.testclient import TestClient
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session
from test_fixtures.plugin import TenantFixture

from contracts.events import (
    OrderAcceptedV1,
    OrderCancelledV1,
    OrderItemV1,
    OrderRejectedV1,
    OrderServedV1,
    OrderSubmittedV1,
    validate_payload,
)
from modules.kitchen.application.consumers import on_order_submitted
from shared_kernel.events import Actor, EventEnvelope, OutboxRecord, emit

pytestmark = pytest.mark.integration


# ------------------------------------------------------------------ helpers
def _emit(
    db: Session, tenant: TenantFixture, event_type: str, order_id: uuid.UUID, payload: BaseModel
) -> EventEnvelope:
    env = emit(
        db,
        event_type,
        tenant_id=tenant.tenant_id,
        location_id=tenant.location_id,
        aggregate_id=order_id,
        payload=payload,
        actor=Actor.system("ordering"),
    )
    db.commit()
    return env


def _item(name: str, stations: list[uuid.UUID], instructions: str | None = None) -> OrderItemV1:
    return OrderItemV1(
        order_item_id=uuid.uuid4(),
        menu_item_id=uuid.uuid4(),
        name=name,
        quantity=1,
        unit_price_minor=1000,
        line_total_minor=1000,
        modifiers=[],
        special_instructions=instructions,
        station_ids=stations,
        tax_category="standard",
    )


def _submit(
    db: Session,
    tenant: TenantFixture,
    items: list[OrderItemV1],
    *,
    requires_acceptance: bool = False,
    order_id: uuid.UUID | None = None,
) -> tuple[uuid.UUID, EventEnvelope]:
    order_id = order_id or uuid.uuid4()
    env = _emit(
        db,
        tenant,
        "order.submitted.v1",
        order_id,
        OrderSubmittedV1(
            order_id=order_id,
            order_number="A-001",
            table_session_id=uuid.uuid4(),
            table_id=uuid.uuid4(),
            table_label="T1",
            source="customer_qr",
            menu_version_id=uuid.uuid4(),
            currency="USD",
            subtotal_minor=1000 * len(items),
            items=items,
            requires_acceptance=requires_acceptance,
        ),
    )
    return order_id, env


def _station(client: TestClient, tenant: TenantFixture, name: str) -> uuid.UUID:
    r = client.post(tenant.url("/kitchen/stations"), headers=tenant.admin.headers, json={"name": name})
    assert r.status_code == 201, r.text
    return uuid.UUID(r.json()["id"])


def _snapshot(client: TestClient, tenant: TenantFixture, **params: Any) -> dict[str, Any]:
    r = client.get(tenant.url("/kitchen/tickets"), headers=tenant.admin.headers, params=params)
    assert r.status_code == 200, r.text
    body: dict[str, Any] = r.json()
    return body


def _order_tickets(
    client: TestClient, tenant: TenantFixture, order_id: uuid.UUID, view: str = "active"
) -> list[dict[str, Any]]:
    return [t for t in _snapshot(client, tenant, view=view)["tickets"] if t["order_id"] == str(order_id)]


def _events(db: Session, event_type: str, order_id: uuid.UUID) -> list[dict[str, Any]]:
    db.rollback()
    rows = db.execute(
        select(OutboxRecord)
        .where(OutboxRecord.event_type == event_type, OutboxRecord.aggregate_id == order_id)
        .order_by(OutboxRecord.seq)
    ).scalars()
    out = []
    for r in rows:
        validate_payload(event_type, r.envelope["payload"])
        out.append(r.envelope["payload"])
    return out


def _post(client: TestClient, tenant: TenantFixture, path: str, headers: dict[str, str] | None = None) -> Any:
    return client.post(tenant.url(path), headers=headers or tenant.admin.headers)


# ------------------------------------------------------------------ stations
def test_stations_default_create_update_and_permissions(client: TestClient, tenant: TenantFixture) -> None:
    r = client.get(tenant.url("/kitchen/stations"), headers=tenant.admin.headers)
    assert r.status_code == 200
    stations = r.json()["stations"]
    assert [(s["name"], s["is_default"]) for s in stations] == [("Kitchen", True)]
    default_id = stations[0]["id"]

    grill = _station(client, tenant, "Grill")
    dup = client.post(tenant.url("/kitchen/stations"), headers=tenant.admin.headers, json={"name": "Grill"})
    assert dup.status_code == 409 and dup.json()["error"]["code"] == "STATION_NAME_TAKEN"
    bad = client.post(tenant.url("/kitchen/stations"), headers=tenant.admin.headers, json={"name": ""})
    assert bad.status_code == 422
    extra = client.post(
        tenant.url("/kitchen/stations"), headers=tenant.admin.headers, json={"name": "X", "evil": 1}
    )
    assert extra.status_code == 422

    # move default to Grill; old default can then be deactivated, Grill cannot
    r = client.patch(
        tenant.url(f"/kitchen/stations/{grill}"), headers=tenant.admin.headers, json={"is_default": True}
    )
    assert r.status_code == 200 and r.json()["is_default"] is True
    r = client.patch(
        tenant.url(f"/kitchen/stations/{grill}"), headers=tenant.admin.headers, json={"is_active": False}
    )
    assert r.status_code == 409 and r.json()["error"]["code"] == "DEFAULT_STATION_REQUIRED"
    r = client.patch(
        tenant.url(f"/kitchen/stations/{default_id}"), headers=tenant.admin.headers, json={"is_active": False}
    )
    assert r.status_code == 200 and r.json()["is_default"] is False and r.json()["is_active"] is False
    missing = client.patch(
        tenant.url(f"/kitchen/stations/{uuid.uuid4()}"), headers=tenant.admin.headers, json={"sort": 1}
    )
    assert missing.status_code == 404

    kitchen = tenant.staff("kitchen")
    assert client.get(tenant.url("/kitchen/stations"), headers=kitchen.headers).status_code == 200
    r = client.post(tenant.url("/kitchen/stations"), headers=kitchen.headers, json={"name": "Bar"})
    assert r.status_code == 403
    assert client.get(tenant.url("/kitchen/stations")).status_code == 401


def test_station_wrong_tenant_is_404(
    client: TestClient, tenant: TenantFixture, other_tenant: TenantFixture
) -> None:
    grill = _station(client, tenant, "Grill")
    r = client.patch(
        other_tenant.url(f"/kitchen/stations/{grill}"), headers=other_tenant.admin.headers, json={"sort": 3}
    )
    assert r.status_code == 404
    r = client.get(tenant.url("/kitchen/stations"), headers=other_tenant.admin.headers)
    assert r.status_code == 404


# ------------------------------------------------------------------ routing & projection
def test_multi_station_routing_snapshot_and_sanitising(
    client: TestClient, tenant: TenantFixture, db: Session, dispatch: Any
) -> None:
    grill = _station(client, tenant, "Grill")
    bar = _station(client, tenant, "Bar")
    burger = _item("Burger", [grill], "no onions\x07\x1b please\n" + "x" * 400)
    combo = _item("Combo", [grill, bar])
    soup = _item("Soup", [])
    mystery = _item("Mystery", [uuid.uuid4()])
    order_id, _ = _submit(db, tenant, [burger, combo, soup, mystery])
    dispatch()

    snap = _snapshot(client, tenant)
    assert snap["server_time"] and snap["view"] == "active"
    tickets = {t["station_id"]: t for t in snap["tickets"] if t["order_id"] == str(order_id)}
    assert set(tickets) - {str(grill), str(bar)}  # default station got the rest
    assert [i["name"] for i in tickets[str(grill)]["items"]] == ["Burger", "Combo"]
    assert [i["name"] for i in tickets[str(bar)]["items"]] == ["Combo"]
    default_ticket = next(t for sid, t in tickets.items() if sid not in (str(grill), str(bar)))
    assert [i["name"] for i in default_ticket["items"]] == ["Soup", "Mystery"]
    for t in tickets.values():
        assert t["status"] == "QUEUED" and t["queued_at"] and t["table_label"] == "T1"
    instr = tickets[str(grill)]["items"][0]["special_instructions"]
    assert "\x07" not in instr and "\x1b" not in instr and "\n" not in instr and len(instr) <= 200

    only_bar = _snapshot(client, tenant, station_id=str(bar))
    assert {t["station_id"] for t in only_bar["tickets"]} == {str(bar)}
    r = client.get(
        tenant.url("/kitchen/tickets"), headers=tenant.admin.headers, params={"station_id": str(uuid.uuid4())}
    )
    assert r.status_code == 404
    r = client.get(tenant.url("/kitchen/tickets"), headers=tenant.admin.headers, params={"view": "bogus"})
    assert r.status_code == 422


def test_duplicate_submitted_delivery_creates_no_duplicates(
    client: TestClient, tenant: TenantFixture, db: Session, dispatch: Any
) -> None:
    items = [_item("Fries", [])]
    order_id, env = _submit(db, tenant, items)
    dispatch()
    # same order submitted again by a different event (e.g. producer retry)
    _submit(db, tenant, items, order_id=order_id)
    dispatch()
    # and the same envelope handled twice by the handler directly
    on_order_submitted(db, env)
    on_order_submitted(db, env)
    db.commit()
    tickets = _order_tickets(client, tenant, order_id)
    assert len(tickets) == 1 and len(tickets[0]["items"]) == 1


def test_acceptance_gating_and_rejection(
    client: TestClient, tenant: TenantFixture, db: Session, dispatch: Any
) -> None:
    order_id, _ = _submit(db, tenant, [_item("Steak", [])], requires_acceptance=True)
    dispatch()
    assert _order_tickets(client, tenant, order_id) == []
    # actions on a hidden ticket are refused
    from modules.kitchen.infrastructure.models import TicketModel

    ticket_id = db.execute(select(TicketModel.id).where(TicketModel.order_id == order_id)).scalar_one()
    r = _post(client, tenant, f"/kitchen/tickets/{ticket_id}/start")
    assert r.status_code == 409 and r.json()["error"]["code"] == "TICKET_NOT_ACCEPTED"

    _emit(
        db,
        tenant,
        "order.accepted.v1",
        order_id,
        OrderAcceptedV1(order_id=order_id, order_number="A-001", table_session_id=None),
    )
    dispatch()
    [t] = _order_tickets(client, tenant, order_id)
    assert t["status"] == "QUEUED" and t["accepted_at"] and t["queued_at"]

    rejected_id, _ = _submit(db, tenant, [_item("Fish", [])], requires_acceptance=True)
    _emit(
        db,
        tenant,
        "order.rejected.v1",
        rejected_id,
        OrderRejectedV1(order_id=rejected_id, table_session_id=None, reason="86"),
    )
    dispatch()
    assert _order_tickets(client, tenant, rejected_id) == []
    db.rollback()
    status = db.execute(select(TicketModel.status).where(TicketModel.order_id == rejected_id)).scalar_one()
    assert status == "VOID"


def test_out_of_order_accept_and_cancel_before_submit(
    client: TestClient, tenant: TenantFixture, db: Session, dispatch: Any
) -> None:
    early_accept = uuid.uuid4()
    _emit(
        db,
        tenant,
        "order.accepted.v1",
        early_accept,
        OrderAcceptedV1(order_id=early_accept, order_number="A-9", table_session_id=None),
    )
    dispatch()
    _submit(db, tenant, [_item("Pasta", [])], requires_acceptance=True, order_id=early_accept)
    dispatch()
    [t] = _order_tickets(client, tenant, early_accept)
    assert t["status"] == "QUEUED"

    early_cancel = uuid.uuid4()
    _emit(
        db,
        tenant,
        "order.cancelled.v1",
        early_cancel,
        OrderCancelledV1(
            order_id=early_cancel, table_session_id=None, reason="x", order_item_ids=[], whole_order=True
        ),
    )
    dispatch()
    _submit(db, tenant, [_item("Salad", [])], order_id=early_cancel)
    dispatch()
    assert _order_tickets(client, tenant, early_cancel) == []
    assert [t["status"] for t in _order_tickets(client, tenant, early_cancel, "recent")] == ["VOID"]


def test_partial_cancel_voids_lines_and_empty_ticket(
    client: TestClient, tenant: TenantFixture, db: Session, dispatch: Any
) -> None:
    grill = _station(client, tenant, "Grill")
    burger, soup = _item("Burger", [grill]), _item("Soup", [])
    order_id, _ = _submit(db, tenant, [burger, soup])
    dispatch()
    _emit(
        db,
        tenant,
        "order.cancelled.v1",
        order_id,
        OrderCancelledV1(
            order_id=order_id,
            table_session_id=None,
            reason="guest",
            order_item_ids=[soup.order_item_id],
            whole_order=False,
        ),
    )
    dispatch()
    tickets = _order_tickets(client, tenant, order_id)
    assert [t["station_id"] for t in tickets] == [str(grill)]
    voided = _order_tickets(client, tenant, order_id, "recent")
    assert len(voided) == 1 and voided[0]["status"] == "VOID" and voided[0]["items"][0]["status"] == "VOID"
    # cancelled line cannot be actioned
    r = _post(client, tenant, f"/kitchen/ticket-items/{voided[0]['items'][0]['id']}/ready")
    assert r.status_code == 409


# ------------------------------------------------------------------ actions & events
def test_item_ready_only_when_ready_on_every_station(
    client: TestClient, tenant: TenantFixture, db: Session, dispatch: Any
) -> None:
    grill = _station(client, tenant, "Grill")
    bar = _station(client, tenant, "Bar")
    burger, combo = _item("Burger", [grill]), _item("Combo", [grill, bar])
    order_id, _ = _submit(db, tenant, [burger, combo])
    dispatch()
    tickets = {t["station_id"]: t for t in _order_tickets(client, tenant, order_id)}
    g, b = tickets[str(grill)], tickets[str(bar)]
    cook = tenant.staff("kitchen")

    r = _post(client, tenant, f"/kitchen/tickets/{g['id']}/start", cook.headers)
    assert r.status_code == 200 and r.json()["status"] == "IN_PROGRESS" and r.json()["started_at"]
    assert {e["order_item_id"] for e in _events(db, "order.item_preparation_started.v1", order_id)} == {
        str(burger.order_item_id),
        str(combo.order_item_id),
    }
    # other station untouched
    bar_now = next(t for t in _order_tickets(client, tenant, order_id) if t["id"] == b["id"])
    assert bar_now["status"] == "QUEUED" and bar_now["items"][0]["status"] == "QUEUED"

    # starting Combo on the bar is not a *first* start: no new event; repeat start is a no-op
    assert (
        _post(client, tenant, f"/kitchen/ticket-items/{b['items'][0]['id']}/start", cook.headers).status_code
        == 200
    )
    assert _post(client, tenant, f"/kitchen/tickets/{g['id']}/start", cook.headers).status_code == 200
    assert len(_events(db, "order.item_preparation_started.v1", order_id)) == 2

    r = _post(client, tenant, f"/kitchen/tickets/{g['id']}/ready", cook.headers)
    assert r.status_code == 200 and r.json()["status"] == "READY" and r.json()["ready_at"]
    ready = _events(db, "order.item_ready.v1", order_id)
    assert [e["order_item_id"] for e in ready] == [str(burger.order_item_id)]  # combo still cooking at bar
    assert _post(client, tenant, f"/kitchen/tickets/{g['id']}/ready", cook.headers).status_code == 200
    assert len(_events(db, "order.item_ready.v1", order_id)) == 1

    r = _post(client, tenant, f"/kitchen/ticket-items/{b['items'][0]['id']}/ready", cook.headers)
    assert r.status_code == 200 and r.json()["status"] == "READY"
    ready = _events(db, "order.item_ready.v1", order_id)
    assert len(ready) == 2 and ready[1]["order_item_id"] == str(combo.order_item_id)
    assert ready[1]["station_id"] == str(bar) and ready[1]["ticket_id"] == b["id"]
    _post(client, tenant, f"/kitchen/ticket-items/{b['items'][0]['id']}/ready", cook.headers)
    assert len(_events(db, "order.item_ready.v1", order_id)) == 2

    # bump / recall / bump; repeated bump is idempotent
    r = _post(client, tenant, f"/kitchen/tickets/{g['id']}/bump", cook.headers)
    assert r.json()["status"] == "BUMPED" and r.json()["bumped_at"]
    assert (
        _post(client, tenant, f"/kitchen/tickets/{g['id']}/bump", cook.headers).json()["status"] == "BUMPED"
    )
    assert g["id"] in {t["id"] for t in _order_tickets(client, tenant, order_id, "recent")}
    r = _post(client, tenant, f"/kitchen/tickets/{g['id']}/recall", cook.headers)
    assert r.json()["status"] == "READY" and r.json()["recalled_at"]
    assert (
        _post(client, tenant, f"/kitchen/tickets/{g['id']}/bump", cook.headers).json()["status"] == "BUMPED"
    )
    # no extra domain events from bump/recall
    assert len(_events(db, "order.item_ready.v1", order_id)) == 2

    # served => remaining READY ticket leaves the active view with served_at
    _emit(
        db,
        tenant,
        "order.served.v1",
        order_id,
        OrderServedV1(order_id=order_id, order_number="A-001", table_session_id=None, table_id=None),
    )
    dispatch()
    assert _order_tickets(client, tenant, order_id) == []
    recent = {t["id"]: t for t in _order_tickets(client, tenant, order_id, "recent")}
    assert recent[b["id"]]["status"] == "BUMPED" and recent[b["id"]]["served_at"]


def test_direct_ready_emits_started_first_and_bump_requires_ready(
    client: TestClient, tenant: TenantFixture, db: Session, dispatch: Any
) -> None:
    fries = _item("Fries", [])
    order_id, _ = _submit(db, tenant, [fries, _item("Shake", [])])
    dispatch()
    [t] = _order_tickets(client, tenant, order_id)
    r = _post(client, tenant, f"/kitchen/tickets/{t['id']}/bump")
    assert r.status_code == 409 and r.json()["error"]["code"] == "TICKET_NOT_READY"
    r = _post(client, tenant, f"/kitchen/tickets/{t['id']}/recall")
    assert r.status_code == 409
    r = _post(client, tenant, f"/kitchen/ticket-items/{t['items'][0]['id']}/ready")
    assert r.status_code == 200 and r.json()["status"] == "IN_PROGRESS"
    assert [e["order_item_id"] for e in _events(db, "order.item_preparation_started.v1", order_id)] == [
        str(fries.order_item_id)
    ]
    assert [e["order_item_id"] for e in _events(db, "order.item_ready.v1", order_id)] == [
        str(fries.order_item_id)
    ]


def test_served_before_ready_keeps_ticket_visible(
    client: TestClient, tenant: TenantFixture, db: Session, dispatch: Any
) -> None:
    order_id, _ = _submit(db, tenant, [_item("Tea", [])])
    _emit(
        db,
        tenant,
        "order.served.v1",
        order_id,
        OrderServedV1(order_id=order_id, order_number="A-001", table_session_id=None, table_id=None),
    )
    dispatch()
    [t] = _order_tickets(client, tenant, order_id)
    assert t["status"] == "QUEUED" and t["served_at"]


def test_kds_permissions_and_tenant_isolation(
    client: TestClient, tenant: TenantFixture, other_tenant: TenantFixture, db: Session, dispatch: Any
) -> None:
    order_id, _ = _submit(db, tenant, [_item("Wings", [])])
    dispatch()
    [t] = _order_tickets(client, tenant, order_id)

    assert client.get(tenant.url("/kitchen/tickets")).status_code == 401
    server = tenant.staff("server")
    assert client.get(tenant.url("/kitchen/tickets"), headers=server.headers).status_code == 403
    assert _post(client, tenant, f"/kitchen/tickets/{t['id']}/start", server.headers).status_code == 403
    cook = tenant.staff("kitchen")
    assert _post(client, tenant, f"/kitchen/tickets/{t['id']}/start", cook.headers).status_code == 200

    assert _post(client, tenant, f"/kitchen/tickets/{uuid.uuid4()}/ready").status_code == 404
    assert _post(client, tenant, f"/kitchen/ticket-items/{uuid.uuid4()}/ready").status_code == 404
    # other tenant: our location => 404; their location + our ticket id => 404
    assert client.get(tenant.url("/kitchen/tickets"), headers=other_tenant.admin.headers).status_code == 404
    r = client.post(other_tenant.url(f"/kitchen/tickets/{t['id']}/ready"), headers=other_tenant.admin.headers)
    assert r.status_code == 404
    r = client.post(
        other_tenant.url(f"/kitchen/ticket-items/{t['items'][0]['id']}/ready"),
        headers=other_tenant.admin.headers,
    )
    assert r.status_code == 404
    theirs = client.get(other_tenant.url("/kitchen/tickets"), headers=other_tenant.admin.headers).json()
    assert all(x["order_id"] != str(order_id) for x in theirs["tickets"])


def test_ticket_updates_emit_realtime_hint_only_on_change(
    client: TestClient, tenant: TenantFixture, db: Session, dispatch: Any
) -> None:
    grill = _station(client, tenant, "HintGrill")
    order_id, _ = _submit(db, tenant, [_item("Steak", [grill])])
    dispatch()
    t = _order_tickets(client, tenant, order_id)[0]

    def hints() -> int:
        db.rollback()
        return len(
            db.execute(
                select(OutboxRecord).where(
                    OutboxRecord.event_type == "kitchen.ticket_updated.v1",
                    OutboxRecord.aggregate_id == uuid.UUID(t["id"]),
                )
            )
            .scalars()
            .all()
        )

    _post(client, tenant, f"/kitchen/tickets/{t['id']}/start")
    _post(client, tenant, f"/kitchen/tickets/{t['id']}/start")  # no-op
    assert hints() == 1
    _post(client, tenant, f"/kitchen/tickets/{t['id']}/ready")
    _post(client, tenant, f"/kitchen/tickets/{t['id']}/bump")
    _post(client, tenant, f"/kitchen/tickets/{t['id']}/bump")  # no-op
    _post(client, tenant, f"/kitchen/tickets/{t['id']}/recall")
    assert hints() == 4
