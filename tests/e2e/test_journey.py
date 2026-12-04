"""CLAUDE.md §12.5 critical journey, end to end through public HTTP APIs only.

Every module is real (no fakes except the sandbox payment provider). Inline event dispatch
makes the flow deterministic.
"""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session
from test_fixtures.plugin import StaffUser, TenantFixture

from contracts.events import validate_payload
from shared_kernel.events import OutboxRecord

pytestmark = pytest.mark.integration


def ok(r: Any, *codes: int) -> Any:
    assert r.status_code in (codes or (200, 201)), (
        f"{r.request.method} {r.request.url}: {r.status_code} {r.text}"
    )
    return r.json() if r.content else None


class Journey:
    def __init__(self, client: TestClient, tenant: TenantFixture) -> None:
        self.c = client
        self.t = tenant

    def staff(self, user: StaffUser, method: str, path: str, body: Any = None, **headers: str) -> Any:
        return self.c.request(method, self.t.url(path), headers={**user.headers, **headers}, json=body)

    def customer(self, token: str, method: str, path: str, body: Any = None, **headers: str) -> Any:
        return self.c.request(
            method, f"/api/v1/customer{path}", headers={"X-Table-Session": token, **headers}, json=body
        )


def test_critical_journey(client: TestClient, tenant: TenantFixture, db: Session) -> None:
    j = Journey(client, tenant)
    admin = tenant.admin
    manager, cook, server = tenant.staff("manager"), tenant.staff("kitchen"), tenant.staff("server")

    # settings: 8.875% sales tax, auto acceptance
    cur = ok(j.staff(admin, "GET", "/settings"))["settings"]
    cur["tax_rates"] = [{"category": "standard", "name": "Sales tax", "percent": "8.875"}]
    ok(j.staff(admin, "PUT", "/settings", cur))

    # 1. manager creates menu (with modifiers + kitchen routing) and publishes
    grill = ok(j.staff(manager, "POST", "/kitchen/stations", {"name": "Grill"}))
    cat = ok(j.staff(manager, "POST", "/menu/categories", {"name": "Mains"}))
    burger = ok(
        j.staff(
            manager,
            "POST",
            "/menu/items",
            {
                "category_id": cat["id"],
                "name": "Burger",
                "price_minor": 1250,
                "station_ids": [grill["id"]],
                "allergens": ["gluten"],
                "allergen_info_verified": True,
            },
        )
    )
    salad = ok(
        j.staff(
            manager,
            "POST",
            "/menu/items",
            {
                "category_id": cat["id"],
                "name": "Salad",
                "price_minor": 900,
            },
        )
    )
    size = ok(
        j.staff(manager, "POST", "/menu/modifier-groups", {"name": "Size", "min_select": 1, "max_select": 1})
    )
    regular = ok(j.staff(manager, "POST", f"/menu/modifier-groups/{size['id']}/options", {"name": "Regular"}))
    large = ok(
        j.staff(
            manager,
            "POST",
            f"/menu/modifier-groups/{size['id']}/options",
            {"name": "Large", "price_delta_minor": 300},
        )
    )
    ok(j.staff(manager, "PUT", f"/menu/items/{burger['id']}/modifier-groups", {"group_ids": [size["id"]]}))
    ok(j.staff(manager, "POST", "/menu/publish"))

    # 2. manager creates a table and its QR code
    table = ok(j.staff(manager, "POST", "/tables", {"label": "12", "capacity": 4}))
    qr = ok(j.staff(manager, "GET", f"/tables/{table['id']}/qr"))
    assert qr["url"].startswith("http") and "<svg" in qr["svg"]
    token = qr["url"].rsplit("/t/", 1)[1]
    assert len(token) >= 40  # high-entropy, not a sequential id

    # 3. customer scans QR and opens the correct table session
    assert client.post("/api/v1/tables/qr/not-a-real-token/sessions").status_code == 404
    opened = ok(client.post(f"/api/v1/tables/qr/{token}/sessions"), 201)
    client.cookies.clear()
    ctoken = opened["token"]
    assert opened["table_label"] == "12"
    menu = ok(j.customer(ctoken, "GET", "/menu"))
    assert "Burger" in str(menu) and "station_ids" not in str(menu)

    # 4. customer adds items with modifiers and submits (browser prices are not accepted)
    items = [
        {
            "menu_item_id": burger["id"],
            "quantity": 2,
            "modifier_option_ids": [large["id"]],
            "special_instructions": "no onions\u0000please",
        },
        {"menu_item_id": salad["id"], "quantity": 1},
    ]
    bad = j.customer(
        ctoken,
        "POST",
        "/orders",
        {"items": [{**items[1], "unit_price_minor": 1}]},
        **{"Idempotency-Key": f"k-{uuid.uuid4().hex}"},
    )
    assert bad.status_code == 422
    missing_mod = j.customer(
        ctoken,
        "POST",
        "/orders",
        {"items": [{"menu_item_id": burger["id"]}]},
        **{"Idempotency-Key": f"k-{uuid.uuid4().hex}"},
    )
    assert missing_mod.status_code == 422 and missing_mod.json()["error"]["code"] == "INVALID_MODIFIERS"
    key = f"k-{uuid.uuid4().hex}"
    order = ok(j.customer(ctoken, "POST", "/orders", {"items": items}, **{"Idempotency-Key": key}), 201)
    assert order["subtotal_minor"] == 2 * (1250 + 300) + 900 == 4000
    assert order["status"] == "ACCEPTED"  # auto acceptance

    # 5. duplicate submission does not create a duplicate order
    again = ok(j.customer(ctoken, "POST", "/orders", {"items": items}, **{"Idempotency-Key": key}), 201)
    assert again["id"] == order["id"]
    listed = ok(j.staff(server, "GET", f"/orders?table_session_id={opened['table_session_id']}"))
    assert listed["total"] == 1
    assert ok(j.staff(server, "GET", f"/tables/{table['id']}"))["status"] == "ORDERING"

    # 6. KDS receives and displays the order (burger -> Grill, salad -> default station)
    snap = ok(j.staff(cook, "GET", "/kitchen/tickets"))
    tickets = [t for t in snap["tickets"] if t["order_id"] == order["id"]]
    assert len(tickets) == 2
    grill_ticket = next(t for t in tickets if t["station_id"] == grill["id"])
    assert "\u0000" not in str(grill_ticket) and "no onions" in str(grill_ticket)
    assert j.staff(server, "POST", f"/kitchen/tickets/{grill_ticket['id']}/start").status_code == 403

    # 7. kitchen marks items preparing and ready
    for t in tickets:
        ok(j.staff(cook, "POST", f"/kitchen/tickets/{t['id']}/start"))
    assert ok(j.customer(ctoken, "GET", f"/orders/{order['id']}"))["status"] == "IN_PREPARATION"
    ok(j.staff(cook, "POST", f"/kitchen/tickets/{grill_ticket['id']}/ready"))
    assert ok(j.customer(ctoken, "GET", f"/orders/{order['id']}"))["status"] == "IN_PREPARATION"
    for t in tickets:
        ok(j.staff(cook, "POST", f"/kitchen/tickets/{t['id']}/ready"))
    assert ok(j.customer(ctoken, "GET", f"/orders/{order['id']}"))["status"] == "READY"
    serve_tasks = [
        t
        for t in ok(j.staff(server, "GET", "/tasks?status=open"))["tasks"]
        if t["kind"] == "SERVE_ORDER" and t["order_id"] == order["id"]
    ]
    assert len(serve_tasks) == 1

    # 8. staff marks order served (serve task closes automatically)
    ok(j.staff(server, "POST", f"/orders/{order['id']}/serve"))
    assert ok(j.staff(server, "GET", f"/orders/{order['id']}"))["status"] == "SERVED"
    assert not [
        t for t in ok(j.staff(server, "GET", "/tasks?status=open"))["tasks"] if t["order_id"] == order["id"]
    ]
    assert ok(j.staff(server, "GET", f"/tables/{table['id']}"))["status"] == "ACTIVE_DINING"

    # 9. customer opens bill and pays through the payment test adapter
    preview = ok(j.customer(ctoken, "GET", "/bill/preview"))
    assert preview["id"] is None and preview["total_minor"] == 4000 + 275 + 80
    bill = ok(j.customer(ctoken, "POST", "/bill"), 201)
    assert bill["total_minor"] == 4355 and bill["balance_due_minor"] == 4355
    assert ok(j.staff(server, "GET", f"/tables/{table['id']}"))["status"] == "PAYMENT_PENDING"
    late = j.customer(
        ctoken, "POST", "/orders", {"items": [items[1]]}, **{"Idempotency-Key": f"k-{uuid.uuid4().hex}"}
    )
    assert late.status_code == 409  # ordering stops once the bill is requested

    pay_key = f"k-{uuid.uuid4().hex}"
    payment = ok(
        j.customer(
            ctoken,
            "POST",
            "/payments",
            {"bill_id": bill["id"], "amount_minor": 4355, "tip_minor": 650},
            **{"Idempotency-Key": pay_key},
        ),
        201,
    )
    assert payment["status"] == "PENDING" and payment["redirect_url"]
    # redirect/return page is NOT proof of payment
    assert ok(j.customer(ctoken, "GET", f"/payments/{payment['payment_id']}"))["status"] == "PENDING"
    assert ok(j.customer(ctoken, "GET", "/bill"))["status"] == "OPEN"

    # 10. signed webhook confirms payment (fake provider signs, same verification path)
    ref = payment["redirect_url"].rsplit("/", 1)[1]
    assert (
        client.post(
            "/api/v1/payments/webhooks/fake",
            content=b'{"forged": true}',
            headers={"X-Fake-Signature": "t=1,v1=00"},
        ).status_code
        == 400
    )
    done = ok(
        client.post(f"/api/v1/payments/fake-provider/checkouts/{ref}/complete", json={"outcome": "approve"})
    )
    assert done["webhook_outcome"]
    assert ok(j.customer(ctoken, "GET", f"/payments/{payment['payment_id']}"))["status"] == "SUCCEEDED"

    # 11. bill paid; table PAID_AWAITING_CLEARANCE (not available); orders completed
    paid_bill = ok(j.customer(ctoken, "GET", "/bill"))
    assert paid_bill["status"] == "SETTLED" and paid_bill["balance_due_minor"] == 0
    assert paid_bill["tip_minor"] == 650
    assert ok(j.staff(server, "GET", f"/tables/{table['id']}"))["status"] == "PAID_AWAITING_CLEARANCE"
    assert ok(j.staff(server, "GET", f"/orders/{order['id']}"))["status"] == "COMPLETED"
    clear = [
        t
        for t in ok(j.staff(server, "GET", "/tasks?status=open"))["tasks"]
        if t["kind"] == "CLEAR_TABLE" and t["table_id"] == table["id"]
    ]
    assert len(clear) == 1 and "12" in clear[0]["title"]

    # 12. staff confirms vacancy, cleaning, availability
    ok(j.staff(server, "POST", f"/tables/{table['id']}/vacate"))
    assert j.customer(ctoken, "GET", "/session").status_code == 401  # session closed
    clean = [
        t
        for t in ok(j.staff(server, "GET", "/tasks?status=open"))["tasks"]
        if t["kind"] == "CLEAN_TABLE" and t["table_id"] == table["id"]
    ]
    assert len(clean) == 1
    ok(j.staff(server, "POST", f"/tables/{table['id']}/cleaning/start"))
    ok(j.staff(server, "POST", f"/tasks/{clean[0]['id']}/claim"))
    ok(j.staff(server, "POST", f"/tasks/{clean[0]['id']}/start"))
    ok(j.staff(server, "POST", f"/tasks/{clean[0]['id']}/complete"))
    assert ok(j.staff(server, "GET", f"/tables/{table['id']}"))["status"] == "AVAILABLE"
    assert not [
        t for t in ok(j.staff(server, "GET", "/tasks?status=open"))["tasks"] if t["table_id"] == table["id"]
    ]
    # the next guest gets a fresh session
    fresh = ok(client.post(f"/api/v1/tables/qr/{token}/sessions"), 201)
    client.cookies.clear()
    assert fresh["table_session_id"] != opened["table_session_id"]

    # 13. manager sees the correct sales and payment report
    sales = ok(j.staff(manager, "GET", "/reports/sales"))
    assert sales["totals"]["orders_count"] == 1 and sales["totals"]["net_sales_minor"] == 4000
    assert sales["totals"]["items_sold"] == 3
    pay = ok(j.staff(manager, "GET", "/reports/payments"))
    assert pay["amount_minor"] == 4355 and pay["tips_minor"] == 650 and pay["bills_settled_count"] == 1
    assert j.staff(cook, "GET", "/reports/sales").status_code == 403

    # every event emitted for this tenant matches its versioned contract
    rows = db.execute(select(OutboxRecord).where(OutboxRecord.tenant_id == tenant.tenant_id)).scalars().all()
    types = {r.event_type for r in rows}
    for r in rows:
        validate_payload(r.event_type, r.envelope["payload"])
    assert {
        "order.submitted.v1",
        "order.ready.v1",
        "order.served.v1",
        "bill.created.v1",
        "bill.settled.v1",
        "payment.succeeded.v1",
        "table.payment_completed.v1",
        "table.vacated.v1",
        "table.available.v1",
        "task.completed.v1",
    } <= types
    succeeded = [r for r in rows if r.event_type == "payment.succeeded.v1"]
    assert len(succeeded) == 1
    assert "4111" not in str([r.envelope for r in rows])  # no card data anywhere
