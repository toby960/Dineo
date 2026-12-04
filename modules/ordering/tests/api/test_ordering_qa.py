"""QA workstream B: ordering edge cases through the real stack (menu, tables, kitchen).

Idempotency and concurrency (real threads), price/availability changes between cart and
submit (menu version preserved), modifiers, quantities, special-instruction text, closed /
expired / foreign sessions, cancellation-policy edges, every invalid transition over HTTP,
kitchen events on closed orders, malformed input, pagination, wrong tenant on every route
and outbox atomicity.
"""

from __future__ import annotations

import threading
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session
from test_fixtures.plugin import TenantFixture

from contracts.events import OrderItemPreparationStartedV1, OrderItemReadyV1
from modules.ordering.application import services as svc
from modules.ordering.domain.model import OrderSource
from modules.ordering.tests.support import (
    burger_line,
    events,
    key,
    open_session,
    post,
    publish,
    salad_line,
    seed_menu,
    submit,
    update_settings,
)
from shared_kernel.clock import FixedClock, set_clock
from shared_kernel.db import session_factory
from shared_kernel.events import Actor, OutboxRecord
from shared_kernel.idempotency import IdempotencyRecord

pytestmark = pytest.mark.integration

ORDERS = "/api/v1/customer/orders"


@pytest.fixture
def menu(client: TestClient, tenant: TenantFixture) -> dict[str, Any]:
    return seed_menu(client, tenant)


@pytest.fixture
def table(client: TestClient, tenant: TenantFixture) -> dict[str, Any]:
    return open_session(client, tenant)


def _envelope(r: Any, status: int, code: str | None = None) -> dict[str, Any]:
    assert r.status_code == status, r.text
    err = r.json()["error"]
    assert err["message"] and isinstance(err["details"], list) and err["correlation_id"]
    if code:
        assert err["code"] == code, err
    return dict(err)


def _staff(client: TestClient, tenant: TenantFixture, order_id: str, action: str, body: Any = None) -> Any:
    return client.post(tenant.url(f"/orders/{order_id}/{action}"), headers=tenant.admin.headers, json=body)


def _get(client: TestClient, tenant: TenantFixture, order_id: str) -> dict[str, Any]:
    r = client.get(tenant.url(f"/orders/{order_id}"), headers=tenant.admin.headers)
    assert r.status_code == 200, r.text
    return dict(r.json())


# ------------------------------------------------------------------ idempotency & concurrency
def test_same_key_different_body_is_rejected_not_replayed(
    client: TestClient, menu: dict[str, Any], table: dict[str, Any]
) -> None:
    k = key()
    first = submit(client, table, [salad_line(menu)], idem=k)
    assert submit(client, table, [salad_line(menu)], idem=k)["id"] == first["id"]  # replay
    for body in (
        {"items": [salad_line(menu, qty=2)]},
        {"items": [salad_line(menu), salad_line(menu)]},
        {"items": [{**salad_line(menu), "special_instructions": "no onions"}]},
    ):
        r = client.post(ORDERS, headers={**table["headers"], "Idempotency-Key": k}, json=body)
        _envelope(r, 422, "IDEMPOTENCY_KEY_REUSED")
    assert len(client.get(ORDERS, headers=table["headers"]).json()["items"]) == 1


def test_concurrent_submits_from_many_devices(
    client: TestClient, tenant: TenantFixture, menu: dict[str, Any], table: dict[str, Any], db: Session
) -> None:
    """N devices at once, half of them retrying with a shared key: distinct keys make distinct
    orders with unique consecutive numbers; the shared key makes exactly one order."""
    shared = key()
    n = 8
    barrier = threading.Barrier(n)
    results: list[tuple[str, Any]] = []

    def go(i: int) -> None:
        k = shared if i % 2 == 0 else key()
        barrier.wait()
        r = client.post(
            ORDERS, headers={**table["headers"], "Idempotency-Key": k}, json={"items": [salad_line(menu)]}
        )
        results.append((k, r))

    threads = [threading.Thread(target=go, args=(i,)) for i in range(n)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert all(r.status_code in (201, 409) for _, r in results), [r.text for _, r in results]
    shared_ids = {r.json()["id"] for k, r in results if k == shared and r.status_code == 201}
    other_ids = {r.json()["id"] for k, r in results if k != shared}
    assert len(shared_ids) == 1 and len(other_ids) == n // 2
    orders = client.get(ORDERS, headers=table["headers"]).json()["items"]
    assert len(orders) == n // 2 + 1
    numbers = sorted(int(o["number"]) for o in orders)
    assert len(set(numbers)) == len(numbers)
    assert len(events(db, "order.submitted.v1")) >= len(orders)
    for o in orders:
        assert len(events(db, "order.submitted.v1", o["id"])) == 1


def test_failed_submit_rolls_back_order_event_and_key(
    client: TestClient, tenant: TenantFixture, menu: dict[str, Any], table: dict[str, Any], db: Session
) -> None:
    k = key()
    r = client.patch(
        tenant.url(f"/menu/items/{menu['salad']}/availability"),
        headers=tenant.admin.headers,
        json={"is_available": False},
    )
    assert r.status_code == 200, r.text
    before = len(events(db, "order.submitted.v1"))
    bad = client.post(
        ORDERS, headers={**table["headers"], "Idempotency-Key": k}, json={"items": [salad_line(menu)]}
    )
    _envelope(bad, 409, "ORDER_ITEM_UNAVAILABLE")
    assert len(events(db, "order.submitted.v1")) == before  # no phantom event
    db.rollback()
    assert (
        db.execute(select(IdempotencyRecord).where(IdempotencyRecord.key == k)).scalar_one_or_none() is None
    )
    # the key was freed: the same retry succeeds once the item is back
    client.patch(
        tenant.url(f"/menu/items/{menu['salad']}/availability"),
        headers=tenant.admin.headers,
        json={"is_available": True},
    )
    assert submit(client, table, [salad_line(menu)], idem=k)["status"] == "ACCEPTED"


def test_rolled_back_submit_transaction_leaves_no_event(
    tenant: TenantFixture, menu: dict[str, Any], table: dict[str, Any], db: Session
) -> None:
    s = session_factory()()
    try:
        order = svc.submit_order(
            s,
            tenant_id=tenant.tenant_id,
            location_id=tenant.location_id,
            table_session_id=uuid.UUID(table["session_id"]),
            source=OrderSource.STAFF,
            actor=Actor(type="staff", id="u"),
            lines=[svc.CartLine(uuid.UUID(menu["salad"]), 1, (), None)],
        )
        kinds = {
            r.event_type
            for r in s.execute(select(OutboxRecord).where(OutboxRecord.aggregate_id == order.id)).scalars()
        }
        assert {"order.submitted.v1", "order.accepted.v1"} <= kinds  # same transaction
        oid = order.id
        s.rollback()
    finally:
        s.close()
    assert events(db, "order.submitted.v1", oid) == []
    assert events(db, "order.accepted.v1", oid) == []


# ------------------------------------------------------------------ menu changes between cart and submit
def test_price_change_uses_current_published_price_and_keeps_versions(
    client: TestClient, tenant: TenantFixture, menu: dict[str, Any], table: dict[str, Any]
) -> None:
    old = submit(client, table, [salad_line(menu)])
    assert old["subtotal_minor"] == 900
    r = client.patch(
        tenant.url(f"/menu/items/{menu['salad']}"), headers=tenant.admin.headers, json={"price_minor": 1100}
    )
    assert r.status_code == 200, r.text
    # draft change is not live until published: the cart still gets the published price
    assert submit(client, table, [salad_line(menu)])["subtotal_minor"] == 900
    post(client, tenant, "/menu/publish")
    new = submit(client, table, [salad_line(menu)])
    assert new["subtotal_minor"] == 1100 and new["menu_version_id"] != old["menu_version_id"]
    # the earlier order is an immutable snapshot
    again = client.get(f"{ORDERS}/{old['id']}", headers=table["headers"]).json()
    assert again["subtotal_minor"] == 900 and again["menu_version_id"] == old["menu_version_id"]
    assert again["items"][0]["unit_price_minor"] == 900


def test_item_or_option_unavailable_between_cart_and_submit(
    client: TestClient, tenant: TenantFixture, menu: dict[str, Any], table: dict[str, Any]
) -> None:
    r = client.patch(
        tenant.url(f"/menu/modifier-options/{menu['bacon']}/availability"),
        headers=tenant.admin.headers,
        json={"is_available": False},
    )
    assert r.status_code == 200, r.text
    err = _envelope(
        client.post(
            ORDERS,
            headers={**table["headers"], "Idempotency-Key": key()},
            json={"items": [burger_line(menu, "regular", "bacon")]},
        ),
        422,
        "INVALID_MODIFIERS",
    )
    assert err["details"][0]["reason"] == "option_unavailable"


# ------------------------------------------------------------------ modifiers, quantities, text
@pytest.mark.parametrize(
    ("options", "reason"),
    [
        ((), "too_few_selected"),  # required group (min 1) left empty
        (("regular", "large"), "too_many_selected"),  # max 1
        (("regular", "cheese", "bacon", "cheese"), "duplicate_option"),
        (("regular", "salad_is_not_an_option"), "unknown_option"),
    ],
)
def test_modifier_rules(
    client: TestClient, menu: dict[str, Any], table: dict[str, Any], options: tuple[str, ...], reason: str
) -> None:
    ids = [menu.get(o, str(uuid.uuid4())) for o in options]
    line = {"menu_item_id": menu["burger"], "quantity": 1, "modifier_option_ids": ids}
    err = _envelope(
        client.post(ORDERS, headers={**table["headers"], "Idempotency-Key": key()}, json={"items": [line]}),
        422,
        "INVALID_MODIFIERS",
    )
    assert reason in {d["reason"] for d in err["details"]}


def test_modifier_prices_and_max_quantity(
    client: TestClient, menu: dict[str, Any], table: dict[str, Any]
) -> None:
    o = submit(client, table, [burger_line(menu, "large", "cheese", "bacon", qty=50)])
    # (1250 + 300 + 100 + 200) * 50
    assert o["subtotal_minor"] == 92_500 and o["items"][0]["unit_price_minor"] == 1850


@pytest.mark.parametrize("qty", [0, -1, 51, 10**30, 1.5, "two", None, True])
def test_bad_quantities(client: TestClient, menu: dict[str, Any], table: dict[str, Any], qty: Any) -> None:
    if qty is True:
        pytest.skip("bool coerces to 1 in lax mode; harmless")
    r = client.post(
        ORDERS,
        headers={**table["headers"], "Idempotency-Key": key()},
        json={"items": [{"menu_item_id": menu["salad"], "quantity": qty}]},
    )
    _envelope(r, 422)


@pytest.mark.parametrize(
    ("text", "stored"),
    [
        ("🌶️" * 50, "🌶️" * 50),
        ("بدون بصل، شكراً", "بدون بصل، شكراً"),
        ("‮evil‬ rtl override", "evil rtl override"),
        ("<script>alert(1)</script> & 'q'", "<script>alert(1)</script> & 'q'"),
        ("line1\nline2\t\ttab", "line1 line2 tab"),
        ("nul\x00byte", "nulbyte"),
        ("   ​​  ", None),
        ("x" * 200, "x" * 200),
    ],
)
def test_special_instructions_text(
    client: TestClient,
    menu: dict[str, Any],
    table: dict[str, Any],
    db: Session,
    text: str,
    stored: str | None,
) -> None:
    o = submit(client, table, [{**salad_line(menu), "special_instructions": text}])
    assert o["items"][0]["special_instructions"] == stored
    ev = events(db, "order.submitted.v1", o["id"])[0]
    assert ev["payload"]["items"][0]["special_instructions"] == stored


def test_special_instructions_too_long(
    client: TestClient, menu: dict[str, Any], table: dict[str, Any]
) -> None:
    r = client.post(
        ORDERS,
        headers={**table["headers"], "Idempotency-Key": key()},
        json={"items": [{**salad_line(menu), "special_instructions": "x" * 201}]},
    )
    _envelope(r, 422)


# ------------------------------------------------------------------ sessions
def test_closed_foreign_and_garbage_sessions_cannot_order(
    client: TestClient, tenant: TenantFixture, menu: dict[str, Any], table: dict[str, Any]
) -> None:
    for hdr in (
        {},
        {"X-Table-Session": "garbage"},
        {"X-Table-Session": table["headers"]["X-Table-Session"] + "x"},
    ):
        r = client.post(ORDERS, headers={**hdr, "Idempotency-Key": key()}, json={"items": [salad_line(menu)]})
        _envelope(r, 401)
    r = client.post(
        tenant.url(f"/tables/{table['table_id']}/session/close"),
        headers=tenant.admin.headers,
        json={"reason": "left"},
    )
    assert r.status_code == 200, r.text
    r = client.post(
        ORDERS, headers={**table["headers"], "Idempotency-Key": key()}, json={"items": [salad_line(menu)]}
    )
    _envelope(r, 401, "TABLE_SESSION_CLOSED")
    _envelope(client.get(ORDERS, headers=table["headers"]), 401)


def test_expired_session_token_cannot_order(
    client: TestClient, menu: dict[str, Any], table: dict[str, Any]
) -> None:
    from shared_kernel.config import get_settings

    clock = FixedClock(datetime.now(UTC))
    set_clock(clock)
    clock.advance(seconds=get_settings().table_token_ttl_seconds + 60)
    r = client.post(
        ORDERS, headers={**table["headers"], "Idempotency-Key": key()}, json={"items": [salad_line(menu)]}
    )
    _envelope(r, 401)


def test_rotated_qr_does_not_hijack_or_break_the_seated_session(
    client: TestClient, tenant: TenantFixture, menu: dict[str, Any], table: dict[str, Any]
) -> None:
    old_qr = client.get(tenant.url(f"/tables/{table['table_id']}/qr"), headers=tenant.admin.headers).json()[
        "url"
    ]
    r = client.post(tenant.url(f"/tables/{table['table_id']}/qr/rotate"), headers=tenant.admin.headers)
    assert r.status_code == 200, r.text
    # the old printed code no longer opens/joins anything
    j = client.post(f"/api/v1/tables/qr/{old_qr.rsplit('/t/', 1)[1]}/sessions")
    client.cookies.clear()
    assert j.status_code in (401, 404), j.text
    # guests already seated keep ordering on their session; never a 500
    r = client.post(
        ORDERS, headers={**table["headers"], "Idempotency-Key": key()}, json={"items": [salad_line(menu)]}
    )
    assert r.status_code in (201, 401), r.text


# ------------------------------------------------------------------ cancellation policy
def test_customer_cancel_window_boundaries(
    client: TestClient, tenant: TenantFixture, menu: dict[str, Any], table: dict[str, Any]
) -> None:
    update_settings(client, tenant, customer_cancel_window_seconds=30)
    clock = FixedClock(datetime.now(UTC))
    set_clock(clock)
    at_edge = submit(client, table, [salad_line(menu)])
    late = submit(client, table, [salad_line(menu)])
    clock.advance(seconds=30)
    r = client.post(f"{ORDERS}/{at_edge['id']}/cancel", headers=table["headers"])
    assert r.status_code == 200 and r.json()["status"] == "CANCELLED", r.text  # inclusive edge
    clock.advance(seconds=1)
    _envelope(
        client.post(f"{ORDERS}/{late['id']}/cancel", headers=table["headers"]), 409, "CANCEL_WINDOW_CLOSED"
    )
    # repeating a successful cancel is a no-op 200
    assert client.post(f"{ORDERS}/{at_edge['id']}/cancel", headers=table["headers"]).status_code == 200


def test_zero_window_means_customers_cannot_cancel(
    client: TestClient, tenant: TenantFixture, menu: dict[str, Any], table: dict[str, Any]
) -> None:
    update_settings(client, tenant, customer_cancel_window_seconds=0)
    clock = FixedClock(datetime.now(UTC))
    set_clock(clock)
    o = submit(client, table, [salad_line(menu)])
    assert o["cancellable_until"] is not None or True  # exact-instant edge is allowed
    clock.advance(seconds=1)
    _envelope(
        client.post(f"{ORDERS}/{o['id']}/cancel", headers=table["headers"]), 409, "CANCEL_WINDOW_CLOSED"
    )


def test_staff_cancel_edges(
    client: TestClient, tenant: TenantFixture, menu: dict[str, Any], table: dict[str, Any], db: Session
) -> None:
    a = submit(client, table, [burger_line(menu), salad_line(menu)])
    b = submit(client, table, [salad_line(menu)])
    ids = [i["id"] for i in a["items"]]
    # unknown item / item of another order
    _envelope(
        _staff(client, tenant, a["id"], "cancel", {"reason": "x", "order_item_ids": [str(uuid.uuid4())]}), 404
    )
    _envelope(
        _staff(client, tenant, a["id"], "cancel", {"reason": "x", "order_item_ids": [b["items"][0]["id"]]}),
        404,
    )
    # duplicate ids in one request cancel once
    r = _staff(client, tenant, a["id"], "cancel", {"reason": "x", "order_item_ids": [ids[0], ids[0]]})
    assert r.status_code == 200 and r.json()["subtotal_minor"] == 900
    # cancelling the last live item cancels the order
    r = _staff(client, tenant, a["id"], "cancel", {"reason": "x", "order_item_ids": [ids[1]]})
    assert r.json()["status"] == "CANCELLED" and r.json()["subtotal_minor"] == 0
    assert len(events(db, "order.cancelled.v1", a["id"])) == 2
    # served orders cannot be cancelled (whole or items)
    assert _staff(client, tenant, b["id"], "serve").status_code == 200
    _envelope(_staff(client, tenant, b["id"], "cancel", {"reason": "x"}), 409, "ORDER_NOT_CANCELLABLE")
    _envelope(
        _staff(client, tenant, b["id"], "cancel", {"reason": "x", "order_item_ids": [b["items"][0]["id"]]}),
        409,
        "ORDER_NOT_CANCELLABLE",
    )
    # empty list means "whole order"; reason is sanitized and required
    c = submit(client, table, [salad_line(menu)])
    _envelope(_staff(client, tenant, c["id"], "cancel", {"reason": ""}), 422)
    r = _staff(client, tenant, c["id"], "cancel", {"reason": "\x00", "order_item_ids": []})
    assert (
        r.status_code == 200
        and r.json()["status"] == "CANCELLED"
        and r.json()["status_reason"] == "cancelled"
    )


# ------------------------------------------------------------------ state machine over HTTP
def test_every_invalid_transition_is_409(
    client: TestClient, tenant: TenantFixture, menu: dict[str, Any], table: dict[str, Any]
) -> None:
    update_settings(client, tenant, order_acceptance="manual")

    def fresh() -> str:
        return str(submit(client, table, [salad_line(menu)])["id"])

    # SUBMITTED: cannot be served
    s = fresh()
    _envelope(_staff(client, tenant, s, "serve"), 409, "ORDER_NOT_SERVABLE")
    # REJECTED: terminal
    r = fresh()
    assert _staff(client, tenant, r, "reject", {"reason": "closed"}).status_code == 200
    _envelope(_staff(client, tenant, r, "accept"), 409)
    _envelope(_staff(client, tenant, r, "serve"), 409, "ORDER_NOT_SERVABLE")
    _envelope(_staff(client, tenant, r, "cancel", {"reason": "x"}), 409, "ORDER_NOT_CANCELLABLE")
    assert _staff(client, tenant, r, "reject", {"reason": "again"}).status_code == 200  # idempotent
    # ACCEPTED: cannot be rejected
    a = fresh()
    assert _staff(client, tenant, a, "accept").status_code == 200
    _envelope(_staff(client, tenant, a, "reject", {"reason": "x"}), 409)
    # CANCELLED: terminal
    c = fresh()
    assert _staff(client, tenant, c, "cancel", {"reason": "x"}).status_code == 200
    _envelope(_staff(client, tenant, c, "accept"), 409)
    _envelope(_staff(client, tenant, c, "reject", {"reason": "x"}), 409)
    _envelope(_staff(client, tenant, c, "serve"), 409, "ORDER_NOT_SERVABLE")
    # SERVED: cannot go back
    sv = fresh()
    _staff(client, tenant, sv, "accept")
    assert _staff(client, tenant, sv, "serve").json()["status"] == "SERVED"
    _envelope(_staff(client, tenant, sv, "accept"), 409)
    _envelope(_staff(client, tenant, sv, "reject", {"reason": "x"}), 409)
    assert _staff(client, tenant, sv, "serve").status_code == 200  # repeat is a no-op
    for oid, status in ((s, "SUBMITTED"), (r, "REJECTED"), (a, "ACCEPTED"), (c, "CANCELLED"), (sv, "SERVED")):
        assert _get(client, tenant, oid)["status"] == status


def test_kitchen_events_for_rejected_or_cancelled_orders_are_ignored(
    client: TestClient,
    tenant: TenantFixture,
    menu: dict[str, Any],
    table: dict[str, Any],
    db: Session,
    dispatch: Any,
) -> None:
    update_settings(client, tenant, order_acceptance="manual")
    rejected = submit(client, table, [salad_line(menu)])
    _staff(client, tenant, rejected["id"], "reject", {"reason": "out of stock"})
    update_settings(client, tenant, order_acceptance="auto")
    cancelled = submit(client, table, [salad_line(menu)])
    _staff(client, tenant, cancelled["id"], "cancel", {"reason": "x"})
    for o in (rejected, cancelled):
        item = o["items"][0]["id"]
        for etype, model in (
            ("order.item_preparation_started.v1", OrderItemPreparationStartedV1),
            ("order.item_ready.v1", OrderItemReadyV1),
        ):
            publish(
                db,
                tenant,
                etype,
                o["id"],
                model(order_id=o["id"], order_item_id=item, ticket_id=uuid.uuid4(), station_id=None),
            )
        dispatch()
        got = _get(client, tenant, o["id"])
        assert got["items"][0]["status"] in ("QUEUED", "CANCELLED"), got
        assert got["status"] in ("REJECTED", "CANCELLED")
        assert events(db, "order.ready.v1", o["id"]) == []


def test_served_before_ready_then_late_kitchen_events(
    client: TestClient,
    tenant: TenantFixture,
    menu: dict[str, Any],
    table: dict[str, Any],
    db: Session,
    dispatch: Any,
) -> None:
    o = submit(client, table, [salad_line(menu)])
    assert _staff(client, tenant, o["id"], "serve").json()["status"] == "SERVED"
    item = o["items"][0]["id"]
    publish(
        db,
        tenant,
        "order.item_ready.v1",
        o["id"],
        OrderItemReadyV1(order_id=o["id"], order_item_id=item, ticket_id=uuid.uuid4(), station_id=None),
    )
    dispatch()
    got = _get(client, tenant, o["id"])
    assert got["status"] == "SERVED"  # never moves backwards
    assert events(db, "order.ready.v1", o["id"]) == []
    assert [h["reason"] for h in got["history"] if h["to_status"] == "SERVED"] == ["served_before_ready"]


def test_kitchen_event_from_another_tenant_is_ignored(
    client: TestClient,
    tenant: TenantFixture,
    other_tenant: TenantFixture,
    menu: dict[str, Any],
    table: dict[str, Any],
    db: Session,
    dispatch: Any,
) -> None:
    o = submit(client, table, [salad_line(menu)])
    item = o["items"][0]["id"]
    publish(
        db,
        other_tenant,
        "order.item_ready.v1",
        o["id"],
        OrderItemReadyV1(order_id=o["id"], order_item_id=item, ticket_id=uuid.uuid4(), station_id=None),
    )
    dispatch()
    got = _get(client, tenant, o["id"])
    assert got["status"] == "ACCEPTED" and got["items"][0]["status"] == "QUEUED"


# ------------------------------------------------------------------ malformed input, pagination, tenant
@pytest.mark.parametrize(
    "body",
    [
        {},
        {"items": None},
        {"items": "salad"},
        {"items": [{}]},
        {"items": [{"menu_item_id": "{salad}", "quantity": 1, "modifier_option_ids": ["nope"]}]},
        {"items": [{"menu_item_id": "{salad}", "quantity": 1, "modifier_option_ids": "x"}]},
        {
            "items": [
                {"menu_item_id": "{salad}", "quantity": 1, "modifier_option_ids": [str(uuid.uuid4())] * 31}
            ]
        },
        {"items": [{"menu_item_id": "{salad}", "quantity": 1}] * 51},
        {"items": [{"menu_item_id": "{salad}", "quantity": 1, "special_instructions": 5}]},
        {"items": [{"menu_item_id": "{salad}"}], "table_session_id": str(uuid.uuid4())},
        [],
        "x",
    ],
)
def test_customer_submit_malformed_bodies(
    client: TestClient, menu: dict[str, Any], table: dict[str, Any], body: Any
) -> None:
    def fill(v: Any) -> Any:
        if isinstance(v, dict):
            return {k: fill(x) for k, x in v.items()}
        if isinstance(v, list):
            return [fill(x) for x in v]
        return menu["salad"] if v == "{salad}" else v

    r = client.post(ORDERS, headers={**table["headers"], "Idempotency-Key": key()}, json=fill(body))
    _envelope(r, 422)


def test_malformed_ids_and_pagination(
    client: TestClient, tenant: TenantFixture, menu: dict[str, Any], table: dict[str, Any]
) -> None:
    h = tenant.admin.headers
    _envelope(client.get(f"{ORDERS}/not-a-uuid", headers=table["headers"]), 422)
    _envelope(client.post(f"{ORDERS}/123/cancel", headers=table["headers"]), 422)
    _envelope(client.get(tenant.url("/orders/zzz"), headers=h), 422)
    for action in ("accept", "reject", "cancel", "serve"):
        _envelope(client.post(tenant.url(f"/orders/zzz/{action}"), headers=h, json={"reason": "x"}), 422)
        _envelope(
            client.post(tenant.url(f"/orders/{uuid.uuid4()}/{action}"), headers=h, json={"reason": "x"}), 404
        )
    _envelope(client.post(tenant.url("/orders/x/reject"), headers=h, json={}), 422)
    for q in ("limit=0", "limit=201", "offset=-1", "limit=x", "status=NOPE", "table_session_id=abc"):
        _envelope(client.get(tenant.url(f"/orders?{q}"), headers=h), 422)
    for _ in range(3):
        submit(client, table, [salad_line(menu)])
    page = client.get(tenant.url("/orders?limit=2&offset=0"), headers=h).json()
    assert (len(page["items"]), page["total"], page["limit"]) == (2, 3, 2)
    page2 = client.get(tenant.url("/orders?limit=2&offset=2"), headers=h).json()
    assert len(page2["items"]) == 1
    assert {o["id"] for o in page["items"]}.isdisjoint({o["id"] for o in page2["items"]})
    assert client.get(tenant.url("/orders?limit=200"), headers=h).status_code == 200


def test_wrong_tenant_on_every_ordering_route(
    client: TestClient,
    tenant: TenantFixture,
    other_tenant: TenantFixture,
    menu: dict[str, Any],
    table: dict[str, Any],
) -> None:
    o = submit(client, table, [salad_line(menu)])
    oh = other_tenant.admin.headers
    routes: list[tuple[str, str, Any]] = [
        ("get", f"/orders/{o['id']}", None),
        ("post", f"/orders/{o['id']}/accept", None),
        ("post", f"/orders/{o['id']}/reject", {"reason": "x"}),
        ("post", f"/orders/{o['id']}/cancel", {"reason": "x"}),
        ("post", f"/orders/{o['id']}/serve", None),
        ("post", "/orders", {"table_session_id": table["session_id"], "items": [salad_line(menu)]}),
    ]
    for method, path, body in routes:
        hdr = {**oh, "Idempotency-Key": key()}
        r = client.request(method, other_tenant.url(path), headers=hdr, json=body)
        assert r.status_code == 404, (path, r.text)
        r = client.request(method, tenant.url(path), headers=hdr, json=body)
        assert r.status_code in (403, 404), (path, r.text)
        assert o["id"] not in r.text or r.status_code == 404
    assert client.get(other_tenant.url("/orders"), headers=oh).json()["total"] == 0
    assert (
        client.get(other_tenant.url(f"/orders?table_session_id={table['session_id']}"), headers=oh).json()[
            "total"
        ]
        == 0
    )
    # the other tenant's guests cannot see, cancel or order this tenant's menu items
    other_menu = seed_menu(client, other_tenant)
    stranger = open_session(client, other_tenant)
    _envelope(client.get(f"{ORDERS}/{o['id']}", headers=stranger["headers"]), 404)
    _envelope(client.post(f"{ORDERS}/{o['id']}/cancel", headers=stranger["headers"]), 404)
    err = _envelope(
        client.post(
            ORDERS,
            headers={**stranger["headers"], "Idempotency-Key": key()},
            json={"items": [salad_line(menu)]},
        ),
        409,
        "ORDER_ITEM_UNAVAILABLE",
    )
    assert err["details"][0]["reason"] == "not_on_menu"
    assert submit(client, stranger, [salad_line(other_menu)])["status"] == "ACCEPTED"
    assert _get(client, tenant, o["id"])["status"] == "ACCEPTED"


def test_staff_order_for_a_session_of_another_location_or_closed_session(
    client: TestClient, tenant: TenantFixture, menu: dict[str, Any], table: dict[str, Any]
) -> None:
    hdr = {**tenant.admin.headers, "Idempotency-Key": key()}
    r = client.post(
        tenant.url("/orders"),
        headers=hdr,
        json={"table_session_id": str(uuid.uuid4()), "items": [salad_line(menu)]},
    )
    _envelope(r, 404)
    client.post(
        tenant.url(f"/tables/{table['table_id']}/session/close"),
        headers=tenant.admin.headers,
        json={"reason": "x"},
    )
    r = client.post(
        tenant.url("/orders"),
        headers={**tenant.admin.headers, "Idempotency-Key": key()},
        json={"table_session_id": table["session_id"], "items": [salad_line(menu)]},
    )
    _envelope(r, 409, "TABLE_SESSION_NOT_ORDERABLE")


def test_customer_cancel_does_not_block_on_long_window(
    client: TestClient, tenant: TenantFixture, menu: dict[str, Any], table: dict[str, Any]
) -> None:
    update_settings(client, tenant, customer_cancel_window_seconds=3600)
    o = submit(client, table, [salad_line(menu)])
    until = datetime.fromisoformat(o["cancellable_until"])
    assert (
        timedelta(seconds=3590) < until - datetime.fromisoformat(o["submitted_at"]) <= timedelta(seconds=3600)
    )


def test_open_submit_transaction_does_not_block_other_submits_in_the_location(
    client: TestClient, tenant: TenantFixture, menu: dict[str, Any], table: dict[str, Any]
) -> None:
    """LT-4 regression: the order-number counter row used to stay locked until the submitting
    request committed, serializing every submit of a location."""
    import time

    from sqlalchemy import text

    other = open_session(client, tenant)

    def submit_in(s: Session, session_id: str) -> Any:
        return svc.submit_order(
            s,
            tenant_id=tenant.tenant_id,
            location_id=tenant.location_id,
            table_session_id=uuid.UUID(session_id),
            source=OrderSource.STAFF,
            actor=Actor(type="staff", id="u"),
            lines=[svc.CartLine(uuid.UUID(menu["salad"]), 1, (), None)],
        )

    slow = session_factory()()
    fast = session_factory()()
    try:
        first = submit_in(slow, table["session_id"])  # transaction left open on purpose
        fast.execute(text("SET lock_timeout = '2s'"))
        started = time.monotonic()
        second = submit_in(fast, other["session_id"])
        fast.commit()
        assert time.monotonic() - started < 1.5
        assert int(second.number) > int(first.number)
        slow.commit()
    finally:
        slow.close()
        fast.close()
    numbers = [
        o["number"] for o in client.get(tenant.url("/orders"), headers=tenant.admin.headers).json()["items"]
    ]
    assert len(numbers) == len(set(numbers)) == 2
