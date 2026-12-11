from __future__ import annotations

import threading
import uuid
from datetime import timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session
from test_fixtures.plugin import TenantFixture

from contracts.events import OrderItemPreparationStartedV1, OrderItemReadyV1, TaskCompletedV1
from modules.ordering.public import has_unfinished_orders, list_billable_orders
from modules.ordering.tests.support import (
    burger_line,
    events,
    key,
    open_session,
    publish,
    salad_line,
    seed_menu,
    submit,
    table_status,
    update_settings,
)
from shared_kernel.audit import AuditRecord
from shared_kernel.clock import FixedClock, set_clock, utcnow

pytestmark = pytest.mark.integration

ORDERS = "/api/v1/customer/orders"


@pytest.fixture
def menu(client: TestClient, tenant: TenantFixture) -> dict[str, Any]:
    return seed_menu(client, tenant)


@pytest.fixture
def table(client: TestClient, tenant: TenantFixture) -> dict[str, Any]:
    return open_session(client, tenant)


def _kitchen_tickets(client: TestClient, tenant: TenantFixture, order_id: str) -> list[dict[str, Any]]:
    r = client.get(tenant.url("/kitchen/tickets"), headers=tenant.admin.headers)
    assert r.status_code == 200, r.text
    return [t for t in r.json()["tickets"] if t["order_id"] == order_id]


def _kitchen_all_ready(client: TestClient, tenant: TenantFixture, order_id: str) -> None:
    for t in _kitchen_tickets(client, tenant, order_id):
        for action in ("start", "ready"):
            r = client.post(tenant.url(f"/kitchen/tickets/{t['id']}/{action}"), headers=tenant.admin.headers)
            assert r.status_code == 200, r.text


def _staff_get(client: TestClient, tenant: TenantFixture, order_id: str) -> dict[str, Any]:
    r = client.get(tenant.url(f"/orders/{order_id}"), headers=tenant.admin.headers)
    assert r.status_code == 200, r.text
    return dict(r.json())


# ------------------------------------------------------------------ submit
def test_submit_prices_server_side_and_auto_accepts(
    client: TestClient, tenant: TenantFixture, menu: dict[str, Any], table: dict[str, Any], db: Session
) -> None:
    order = submit(client, table, [burger_line(menu, "large", "bacon", qty=2), salad_line(menu)])
    assert order["status"] == "ACCEPTED" and order["requires_acceptance"] is False
    assert order["number"] == "0001" and order["source"] == "customer_qr"
    burger, salad = order["items"]
    assert (burger["unit_price_minor"], burger["line_total_minor"]) == (1750, 3500)
    assert [m["name"] for m in burger["modifiers"]] == ["Large", "Bacon"]
    assert salad["tax_category"] == "reduced" and salad["line_total_minor"] == 900
    assert order["subtotal_minor"] == 4400
    assert order["cancellable_until"] is not None
    assert order["table_session_id"] == table["session_id"]

    submitted = events(db, "order.submitted.v1", order["id"])
    assert len(submitted) == 1
    payload = submitted[0]["payload"]
    assert payload["requires_acceptance"] is False and payload["subtotal_minor"] == 4400
    assert payload["items"][0]["station_ids"] == [menu["station"]]
    assert len(events(db, "order.accepted.v1", order["id"])) == 1
    changes = [
        (e["payload"]["from_status"], e["payload"]["status"])
        for e in events(db, "order.status_changed.v1", order["id"])
    ]
    assert changes == [("SUBMITTED", "ACCEPTED")]

    # downstream: the table moved to ORDERING and the kitchen has tickets
    assert table_status(client, tenant, table["table_id"]) == "ORDERING"
    assert _kitchen_tickets(client, tenant, order["id"])

    second = submit(client, table, [salad_line(menu)])
    assert second["number"] == "0002"
    listed = client.get(ORDERS, headers=table["headers"]).json()["items"]
    assert [o["id"] for o in listed] == [second["id"], order["id"]]


def test_special_instructions_are_sanitized(
    client: TestClient, menu: dict[str, Any], table: dict[str, Any], db: Session
) -> None:
    order = submit(client, table, [burger_line(menu, note="no\x00 onions\n\tplease\x1b")])
    assert order["items"][0]["special_instructions"] == "no onions please"
    payload = events(db, "order.submitted.v1", order["id"])[0]["payload"]
    assert payload["items"][0]["special_instructions"] == "no onions please"
    submit(client, table, [burger_line(menu, note="x" * 201)], expect=422)


def test_idempotent_submission(
    client: TestClient, menu: dict[str, Any], table: dict[str, Any], db: Session
) -> None:
    k = key()
    body = [burger_line(menu)]
    first = submit(client, table, body, idem=k)
    again = submit(client, table, body, idem=k)
    assert again["id"] == first["id"]
    assert len(client.get(ORDERS, headers=table["headers"]).json()["items"]) == 1
    assert len(events(db, "order.submitted.v1", first["id"])) == 1

    r = client.post(
        ORDERS, headers={**table["headers"], "Idempotency-Key": k}, json={"items": [salad_line(menu)]}
    )
    assert r.status_code == 422 and r.json()["error"]["code"] == "IDEMPOTENCY_KEY_REUSED"
    r = client.post(ORDERS, headers=table["headers"], json={"items": body})
    assert r.status_code == 422 and r.json()["error"]["code"] == "IDEMPOTENCY_KEY_REQUIRED"


def test_concurrent_duplicate_submission_creates_one_order(
    client: TestClient, menu: dict[str, Any], table: dict[str, Any]
) -> None:
    k = key()
    results: list[Any] = []
    barrier = threading.Barrier(2)

    def go() -> None:
        barrier.wait()
        results.append(
            client.post(
                ORDERS,
                headers={**table["headers"], "Idempotency-Key": k},
                json={"items": [burger_line(menu)]},
            )
        )

    threads = [threading.Thread(target=go) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    codes = sorted(r.status_code for r in results)
    ok = [r for r in results if r.status_code == 201]
    # the loser either waited and replayed (201, same order) or saw the key in progress (409)
    assert codes in ([201, 201], [201, 409]), [r.text for r in results]
    assert len({r.json()["id"] for r in ok}) == 1
    assert len(client.get(ORDERS, headers=table["headers"]).json()["items"]) == 1


@pytest.mark.parametrize(
    "body",
    [
        {"items": [{"menu_item_id": "{burger}", "quantity": 1, "unit_price_minor": 1}]},
        {"items": [{"menu_item_id": "{burger}", "quantity": 1, "line_total_minor": 1}]},
        {"items": [{"menu_item_id": "{burger}", "quantity": 1}], "total_minor": 1},
        {"items": [{"menu_item_id": "{burger}", "quantity": 1}], "subtotal_minor": 1},
        {"items": []},
        {"items": [{"menu_item_id": "{burger}", "quantity": 0}]},
        {"items": [{"menu_item_id": "{burger}", "quantity": 51}]},
        {"items": [{"menu_item_id": "not-a-uuid", "quantity": 1}]},
    ],
)
def test_invalid_bodies_and_browser_prices_rejected(
    client: TestClient, menu: dict[str, Any], table: dict[str, Any], body: dict[str, Any]
) -> None:
    for line in body["items"]:
        if line["menu_item_id"] == "{burger}":
            line["menu_item_id"] = menu["burger"]
    r = client.post(ORDERS, headers={**table["headers"], "Idempotency-Key": key()}, json=body)
    assert r.status_code == 422, r.text


def test_unavailable_or_unknown_item_is_409(
    client: TestClient, tenant: TenantFixture, menu: dict[str, Any], table: dict[str, Any]
) -> None:
    r = client.patch(
        tenant.url(f"/menu/items/{menu['salad']}/availability"),
        headers=tenant.admin.headers,
        json={"is_available": False},
    )
    assert r.status_code == 200, r.text
    err = submit(client, table, [burger_line(menu), salad_line(menu)], expect=409)["error"]
    assert err["code"] == "ORDER_ITEM_UNAVAILABLE"
    assert err["details"] == [{"menu_item_id": menu["salad"], "reason": "unavailable"}]

    stranger = str(uuid.uuid4())
    err = submit(client, table, [{"menu_item_id": stranger, "quantity": 1}], expect=409)["error"]
    assert err["details"] == [{"menu_item_id": stranger, "reason": "not_on_menu"}]
    assert client.get(ORDERS, headers=table["headers"]).json()["items"] == []


def test_invalid_modifiers_are_422(
    client: TestClient, tenant: TenantFixture, menu: dict[str, Any], table: dict[str, Any]
) -> None:
    cases = [
        ([], "too_few_selected"),  # required size missing
        ([menu["regular"], menu["large"]], "too_many_selected"),
        ([menu["regular"], str(uuid.uuid4())], "unknown_option"),
        ([menu["regular"], menu["cheese"], menu["cheese"]], "duplicate_option"),
    ]
    for options, reason in cases:
        line = {"menu_item_id": menu["burger"], "quantity": 1, "modifier_option_ids": options}
        err = submit(client, table, [line], expect=422)["error"]
        assert err["code"] == "INVALID_MODIFIERS"
        assert reason in [d["reason"] for d in err["details"]], (reason, err)
    # options on an item without groups
    err = submit(
        client, table, [{"menu_item_id": menu["salad"], "modifier_option_ids": [menu["cheese"]]}], expect=422
    )["error"]
    assert err["code"] == "INVALID_MODIFIERS"
    # an 86'd option
    r = client.patch(
        tenant.url(f"/menu/modifier-options/{menu['bacon']}/availability"),
        headers=tenant.admin.headers,
        json={"is_available": False},
    )
    assert r.status_code == 200, r.text
    err = submit(client, table, [burger_line(menu, "regular", "bacon")], expect=422)["error"]
    assert [d["reason"] for d in err["details"]] == ["option_unavailable"]


def test_session_in_payment_pending_cannot_order(
    client: TestClient, tenant: TenantFixture, menu: dict[str, Any], table: dict[str, Any]
) -> None:
    submit(client, table, [salad_line(menu)])
    r = client.post("/api/v1/customer/bill", headers=table["headers"])
    assert r.status_code == 201, r.text
    assert table_status(client, tenant, table["table_id"]) == "PAYMENT_PENDING"
    err = submit(client, table, [salad_line(menu)], expect=409)["error"]
    assert err["code"] == "TABLE_SESSION_NOT_ORDERABLE"


def test_payment_before_preparation_unsupported(
    client: TestClient, tenant: TenantFixture, menu: dict[str, Any], table: dict[str, Any]
) -> None:
    update_settings(client, tenant, payment_timing="before_preparation")
    err = submit(client, table, [salad_line(menu)], expect=409)["error"]
    assert err["code"] == "PAYMENT_TIMING_UNSUPPORTED"


def test_auth_and_tenant_isolation(
    client: TestClient,
    tenant: TenantFixture,
    other_tenant: TenantFixture,
    menu: dict[str, Any],
    table: dict[str, Any],
) -> None:
    order = submit(client, table, [salad_line(menu)])
    assert client.get(ORDERS).status_code == 401
    assert client.post(ORDERS, json={"items": [salad_line(menu)]}).status_code == 401
    assert client.get(tenant.url("/orders")).status_code == 401

    # other tenant staff: neither the location nor the order is visible
    oh = other_tenant.admin.headers
    assert client.get(tenant.url(f"/orders/{order['id']}"), headers=oh).status_code == 404
    assert client.get(other_tenant.url(f"/orders/{order['id']}"), headers=oh).status_code == 404
    r = client.post(
        other_tenant.url("/orders"),
        headers={**oh, "Idempotency-Key": key()},
        json={"table_session_id": table["session_id"], "items": [salad_line(menu)]},
    )
    assert r.status_code == 404, r.text
    # another table session (same tenant) cannot read or cancel it
    other_table = open_session(client, tenant)
    assert client.get(f"{ORDERS}/{order['id']}", headers=other_table["headers"]).status_code == 404
    assert client.post(f"{ORDERS}/{order['id']}/cancel", headers=other_table["headers"]).status_code == 404
    assert client.get(ORDERS, headers=other_table["headers"]).json()["items"] == []
    # missing resources
    assert client.get(f"{ORDERS}/{uuid.uuid4()}", headers=table["headers"]).status_code == 404
    assert client.get(tenant.url(f"/orders/{uuid.uuid4()}"), headers=tenant.admin.headers).status_code == 404


# ------------------------------------------------------------------ staff actions
def test_manual_acceptance_accept_reject_with_permissions(
    client: TestClient, tenant: TenantFixture, menu: dict[str, Any], table: dict[str, Any], db: Session
) -> None:
    update_settings(client, tenant, order_acceptance="manual")
    kitchen, server = tenant.staff("kitchen"), tenant.staff("server")
    a = submit(client, table, [salad_line(menu)])
    b = submit(client, table, [salad_line(menu)])
    assert a["status"] == "SUBMITTED" and a["requires_acceptance"] is True
    assert events(db, "order.submitted.v1", a["id"])[0]["payload"]["requires_acceptance"] is True
    assert events(db, "order.accepted.v1", a["id"]) == []

    assert client.post(tenant.url(f"/orders/{a['id']}/accept"), headers=kitchen.headers).status_code == 403
    r = client.post(tenant.url(f"/orders/{a['id']}/accept"), headers=server.headers)
    assert r.status_code == 200 and r.json()["status"] == "ACCEPTED"
    assert client.post(tenant.url(f"/orders/{a['id']}/accept"), headers=server.headers).status_code == 200
    assert len(events(db, "order.accepted.v1", a["id"])) == 1  # repeat is a no-op
    r = client.post(tenant.url(f"/orders/{a['id']}/reject"), headers=server.headers, json={"reason": "late"})
    assert r.status_code == 409

    assert (
        client.post(tenant.url(f"/orders/{b['id']}/reject"), headers=server.headers, json={}).status_code
        == 422
    )
    r = client.post(
        tenant.url(f"/orders/{b['id']}/reject"), headers=server.headers, json={"reason": "Out of\x00 stock"}
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["status"] == "REJECTED" and body["status_reason"] == "Out of stock"
    assert [h["to_status"] for h in body["history"]] == ["SUBMITTED", "REJECTED"]
    assert events(db, "order.rejected.v1", b["id"])[0]["payload"]["reason"] == "Out of stock"
    audit = db.execute(
        select(AuditRecord).where(AuditRecord.action == "order.rejected", AuditRecord.resource_id == b["id"])
    ).scalar_one()
    assert audit.actor_id == str(server.user_id)


def test_kitchen_role_cannot_serve_and_server_serves(
    client: TestClient, tenant: TenantFixture, menu: dict[str, Any], table: dict[str, Any], db: Session
) -> None:
    order = submit(client, table, [burger_line(menu), salad_line(menu)])
    _kitchen_all_ready(client, tenant, order["id"])
    assert _staff_get(client, tenant, order["id"])["status"] == "READY"
    assert len(events(db, "order.ready.v1", order["id"])) == 1

    kitchen, server = tenant.staff("kitchen"), tenant.staff("server")
    assert client.post(tenant.url(f"/orders/{order['id']}/serve"), headers=kitchen.headers).status_code == 403
    r = client.post(tenant.url(f"/orders/{order['id']}/serve"), headers=server.headers)
    assert r.status_code == 200 and r.json()["status"] == "SERVED"
    assert r.json()["served_at"] is not None
    assert client.post(tenant.url(f"/orders/{order['id']}/serve"), headers=server.headers).status_code == 200
    assert len(events(db, "order.served.v1", order["id"])) == 1
    assert table_status(client, tenant, table["table_id"]) == "ACTIVE_DINING"
    # kitchen role can read orders
    assert client.get(tenant.url("/orders"), headers=kitchen.headers).status_code == 200


def test_serve_rules(
    client: TestClient, tenant: TenantFixture, menu: dict[str, Any], table: dict[str, Any]
) -> None:
    update_settings(client, tenant, order_acceptance="manual")
    order = submit(client, table, [salad_line(menu)])
    r = client.post(tenant.url(f"/orders/{order['id']}/serve"), headers=tenant.admin.headers)
    assert r.status_code == 409 and r.json()["error"]["code"] == "ORDER_NOT_SERVABLE"
    client.post(tenant.url(f"/orders/{order['id']}/accept"), headers=tenant.admin.headers)
    # paper/KDS-down fallback: staff may serve an accepted order; recorded in history
    r = client.post(tenant.url(f"/orders/{order['id']}/serve"), headers=tenant.admin.headers)
    assert r.status_code == 200 and r.json()["status"] == "SERVED"
    assert r.json()["history"][-1]["reason"] == "served_before_ready"


def test_customer_cancel_window(
    client: TestClient, tenant: TenantFixture, menu: dict[str, Any], table: dict[str, Any], db: Session
) -> None:
    first = submit(client, table, [salad_line(menu)])
    r = client.post(f"{ORDERS}/{first['id']}/cancel", headers=table["headers"])
    assert r.status_code == 200 and r.json()["status"] == "CANCELLED"
    assert all(i["status"] == "CANCELLED" for i in r.json()["items"])
    ev = events(db, "order.cancelled.v1", first["id"])
    assert len(ev) == 1 and ev[0]["payload"]["whole_order"] is True
    assert ev[0]["actor"]["type"] == "customer"
    assert (
        client.post(f"{ORDERS}/{first['id']}/cancel", headers=table["headers"]).status_code == 200
    )  # repeat

    late = submit(client, table, [salad_line(menu)])
    set_clock(FixedClock(utcnow() + timedelta(seconds=61)))  # default window is 60 s
    r = client.post(f"{ORDERS}/{late['id']}/cancel", headers=table["headers"])
    assert r.status_code == 409 and r.json()["error"]["code"] == "CANCEL_WINDOW_CLOSED"
    assert client.get(f"{ORDERS}/{late['id']}", headers=table["headers"]).json()["cancellable_until"] is None


def test_customer_cannot_cancel_once_preparing(
    client: TestClient, tenant: TenantFixture, menu: dict[str, Any], table: dict[str, Any]
) -> None:
    order = submit(client, table, [salad_line(menu)])
    t = _kitchen_tickets(client, tenant, order["id"])[0]
    client.post(tenant.url(f"/kitchen/tickets/{t['id']}/start"), headers=tenant.admin.headers)
    assert _staff_get(client, tenant, order["id"])["status"] == "IN_PREPARATION"
    r = client.post(f"{ORDERS}/{order['id']}/cancel", headers=table["headers"])
    assert r.status_code == 409 and r.json()["error"]["code"] == "CANCEL_WINDOW_CLOSED"


def test_staff_cancel_items_then_whole_order_audited(
    client: TestClient, tenant: TenantFixture, menu: dict[str, Any], table: dict[str, Any], db: Session
) -> None:
    order = submit(client, table, [burger_line(menu), salad_line(menu)])
    burger_item, salad_item = (i["id"] for i in order["items"])
    url = tenant.url(f"/orders/{order['id']}/cancel")
    kitchen = tenant.staff("kitchen")
    assert client.post(url, headers=kitchen.headers, json={"reason": "x"}).status_code == 403
    r = client.post(
        url, headers=tenant.admin.headers, json={"reason": "x", "order_item_ids": [str(uuid.uuid4())]}
    )
    assert r.status_code == 404

    r = client.post(
        url, headers=tenant.admin.headers, json={"reason": "burnt", "order_item_ids": [burger_item]}
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["status"] == "ACCEPTED" and body["subtotal_minor"] == 900
    assert [i["status"] for i in body["items"]] == ["CANCELLED", "QUEUED"]
    ev = events(db, "order.cancelled.v1", order["id"])
    assert ev[-1]["payload"]["whole_order"] is False and ev[-1]["payload"]["order_item_ids"] == [burger_item]

    r = client.post(
        url, headers=tenant.admin.headers, json={"reason": "guest left", "order_item_ids": [salad_item]}
    )
    assert r.json()["status"] == "CANCELLED"
    assert events(db, "order.cancelled.v1", order["id"])[-1]["payload"]["whole_order"] is True
    audits = (
        db.execute(
            select(AuditRecord).where(
                AuditRecord.action == "order.cancelled", AuditRecord.resource_id == order["id"]
            )
        )
        .scalars()
        .all()
    )
    assert len(audits) == 2
    r = client.post(url, headers=tenant.admin.headers, json={"reason": "again"})
    assert r.status_code == 200  # already cancelled: idempotent


def test_cancelling_the_last_unready_item_makes_order_ready(
    client: TestClient,
    tenant: TenantFixture,
    menu: dict[str, Any],
    table: dict[str, Any],
    db: Session,
    dispatch: Any,
) -> None:
    order = submit(client, table, [burger_line(menu), salad_line(menu)])
    burger_item, salad_item = (i["id"] for i in order["items"])
    publish(
        db,
        tenant,
        "order.item_ready.v1",
        order["id"],
        OrderItemReadyV1(
            order_id=order["id"], order_item_id=salad_item, ticket_id=uuid.uuid4(), station_id=None
        ),
    )
    dispatch()
    assert _staff_get(client, tenant, order["id"])["status"] == "IN_PREPARATION"
    r = client.post(
        tenant.url(f"/orders/{order['id']}/cancel"),
        headers=tenant.admin.headers,
        json={"reason": "86", "order_item_ids": [burger_item]},
    )
    assert r.json()["status"] == "READY"
    assert len(events(db, "order.ready.v1", order["id"])) == 1
    r = client.post(tenant.url(f"/orders/{order['id']}/serve"), headers=tenant.admin.headers)
    assert r.json()["status"] == "PARTIALLY_FULFILLED"


# ------------------------------------------------------------------ kitchen events
def test_out_of_order_kitchen_events(
    client: TestClient,
    tenant: TenantFixture,
    menu: dict[str, Any],
    table: dict[str, Any],
    db: Session,
    dispatch: Any,
) -> None:
    order = submit(client, table, [burger_line(menu), salad_line(menu)])
    ids = [i["id"] for i in order["items"]]

    def ready(item: str) -> None:
        publish(
            db,
            tenant,
            "order.item_ready.v1",
            order["id"],
            OrderItemReadyV1(
                order_id=order["id"], order_item_id=item, ticket_id=uuid.uuid4(), station_id=None
            ),
        )

    ready(ids[0])
    dispatch()
    got = _staff_get(client, tenant, order["id"])
    assert got["status"] == "IN_PREPARATION"  # ACCEPTED → IN_PREPARATION implied by item_ready
    assert [i["status"] for i in got["items"]] == ["READY", "QUEUED"]
    ready(ids[1])
    ready(ids[1])  # duplicate fact (different event id)
    dispatch()
    assert _staff_get(client, tenant, order["id"])["status"] == "READY"
    # a late preparation_started does not move anything back
    publish(
        db,
        tenant,
        "order.item_preparation_started.v1",
        order["id"],
        OrderItemPreparationStartedV1(
            order_id=order["id"], order_item_id=ids[0], ticket_id=uuid.uuid4(), station_id=None
        ),
    )
    dispatch()
    got = _staff_get(client, tenant, order["id"])
    assert got["status"] == "READY" and [i["status"] for i in got["items"]] == ["READY", "READY"]
    assert len(events(db, "order.ready.v1", order["id"])) == 1
    statuses = [e["payload"]["status"] for e in events(db, "order.status_changed.v1", order["id"])]
    assert statuses == ["ACCEPTED", "IN_PREPARATION", "READY"]
    # events for unknown orders / other tenants are ignored without failing
    publish(
        db,
        tenant,
        "order.item_ready.v1",
        uuid.uuid4(),
        OrderItemReadyV1(
            order_id=uuid.uuid4(), order_item_id=uuid.uuid4(), ticket_id=uuid.uuid4(), station_id=None
        ),
    )
    dispatch()


def test_kitchen_ui_flow_drives_statuses(
    client: TestClient, tenant: TenantFixture, menu: dict[str, Any], table: dict[str, Any], db: Session
) -> None:
    order = submit(client, table, [burger_line(menu)])
    t = _kitchen_tickets(client, tenant, order["id"])[0]
    client.post(tenant.url(f"/kitchen/tickets/{t['id']}/start"), headers=tenant.admin.headers)
    got = _staff_get(client, tenant, order["id"])
    assert got["status"] == "IN_PREPARATION" and got["items"][0]["status"] == "PREPARING"
    assert got["preparation_started_at"] is not None
    client.post(tenant.url(f"/kitchen/tickets/{t['id']}/ready"), headers=tenant.admin.headers)
    client.post(tenant.url(f"/kitchen/tickets/{t['id']}/ready"), headers=tenant.admin.headers)
    assert _staff_get(client, tenant, order["id"])["status"] == "READY"
    assert len(events(db, "order.ready.v1", order["id"])) == 1


# ------------------------------------------------------------------ staff list / create
def test_staff_list_filters_and_detail(
    client: TestClient, tenant: TenantFixture, menu: dict[str, Any], table: dict[str, Any]
) -> None:
    a = submit(client, table, [salad_line(menu)])
    b = submit(client, table, [salad_line(menu)])
    client.post(f"{ORDERS}/{b['id']}/cancel", headers=table["headers"])
    h = tenant.admin.headers
    page = client.get(tenant.url("/orders"), headers=h).json()
    assert page["total"] == 2 and [o["id"] for o in page["items"]] == [b["id"], a["id"]]
    page = client.get(tenant.url("/orders?status=ACCEPTED,SUBMITTED"), headers=h).json()
    assert [o["id"] for o in page["items"]] == [a["id"]]
    page = client.get(
        tenant.url(f"/orders?status=CANCELLED&table_session_id={table['session_id']}"), headers=h
    ).json()
    assert [o["id"] for o in page["items"]] == [b["id"]]
    assert client.get(tenant.url("/orders?status=NOPE"), headers=h).status_code == 422
    assert client.get(tenant.url("/orders?limit=0"), headers=h).status_code == 422
    detail = _staff_get(client, tenant, a["id"])
    assert detail["placed_by_type"] == "customer"
    assert [x["to_status"] for x in detail["history"]] == ["SUBMITTED", "ACCEPTED"]
    inv = tenant.staff("inventory")  # role without ORDERS_READ
    assert client.get(tenant.url("/orders"), headers=inv.headers).status_code == 403


def test_staff_assisted_order(
    client: TestClient, tenant: TenantFixture, menu: dict[str, Any], table: dict[str, Any], db: Session
) -> None:
    server, kitchen = tenant.staff("server"), tenant.staff("kitchen")
    body = {"table_session_id": table["session_id"], "items": [burger_line(menu, "large")]}
    k = key()
    r = client.post(tenant.url("/orders"), headers={**kitchen.headers, "Idempotency-Key": k}, json=body)
    assert r.status_code == 403
    r = client.post(tenant.url("/orders"), headers={**server.headers, "Idempotency-Key": k}, json=body)
    assert r.status_code == 201, r.text
    again = client.post(tenant.url("/orders"), headers={**server.headers, "Idempotency-Key": k}, json=body)
    assert again.json()["id"] == r.json()["id"]
    order = r.json()
    assert order["source"] == "staff" and order["placed_by_id"] == str(server.user_id)
    assert order["subtotal_minor"] == 1550
    assert events(db, "order.submitted.v1", order["id"])[0]["payload"]["source"] == "staff"
    # unknown session
    r = client.post(
        tenant.url("/orders"),
        headers={**server.headers, "Idempotency-Key": key()},
        json={"table_session_id": str(uuid.uuid4()), "items": [salad_line(menu)]},
    )
    assert r.status_code == 404


# ------------------------------------------------------------------ public interface
def test_public_queries(
    client: TestClient, tenant: TenantFixture, menu: dict[str, Any], table: dict[str, Any], db: Session
) -> None:
    update_settings(client, tenant, order_acceptance="manual")
    a = submit(client, table, [burger_line(menu), salad_line(menu)])
    b = submit(client, table, [salad_line(menu)])
    c = submit(client, table, [salad_line(menu)])
    client.post(tenant.url(f"/orders/{a['id']}/accept"), headers=tenant.admin.headers)
    client.post(
        tenant.url(f"/orders/{a['id']}/cancel"),
        headers=tenant.admin.headers,
        json={"reason": "x", "order_item_ids": [a["items"][0]["id"]]},
    )
    client.post(tenant.url(f"/orders/{b['id']}/reject"), headers=tenant.admin.headers, json={"reason": "no"})
    client.post(f"{ORDERS}/{c['id']}/cancel", headers=table["headers"])
    db.rollback()
    sid = uuid.UUID(table["session_id"])
    billable = list_billable_orders(db, tenant.tenant_id, sid)
    assert [str(o.order_id) for o in billable] == [a["id"]]
    assert [ln.name for ln in billable[0].lines] == ["Salad"]
    assert billable[0].lines[0].tax_category == "reduced"
    assert has_unfinished_orders(db, tenant.tenant_id, sid) is True
    assert list_billable_orders(db, uuid.uuid4(), sid) == []  # other tenant sees nothing
    client.post(tenant.url(f"/orders/{a['id']}/serve"), headers=tenant.admin.headers)
    db.rollback()
    assert has_unfinished_orders(db, tenant.tenant_id, sid) is False


# ------------------------------------------------------------------ serve task (QA KI-01)
def _serve_task_completed(order: dict[str, Any]) -> TaskCompletedV1:
    return TaskCompletedV1(
        task_id=uuid.uuid4(),
        kind="SERVE_ORDER",
        table_id=None,
        table_session_id=None,
        order_id=order["id"],
        completed_by="staff:test",
    )


def test_completing_the_serve_task_serves_a_ready_order(
    client: TestClient,
    tenant: TenantFixture,
    menu: dict[str, Any],
    table: dict[str, Any],
    db: Session,
    dispatch: Any,
) -> None:
    order = submit(client, table, [salad_line(menu)])
    (item,) = (i["id"] for i in order["items"])
    publish(
        db,
        tenant,
        "order.item_ready.v1",
        order["id"],
        OrderItemReadyV1(order_id=order["id"], order_item_id=item, ticket_id=uuid.uuid4(), station_id=None),
    )
    dispatch()
    assert _staff_get(client, tenant, order["id"])["status"] == "READY"
    publish(db, tenant, "task.completed.v1", uuid.uuid4(), _serve_task_completed(order))
    dispatch()
    assert _staff_get(client, tenant, order["id"])["status"] == "SERVED"
    assert len(events(db, "order.served.v1", order["id"])) == 1
    # a duplicate task event is harmless
    publish(db, tenant, "task.completed.v1", uuid.uuid4(), _serve_task_completed(order))
    dispatch()
    assert len(events(db, "order.served.v1", order["id"])) == 1


def test_serve_task_event_leaves_orders_that_are_not_ready_alone(
    client: TestClient,
    tenant: TenantFixture,
    menu: dict[str, Any],
    table: dict[str, Any],
    db: Session,
    dispatch: Any,
) -> None:
    order = submit(client, table, [burger_line(menu), salad_line(menu)])
    publish(db, tenant, "task.completed.v1", uuid.uuid4(), _serve_task_completed(order))
    dispatch()
    assert _staff_get(client, tenant, order["id"])["status"] == "ACCEPTED"
    other_kind = _serve_task_completed(order).model_copy(update={"kind": "CLEAR_TABLE"})
    publish(db, tenant, "task.completed.v1", uuid.uuid4(), other_kind)
    dispatch()
    assert _staff_get(client, tenant, order["id"])["status"] == "ACCEPTED"
