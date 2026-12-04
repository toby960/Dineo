"""QA workstream B: billing edge cases through the real stack (menu, tables, ordering, payments).

Covers half-cent tax rounding, inclusive tax + service charge + discount + tip, multiple
orders, orders after the bill, partial/over/concurrent payments, refunds larger than paid,
snapshot immutability, money changes after settlement (audited), malformed input, pagination,
wrong tenant on every route and outbox atomicity.
"""

from __future__ import annotations

import threading
import uuid
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session
from test_fixtures.plugin import TenantFixture

from contracts.events import PaymentSucceededV1
from modules.billing.application import services as billing_svc
from modules.billing.tests.support import events, open_session, order, post, publish, update_settings
from shared_kernel.audit import AuditRecord
from shared_kernel.db import session_factory
from shared_kernel.events import Actor, OutboxRecord

pytestmark = pytest.mark.integration

BILL = "/api/v1/customer/bill"
PAY = "/api/v1/customer/payments"


def _menu(client: TestClient, tenant: TenantFixture, **prices: tuple[int, str]) -> dict[str, str]:
    cat = post(client, tenant, "/menu/categories", {"name": "Food"})
    out = {}
    for name, (price, tax_cat) in prices.items():
        item = post(
            client,
            tenant,
            "/menu/items",
            {"category_id": cat["id"], "name": name, "price_minor": price, "tax_category": tax_cat},
        )
        out[name] = item["id"]
    post(client, tenant, "/menu/publish")
    return out


def _bill(client: TestClient, table: dict[str, Any], expect: int = 201) -> dict[str, Any]:
    r = client.post(BILL, headers=table["headers"])
    assert r.status_code == expect, r.text
    return dict(r.json())


def _staff_bill(client: TestClient, tenant: TenantFixture, bill_id: str) -> dict[str, Any]:
    r = client.get(tenant.url(f"/bills/{bill_id}"), headers=tenant.admin.headers)
    assert r.status_code == 200, r.text
    return dict(r.json())


def _audits(db: Session, action: str, resource_id: str) -> list[AuditRecord]:
    db.rollback()
    return list(
        db.execute(
            select(AuditRecord).where(AuditRecord.action == action, AuditRecord.resource_id == resource_id)
        ).scalars()
    )


def _pay_online(client: TestClient, table: dict[str, Any], bill_id: str, amount: int, tip: int = 0) -> Any:
    return client.post(
        PAY,
        headers={**table["headers"], "Idempotency-Key": f"key-{uuid.uuid4().hex}"},
        json={"bill_id": bill_id, "amount_minor": amount, "tip_minor": tip},
    )


def _approve(client: TestClient, created: dict[str, Any]) -> None:
    ref = created["redirect_url"].rsplit("/", 1)[1]
    r = client.post(f"/api/v1/payments/fake-provider/checkouts/{ref}/complete", json={"outcome": "approve"})
    assert r.status_code == 200 and r.json()["webhook_outcome"] == "succeeded", r.text


def _cash(client: TestClient, tenant: TenantFixture, bill_id: str, amount: int, tip: int = 0) -> Any:
    return client.post(
        tenant.url(f"/bills/{bill_id}/manual-payments"),
        headers={**tenant.admin.headers, "Idempotency-Key": f"key-{uuid.uuid4().hex}"},
        json={"amount_minor": amount, "tip_minor": tip, "method": "cash"},
    )


def _assert_envelope(r: Any, status: int) -> dict[str, Any]:
    assert r.status_code == status, r.text
    err = r.json()["error"]
    assert err["code"] and err["message"] and isinstance(err["details"], list)
    assert err["correlation_id"]
    return dict(err)


# ------------------------------------------------------------------ tax rounding & ordering
def test_half_cent_rounding_exclusive_per_line(client: TestClient, tenant: TenantFixture) -> None:
    update_settings(
        client,
        tenant,
        tax_rates=[
            {"category": "standard", "name": "VAT", "percent": "5"},
            {"category": "reduced", "name": "R", "percent": "8.875"},
        ],
    )
    m = _menu(client, tenant, up=(1010, "standard"), down=(1009, "standard"), odd=(1000, "reduced"))
    table = open_session(client, tenant)
    order(client, table, (m["up"], 1), (m["down"], 1), (m["odd"], 1))
    b = _bill(client, table)
    # 50.5 -> 51, 50.45 -> 50, 88.75 -> 89 (per line, half-up)
    assert [ln["tax_minor"] for ln in b["lines"]] == [51, 50, 89]
    assert (b["subtotal_minor"], b["tax_minor"], b["total_minor"]) == (3019, 190, 3209)
    assert {t["category"]: t["tax_minor"] for t in b["taxes"]} == {"standard": 101, "reduced": 89}


def test_inclusive_tax_service_charge_discount_and_tip(
    client: TestClient, tenant: TenantFixture, db: Session
) -> None:
    update_settings(
        client,
        tenant,
        prices_include_tax=True,
        tax_rates=[{"category": "standard", "name": "VAT", "percent": "20"}],
        service_charge_percent="12.5",
        service_charge_taxable=True,
    )
    m = _menu(client, tenant, meal=(1999, "standard"))
    table = open_session(client, tenant)
    order(client, table, (m["meal"], 3))  # 5997
    b = _bill(client, table)
    r = client.post(
        tenant.url(f"/bills/{b['id']}/discounts"),
        headers=tenant.admin.headers,
        json={"kind": "amount", "amount_minor": 997, "reason": "voucher"},
    )
    assert r.status_code == 201, r.text
    b = r.json()
    # net 5000; service 625; inclusive tax: 5000*20/120 = 833.33 -> 833, 625*20/120 = 104.17 -> 104
    assert (b["subtotal_minor"], b["discount_minor"], b["service_charge_minor"]) == (5997, 997, 625)
    assert (b["tax_minor"], b["tax_included"], b["total_minor"]) == (937, True, 5625)
    created = _pay_online(client, table, b["id"], 5625, tip=500)
    assert created.status_code == 201, created.text
    _approve(client, created.json())
    final = _staff_bill(client, tenant, b["id"])
    # the tip is recorded on the bill but never part of its total or balance
    assert (final["status"], final["total_minor"], final["paid_minor"], final["tip_minor"]) == (
        "SETTLED",
        5625,
        5625,
        500,
    )
    assert final["balance_due_minor"] == 0 and final["overpaid_minor"] == 0


# ------------------------------------------------------------------ multiple orders & late orders
def test_bill_of_multiple_orders_and_no_order_after_the_bill(
    client: TestClient, tenant: TenantFixture, db: Session
) -> None:
    m = _menu(client, tenant, a=(500, "standard"), b=(700, "standard"))
    table = open_session(client, tenant)
    o1 = order(client, table, (m["a"], 2))
    o2 = order(client, table, (m["b"], 1), (m["a"], 1))
    bill = _bill(client, table)
    assert bill["total_minor"] == 2200
    assert [ln["order_id"] for ln in bill["lines"]] == [o1["id"], o2["id"], o2["id"]]
    # once the bill exists the table stops taking orders: customer and staff
    r = client.post(
        "/api/v1/customer/orders",
        headers={**table["headers"], "Idempotency-Key": f"key-{uuid.uuid4().hex}"},
        json={"items": [{"menu_item_id": m["a"], "quantity": 1}]},
    )
    assert r.status_code == 409 and r.json()["error"]["code"] == "TABLE_SESSION_NOT_ORDERABLE"
    r = client.post(
        tenant.url("/orders"),
        headers={**tenant.admin.headers, "Idempotency-Key": f"key-{uuid.uuid4().hex}"},
        json={"table_session_id": table["session_id"], "items": [{"menu_item_id": m["a"], "quantity": 1}]},
    )
    assert r.status_code == 409 and r.json()["error"]["code"] == "TABLE_SESSION_NOT_ORDERABLE"
    assert _staff_bill(client, tenant, bill["id"])["total_minor"] == 2200


def test_table_stops_taking_orders_in_the_bill_transaction_not_when_the_event_arrives(
    client: TestClient, tenant: TenantFixture
) -> None:
    """Gap: bill opened, bill.created not yet consumed by tables. An order accepted there could
    be settled unbilled (cash for the shown total). The table must close to orders atomically."""
    m = _menu(client, tenant, a=(500, "standard"))
    table = open_session(client, tenant)
    order(client, table, (m["a"], 1))
    with session_factory()() as s:  # no HTTP request => no inline dispatch of bill.created
        billing_svc.create_or_get_bill(
            s,
            tenant_id=tenant.tenant_id,
            location_id=tenant.location_id,
            table_session_id=uuid.UUID(table["session_id"]),
            actor=Actor.system("test"),
        )
        s.commit()
    r = client.post(
        "/api/v1/customer/orders",
        headers={**table["headers"], "Idempotency-Key": f"key-{uuid.uuid4().hex}"},
        json={"items": [{"menu_item_id": m["a"], "quantity": 1}]},
    )
    assert r.status_code == 409 and r.json()["error"]["code"] == "TABLE_SESSION_NOT_ORDERABLE"


# ------------------------------------------------------------------ partial / over / concurrent payments
def test_partial_payments_then_overpayment_is_blocked(client: TestClient, tenant: TenantFixture) -> None:
    m = _menu(client, tenant, a=(1001, "standard"))
    table = open_session(client, tenant)
    order(client, table, (m["a"], 3))  # 3003
    bill = _bill(client, table)
    first = _pay_online(client, table, bill["id"], 1001)
    assert first.status_code == 201
    _approve(client, first.json())
    b = _staff_bill(client, tenant, bill["id"])
    assert (b["status"], b["paid_minor"], b["balance_due_minor"]) == ("PARTIALLY_PAID", 1001, 2002)
    too_much = _pay_online(client, table, bill["id"], 2003)
    assert _assert_envelope(too_much, 409)["code"] == "AMOUNT_EXCEEDS_BALANCE"
    assert _cash(client, tenant, bill["id"], 2003).status_code == 409
    assert _cash(client, tenant, bill["id"], 2002).status_code == 201
    b = _staff_bill(client, tenant, bill["id"])
    assert (b["status"], b["paid_minor"], b["balance_due_minor"], b["overpaid_minor"]) == (
        "SETTLED",
        3003,
        0,
        0,
    )
    # settled bills cannot be paid again
    assert _assert_envelope(_cash(client, tenant, bill["id"], 1), 409)["code"] == "BILL_NOT_PAYABLE"


@pytest.mark.parametrize("kind", ["online", "cash"])
def test_concurrent_payments_race_for_the_last_balance(
    client: TestClient, tenant: TenantFixture, db: Session, kind: str
) -> None:
    m = _menu(client, tenant, a=(2500, "standard"))
    table = open_session(client, tenant)
    order(client, table, (m["a"], 2))
    bill = _bill(client, table)
    first = _cash(client, tenant, bill["id"], 1000)
    assert first.status_code == 201
    # 4000 left; N racers each try to pay all of it
    n = 6
    barrier = threading.Barrier(n)
    results: list[Any] = []

    def go() -> None:
        barrier.wait()
        if kind == "online":
            results.append(_pay_online(client, table, bill["id"], 4000))
        else:
            results.append(_cash(client, tenant, bill["id"], 4000))

    threads = [threading.Thread(target=go) for _ in range(n)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    codes = sorted(r.status_code for r in results)
    assert codes == [201] + [409] * (n - 1), [r.text for r in results]
    for r in results:
        if r.status_code == 409:
            assert r.json()["error"]["code"] == "AMOUNT_EXCEEDS_BALANCE"
    if kind == "online":
        _approve(client, next(r for r in results if r.status_code == 201).json())
    b = _staff_bill(client, tenant, bill["id"])
    assert (b["status"], b["paid_minor"], b["overpaid_minor"]) == ("SETTLED", 5000, 0)
    assert len(events(db, "bill.settled.v1", bill["id"])) == 1


def test_concurrent_success_events_applied_exactly_once_each(
    client: TestClient, tenant: TenantFixture, db: Session
) -> None:
    """Two consumers apply different payments (and one duplicate) to the same bill at once in
    separate DB sessions: the sum is exact and bill.settled is emitted once."""
    m = _menu(client, tenant, a=(1500, "standard"))
    table = open_session(client, tenant)
    order(client, table, (m["a"], 2))
    bill = _bill(client, table)
    p1, p2 = uuid.uuid4(), uuid.uuid4()

    def payload(pid: uuid.UUID, amount: int) -> PaymentSucceededV1:
        return PaymentSucceededV1(
            payment_id=pid,
            bill_id=uuid.UUID(bill["id"]),
            table_session_id=uuid.UUID(bill["table_session_id"]),
            amount_minor=amount,
            tip_minor=0,
            currency="USD",
            provider="fake",
            provider_reference=f"r-{pid.hex[:6]}",
            method="card",
        )

    jobs = [payload(p1, 1500), payload(p2, 1500), payload(p1, 1500)]
    barrier = threading.Barrier(len(jobs))
    errors: list[BaseException] = []

    def apply(p: PaymentSucceededV1) -> None:
        s = session_factory()()
        try:
            barrier.wait()
            billing_svc.apply_payment(s, tenant.tenant_id, p, Actor.system("test"))
            s.commit()
        except BaseException as exc:  # unique violation of the duplicate is acceptable
            s.rollback()
            errors.append(exc)
        finally:
            s.close()

    threads = [threading.Thread(target=apply, args=(p,)) for p in jobs]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert not errors, errors
    b = _staff_bill(client, tenant, bill["id"])
    assert (b["status"], b["paid_minor"]) == ("SETTLED", 3000)
    assert len(events(db, "bill.settled.v1", bill["id"])) == 1


# ------------------------------------------------------------------ refunds
def test_refund_larger_than_paid_is_rejected_and_bill_never_reopens(
    client: TestClient, tenant: TenantFixture, db: Session
) -> None:
    m = _menu(client, tenant, a=(1000, "standard"))
    table = open_session(client, tenant)
    order(client, table, (m["a"], 1))
    bill = _bill(client, table)
    pay = _cash(client, tenant, bill["id"], 1000, tip=100)
    assert pay.status_code == 201
    pid = pay.json()["payment_id"]
    url = tenant.url(f"/payments/{pid}/refunds")
    hdr = {**tenant.admin.headers, "Idempotency-Key": f"key-{uuid.uuid4().hex}"}
    r = client.post(url, headers=hdr, json={"amount_minor": 1101, "reason": "x"})
    assert _assert_envelope(r, 409)["code"] == "REFUND_EXCEEDS_REFUNDABLE"
    for amount in (600, 500):
        r = client.post(
            url,
            headers={**tenant.admin.headers, "Idempotency-Key": f"key-{uuid.uuid4().hex}"},
            json={"amount_minor": amount, "reason": "x"},
        )
        assert r.status_code == 201, r.text
    r = client.post(
        url,
        headers={**tenant.admin.headers, "Idempotency-Key": f"key-{uuid.uuid4().hex}"},
        json={"amount_minor": 1, "reason": "x"},
    )
    assert r.status_code == 409  # fully refunded: PAYMENT_NOT_REFUNDABLE
    b = _staff_bill(client, tenant, bill["id"])
    assert (b["status"], b["paid_minor"], b["refunded_minor"], b["balance_due_minor"]) == (
        "SETTLED",
        1000,
        1100,
        0,
    )


# ------------------------------------------------------------------ immutability & settings versioning
def test_settled_bill_is_an_immutable_snapshot(
    client: TestClient, tenant: TenantFixture, db: Session
) -> None:
    update_settings(client, tenant, tax_rates=[{"category": "standard", "name": "VAT", "percent": "10"}])
    m = _menu(client, tenant, a=(1000, "standard"))
    table = open_session(client, tenant)
    order(client, table, (m["a"], 1))
    bill = _bill(client, table)
    assert _cash(client, tenant, bill["id"], 1100).status_code == 201
    before = _staff_bill(client, tenant, bill["id"])
    # change tax, service charge and the menu price afterwards
    update_settings(
        client,
        tenant,
        tax_rates=[{"category": "standard", "name": "VAT", "percent": "25"}],
        service_charge_percent="15",
    )
    r = client.patch(
        tenant.url(f"/menu/items/{m['a']}"), headers=tenant.admin.headers, json={"price_minor": 5}
    )
    assert r.status_code in (200, 404, 405), r.text
    billing_svc.on_orders_changed(
        db, tenant.tenant_id, uuid.UUID(table["session_id"]), Actor.system("t"), "order.cancelled"
    )
    db.commit()
    after = _staff_bill(client, tenant, bill["id"])
    assert after == before


def test_open_bill_recalculation_uses_its_settings_version(
    client: TestClient, tenant: TenantFixture, db: Session
) -> None:
    update_settings(client, tenant, tax_rates=[{"category": "standard", "name": "VAT", "percent": "10"}])
    m = _menu(client, tenant, a=(1000, "standard"))
    table = open_session(client, tenant)
    o1 = order(client, table, (m["a"], 1))
    order(client, table, (m["a"], 1))
    bill = _bill(client, table)
    assert bill["total_minor"] == 2200
    update_settings(client, tenant, tax_rates=[{"category": "standard", "name": "VAT", "percent": "50"}])
    r = client.post(
        tenant.url(f"/orders/{o1['id']}/cancel"), headers=tenant.admin.headers, json={"reason": "x"}
    )
    assert r.status_code == 200
    b = _staff_bill(client, tenant, bill["id"])
    assert (b["total_minor"], b["settings_version"]) == (1100, bill["settings_version"])


# ------------------------------------------------------------------ money changes after payment are flagged
def test_cancel_after_settlement_is_audited_for_refund(
    client: TestClient, tenant: TenantFixture, db: Session
) -> None:
    m = _menu(client, tenant, a=(1000, "standard"))
    table = open_session(client, tenant)
    o = order(client, table, (m["a"], 1))  # auto-accepted, not served yet
    bill = _bill(client, table)
    assert _cash(client, tenant, bill["id"], 1000).status_code == 201
    r = client.post(
        tenant.url(f"/orders/{o['id']}/cancel"), headers=tenant.admin.headers, json={"reason": "x"}
    )
    assert r.status_code == 200, r.text
    b = _staff_bill(client, tenant, bill["id"])
    assert (b["status"], b["total_minor"], b["paid_minor"]) == ("SETTLED", 1000, 1000)  # snapshot kept
    audits = _audits(db, "bill.order_changed_after_settlement", bill["id"])
    assert len(audits) == 1 and audits[0].details["change"] == "order.cancelled"


def test_cancel_on_partially_paid_bill_that_becomes_overpaid_is_audited(
    client: TestClient, tenant: TenantFixture, db: Session
) -> None:
    m = _menu(client, tenant, a=(1000, "standard"), b=(3000, "standard"))
    table = open_session(client, tenant)
    order(client, table, (m["a"], 1))
    big = order(client, table, (m["b"], 1))
    bill = _bill(client, table)
    assert _cash(client, tenant, bill["id"], 2000).status_code == 201
    r = client.post(
        tenant.url(f"/orders/{big['id']}/cancel"), headers=tenant.admin.headers, json={"reason": "x"}
    )
    assert r.status_code == 200
    b = _staff_bill(client, tenant, bill["id"])
    assert (b["status"], b["total_minor"], b["paid_minor"], b["overpaid_minor"]) == (
        "SETTLED",
        1000,
        2000,
        1000,
    )
    audits = _audits(db, "bill.overpayment", bill["id"])
    assert audits and audits[-1].details["overpaid_minor"] == 1000
    assert len(events(db, "bill.settled.v1", bill["id"])) == 1


# ------------------------------------------------------------------ input validation & envelope
@pytest.mark.parametrize(
    "body",
    [
        {"kind": "amount", "amount_minor": 10**19, "reason": "x"},
        {"kind": "amount", "amount_minor": 10**13, "reason": "x"},
        {"kind": "amount", "amount_minor": 1.5, "reason": "x"},
        {"kind": "amount", "amount_minor": "abc", "reason": "x"},
        {"kind": "percent", "percent": "NaN", "reason": "x"},
        {"kind": "percent", "percent": "Infinity", "reason": "x"},
        {"kind": "percent", "percent": "1e3", "reason": "x"},
        {"kind": "percent", "percent": "0.00001", "reason": "x"},
        {"kind": "percent", "percent": "-1", "reason": "x"},
        {"kind": "percent", "percent": "10", "reason": "\x00"},
        {"kind": "percent", "percent": "10", "reason": " \u200b\t "},
        {"kind": "percent", "percent": "10", "reason": "x" * 201},
        {"kind": "percent", "percent": "10", "reason": "x", "extra": 1},
        {"kind": "percent", "percent": "10"},
        [],
        "x",
    ],
)
def test_discount_malformed_input_never_500(client: TestClient, tenant: TenantFixture, body: Any) -> None:
    m = _menu(client, tenant, a=(1000, "standard"))
    table = open_session(client, tenant)
    order(client, table, (m["a"], 1))
    bill = _bill(client, table)
    r = client.post(tenant.url(f"/bills/{bill['id']}/discounts"), headers=tenant.admin.headers, json=body)
    _assert_envelope(r, 422)
    assert _staff_bill(client, tenant, bill["id"])["discount_minor"] == 0


def test_discount_reason_is_sanitized(client: TestClient, tenant: TenantFixture, db: Session) -> None:
    m = _menu(client, tenant, a=(1000, "standard"))
    table = open_session(client, tenant)
    order(client, table, (m["a"], 1))
    bill = _bill(client, table)
    r = client.post(
        tenant.url(f"/bills/{bill['id']}/discounts"),
        headers=tenant.admin.headers,
        json={
            "kind": "percent",
            "percent": "10",
            "reason": "  <b>VIP</b>\t\u05e9\u05dc\u05d5\u05dd\x00 🎉 \u200b ",
        },
    )
    assert r.status_code == 201, r.text
    assert r.json()["discounts"][0]["reason"] == "<b>VIP</b> \u05e9\u05dc\u05d5\u05dd 🎉"


@pytest.mark.parametrize("parts", [0, 1, 21, -3, 10**30, 2.5, None, "two"])
def test_split_invalid_parts(client: TestClient, tenant: TenantFixture, parts: Any) -> None:
    m = _menu(client, tenant, a=(1000, "standard"))
    table = open_session(client, tenant)
    order(client, table, (m["a"], 1))
    _bill(client, table)
    r = client.post(f"{BILL}/split", headers=table["headers"], json={"mode": "equal", "parts": parts})
    _assert_envelope(r, 422)


def test_malformed_ids_pagination_and_wrong_tenant_on_every_route(
    client: TestClient, tenant: TenantFixture, other_tenant: TenantFixture
) -> None:
    m = _menu(client, tenant, a=(1000, "standard"))
    table = open_session(client, tenant)
    order(client, table, (m["a"], 1))
    bill = _bill(client, table)
    h = tenant.admin.headers
    # malformed path ids / query params → 422 envelope, never 500
    _assert_envelope(client.get(tenant.url("/bills/not-a-uuid"), headers=h), 422)
    _assert_envelope(client.post(tenant.url("/table-sessions/zzz/bill"), headers=h), 422)
    _assert_envelope(
        client.post(
            tenant.url("/bills/1/discounts"),
            headers=h,
            json={"kind": "amount", "amount_minor": 1, "reason": "x"},
        ),
        422,
    )
    for q in ("limit=0", "limit=201", "limit=-1", "offset=-1", "limit=abc", "status=BOGUS"):
        _assert_envelope(client.get(tenant.url(f"/bills?{q}"), headers=h), 422)
    page = client.get(tenant.url("/bills?limit=200&offset=0&status=open,PARTIALLY_PAID"), headers=h).json()
    assert page["limit"] == 200 and page["total"] == 1
    assert client.get(tenant.url("/bills?offset=5"), headers=h).json()["items"] == []
    # wrong tenant, every staff route: 404 (or 403 for a foreign location), never data
    oh = other_tenant.admin.headers
    for method, path, body in (
        ("get", f"/bills/{bill['id']}", None),
        ("post", f"/bills/{bill['id']}/discounts", {"kind": "amount", "amount_minor": 1, "reason": "x"}),
        ("post", f"/table-sessions/{table['session_id']}/bill", None),
    ):
        r = client.request(method, other_tenant.url(path), headers=oh, json=body)
        assert r.status_code == 404, (path, r.text)
        r = client.request(method, tenant.url(path), headers=oh, json=body)
        assert r.status_code in (403, 404), (path, r.text)
        assert "total_minor" not in r.text
    assert client.get(other_tenant.url("/bills"), headers=oh).json()["total"] == 0
    # unauthenticated customer routes
    for method, path in (
        ("get", BILL),
        ("post", BILL),
        ("get", f"{BILL}/preview"),
        ("post", f"{BILL}/split"),
    ):
        _assert_envelope(client.request(method, path, json={"mode": "equal", "parts": 2}), 401)
    assert _staff_bill(client, tenant, bill["id"])["discount_minor"] == 0


# ------------------------------------------------------------------ outbox atomicity
def test_rolled_back_bill_creation_leaves_no_phantom_event(
    client: TestClient, tenant: TenantFixture, db: Session
) -> None:
    m = _menu(client, tenant, a=(1000, "standard"))
    table = open_session(client, tenant)
    order(client, table, (m["a"], 1))
    s = session_factory()()
    try:
        bill, created = billing_svc.create_or_get_bill(
            s,
            tenant_id=tenant.tenant_id,
            location_id=tenant.location_id,
            table_session_id=uuid.UUID(table["session_id"]),
            actor=Actor.system("t"),
        )
        assert created
        # the event is in the same transaction as the bill row...
        assert s.execute(select(OutboxRecord).where(OutboxRecord.aggregate_id == bill.id)).scalars().all()
        bill_id = bill.id
        s.rollback()
    finally:
        s.close()
    # ...and disappears with it
    assert events(db, "bill.created.v1", bill_id) == []
    assert client.get(BILL, headers=table["headers"]).status_code == 404
    created_now = _bill(client, table)
    assert len(events(db, "bill.created.v1", created_now["id"])) == 1


def test_duplicate_success_event_with_new_event_id_is_applied_once(
    client: TestClient, tenant: TenantFixture, db: Session, dispatch: Any
) -> None:
    m = _menu(client, tenant, a=(1000, "standard"))
    table = open_session(client, tenant)
    order(client, table, (m["a"], 1))
    bill = _bill(client, table)
    pid = uuid.uuid4()
    p = PaymentSucceededV1(
        payment_id=pid,
        bill_id=uuid.UUID(bill["id"]),
        table_session_id=uuid.UUID(bill["table_session_id"]),
        amount_minor=400,
        tip_minor=0,
        currency="USD",
        provider="fake",
        provider_reference="r",
        method="card",
    )
    for _ in range(3):
        publish(db, tenant, "payment.succeeded.v1", pid, p)  # new event_id each time
        dispatch()
    b = _staff_bill(client, tenant, bill["id"])
    assert (b["status"], b["paid_minor"]) == ("PARTIALLY_PAID", 400)


def test_concurrent_bill_requests_create_one_bill(
    client: TestClient, tenant: TenantFixture, db: Session
) -> None:
    m = _menu(client, tenant, a=(1000, "standard"))
    table = open_session(client, tenant)
    order(client, table, (m["a"], 1))
    n = 6
    barrier = threading.Barrier(n)
    out: list[Any] = []

    def go(i: int) -> None:
        barrier.wait()
        if i % 2:
            out.append(client.post(BILL, headers=table["headers"]))
        else:
            out.append(
                client.post(
                    tenant.url(f"/table-sessions/{table['session_id']}/bill"), headers=tenant.admin.headers
                )
            )

    threads = [threading.Thread(target=go, args=(i,)) for i in range(n)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sorted(r.status_code for r in out) == [200] * (n - 1) + [201], [r.text for r in out]
    assert len({r.json()["id"] for r in out}) == 1
    assert len(events(db, "bill.created.v1", out[0].json()["id"])) == 1
