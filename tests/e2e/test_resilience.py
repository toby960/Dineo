"""CLAUDE.md §12.6 failure and resilience scenarios across modules (API level).

Scenarios covered elsewhere (unit/integration): rollback → no phantom event and redelivery
after crash (packages/shared_kernel/tests), duplicate webhook (payments), notification retry
without duplicates (notifications), KDS snapshot resync (kitchen).
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient
from test_fixtures.plugin import TenantFixture

pytestmark = pytest.mark.integration


def ok(r: Any, *codes: int) -> Any:
    assert r.status_code in (codes or (200, 201)), (
        f"{r.request.method} {r.request.url}: {r.status_code} {r.text}"
    )
    return r.json() if r.content else None


def _post(c: TestClient, t: TenantFixture, path: str, body: Any = None) -> Any:
    return ok(c.post(t.url(path), headers=t.admin.headers, json=body))


def _setup_dining_table(c: TestClient, t: TenantFixture) -> dict[str, Any]:
    """Published menu, a table with an open session, one served order and a requested bill."""
    cat = _post(c, t, "/menu/categories", {"name": f"Food {uuid.uuid4().hex[:6]}"})
    item = _post(c, t, "/menu/items", {"category_id": cat["id"], "name": "Soup", "price_minor": 700})
    _post(c, t, "/menu/publish")
    table = _post(c, t, "/tables", {"label": f"R{uuid.uuid4().hex[:4]}", "capacity": 2})
    qr = ok(c.get(t.url(f"/tables/{table['id']}/qr"), headers=t.admin.headers))["url"]
    sess = ok(c.post(f"/api/v1/tables/qr/{qr.rsplit('/t/', 1)[1]}/sessions"), 201)
    c.cookies.clear()
    h = {"X-Table-Session": sess["token"]}
    order = ok(
        c.post(
            "/api/v1/customer/orders",
            headers={**h, "Idempotency-Key": f"k-{uuid.uuid4().hex}"},
            json={"items": [{"menu_item_id": item["id"]}]},
        ),
        201,
    )
    ok(c.post(t.url(f"/orders/{order['id']}/serve"), headers=t.admin.headers))
    bill = ok(c.post("/api/v1/customer/bill", headers=h), 201)
    ticket = next(
        x
        for x in ok(c.get(t.url("/kitchen/tickets?view=recent"), headers=t.admin.headers))["tickets"]
        + ok(c.get(t.url("/kitchen/tickets"), headers=t.admin.headers))["tickets"]
        if x["order_id"] == order["id"]
    )
    return {
        "item": item,
        "table": table,
        "session": sess,
        "headers": h,
        "order": order,
        "bill": bill,
        "ticket": ticket,
    }


@pytest.fixture
def provider() -> Iterator[Any]:
    from modules.payments.infrastructure.adapters import fake_gateway

    fake_gateway.controls.reset()
    try:
        yield fake_gateway.controls
    finally:
        fake_gateway.controls.reset()


def test_payment_provider_outage_never_false_success_and_cash_fallback(
    client: TestClient, tenant: TenantFixture, provider: Any
) -> None:
    s = _setup_dining_table(client, tenant)
    provider.outage = True
    r = client.post(
        "/api/v1/customer/payments",
        headers={**s["headers"], "Idempotency-Key": f"k-{uuid.uuid4().hex}"},
        json={"bill_id": s["bill"]["id"], "amount_minor": s["bill"]["total_minor"]},
    )
    assert r.status_code == 503 and r.json()["error"]["code"] == "PROVIDER_UNAVAILABLE"
    bill = ok(client.get("/api/v1/customer/bill", headers=s["headers"]))
    assert bill["status"] == "OPEN" and bill["balance_due_minor"] == s["bill"]["total_minor"]
    table = ok(client.get(tenant.url(f"/tables/{s['table']['id']}"), headers=tenant.admin.headers))
    assert table["status"] == "PAYMENT_PENDING"

    # human fallback: cashier records a cash payment (audited, idempotent)
    cashier = tenant.staff("cashier")
    h = {**cashier.headers, "Idempotency-Key": f"k-{uuid.uuid4().hex}"}
    body = {"amount_minor": s["bill"]["total_minor"], "tip_minor": 0, "method": "cash"}
    p1 = ok(client.post(tenant.url(f"/bills/{s['bill']['id']}/manual-payments"), headers=h, json=body), 201)
    p2 = ok(client.post(tenant.url(f"/bills/{s['bill']['id']}/manual-payments"), headers=h, json=body), 201)
    assert p1["payment_id"] == p2["payment_id"] and p1["status"] == "SUCCEEDED"
    assert ok(client.get("/api/v1/customer/bill", headers=s["headers"]))["status"] == "SETTLED"
    table = ok(client.get(tenant.url(f"/tables/{s['table']['id']}"), headers=tenant.admin.headers))
    assert table["status"] == "PAID_AWAITING_CLEARANCE"
    server = tenant.staff("server")
    r = client.post(
        tenant.url(f"/bills/{s['bill']['id']}/manual-payments"),
        headers={**server.headers, "Idempotency-Key": f"k-{uuid.uuid4().hex}"},
        json=body,
    )
    assert r.status_code == 403


def test_declined_payment_leaves_bill_unpaid_and_retry_works(
    client: TestClient, tenant: TenantFixture, provider: Any
) -> None:
    s = _setup_dining_table(client, tenant)
    total = s["bill"]["total_minor"]

    def pay(outcome: str) -> dict[str, Any]:
        p = ok(
            client.post(
                "/api/v1/customer/payments",
                headers={**s["headers"], "Idempotency-Key": f"k-{uuid.uuid4().hex}"},
                json={"bill_id": s["bill"]["id"], "amount_minor": total},
            ),
            201,
        )
        ref = p["redirect_url"].rsplit("/", 1)[1]
        ok(client.post(f"/api/v1/payments/fake-provider/checkouts/{ref}/complete", json={"outcome": outcome}))
        return dict(ok(client.get(f"/api/v1/customer/payments/{p['payment_id']}", headers=s["headers"])))

    assert pay("decline")["status"] == "FAILED"
    assert ok(client.get("/api/v1/customer/bill", headers=s["headers"]))["status"] == "OPEN"
    assert pay("approve")["status"] == "SUCCEEDED"
    assert ok(client.get("/api/v1/customer/bill", headers=s["headers"]))["status"] == "SETTLED"


def test_tenant_a_cannot_access_tenant_b_resources(
    client: TestClient, tenant: TenantFixture, other_tenant: TenantFixture
) -> None:
    victim = _setup_dining_table(client, tenant)
    attacker = other_tenant.admin.headers

    # 1) attacker addresses the victim's location directly
    for path in [
        "/menu/draft",
        "/tables",
        "/orders",
        "/bills",
        "/payments",
        "/tasks",
        "/kitchen/tickets",
        "/reports/sales",
        "/notifications",
        "/settings",
    ]:
        r = client.get(tenant.url(path), headers=attacker)
        assert r.status_code == 404, (path, r.status_code)

    # 2) attacker uses its OWN location but the victim's resource ids
    for path in [
        f"/tables/{victim['table']['id']}",
        f"/orders/{victim['order']['id']}",
        f"/bills/{victim['bill']['id']}",
        f"/menu/items/{victim['item']['id']}",
        f"/tables/{victim['table']['id']}/qr",
    ]:
        r = client.get(other_tenant.url(path), headers=attacker)
        assert r.status_code == 404, (path, r.status_code)
    for path in [
        f"/orders/{victim['order']['id']}/serve",
        f"/tables/{victim['table']['id']}/vacate",
        f"/kitchen/tickets/{victim['ticket']['id']}/ready",
    ]:
        r = client.post(other_tenant.url(path), headers=attacker)
        assert r.status_code == 404, (path, r.status_code)
    r = client.post(
        other_tenant.url(f"/bills/{victim['bill']['id']}/discounts"),
        headers=attacker,
        json={"kind": "percent", "percent": "100", "reason": "x"},
    )
    assert r.status_code == 404

    # 3) a customer at another restaurant cannot pay or read the victim's bill/orders
    other = _setup_dining_table(client, other_tenant)
    r = client.post(
        "/api/v1/customer/payments",
        headers={**other["headers"], "Idempotency-Key": f"k-{uuid.uuid4().hex}"},
        json={"bill_id": victim["bill"]["id"], "amount_minor": 100},
    )
    assert r.status_code == 404
    r = client.get(f"/api/v1/customer/orders/{victim['order']['id']}", headers=other["headers"])
    assert r.status_code == 404
    assert victim["order"]["id"] not in str(
        ok(client.get("/api/v1/customer/orders", headers=other["headers"]))
    )


def test_customer_cannot_see_other_table_sessions_in_same_restaurant(
    client: TestClient, tenant: TenantFixture
) -> None:
    a = _setup_dining_table(client, tenant)
    b = _setup_dining_table(client, tenant)
    assert client.get(f"/api/v1/customer/orders/{a['order']['id']}", headers=b["headers"]).status_code == 404
    r = client.post(
        "/api/v1/customer/payments",
        headers={**b["headers"], "Idempotency-Key": f"k-{uuid.uuid4().hex}"},
        json={"bill_id": a["bill"]["id"], "amount_minor": 100},
    )
    assert r.status_code == 404
    assert ok(client.get("/api/v1/customer/bill", headers=b["headers"]))["id"] == b["bill"]["id"]


def test_forged_or_tampered_customer_token_rejected(client: TestClient, tenant: TenantFixture) -> None:
    s = _setup_dining_table(client, tenant)
    tok = s["headers"]["X-Table-Session"]
    for bad in [tok[:-2] + ("AA" if not tok.endswith("AA") else "BB"), "garbage", tenant.admin.token]:
        assert client.get("/api/v1/customer/bill", headers={"X-Table-Session": bad}).status_code == 401
