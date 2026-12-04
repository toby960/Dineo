from __future__ import annotations

import uuid
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session
from test_fixtures.plugin import TenantFixture

from contracts.events import PaymentRefundedV1, PaymentSucceededV1
from modules.billing.public import get_payable_bill
from modules.billing.tests.support import (
    events,
    open_session,
    order,
    publish,
    seed_menu,
    table_status,
    update_settings,
)
from shared_kernel.audit import AuditRecord
from shared_kernel.errors import NotFound

pytestmark = pytest.mark.integration

BILL = "/api/v1/customer/bill"
TAXES = [
    {"category": "standard", "name": "VAT", "percent": "10"},
    {"category": "reduced", "name": "Reduced VAT", "percent": "5"},
]


@pytest.fixture
def menu(client: TestClient, tenant: TenantFixture) -> dict[str, str]:
    update_settings(client, tenant, tax_rates=TAXES)
    return seed_menu(client, tenant)


@pytest.fixture
def table(client: TestClient, tenant: TenantFixture) -> dict[str, Any]:
    return open_session(client, tenant)


def _request_bill(client: TestClient, table: dict[str, Any], expect: int = 201) -> dict[str, Any]:
    r = client.post(BILL, headers=table["headers"])
    assert r.status_code == expect, r.text
    return dict(r.json())


def _paid(
    db: Session,
    tenant: TenantFixture,
    bill: dict[str, Any],
    amount: int,
    tip: int = 0,
    payment_id: uuid.UUID | None = None,
    currency: str = "USD",
) -> uuid.UUID:
    pid = payment_id or uuid.uuid4()
    publish(
        db,
        tenant,
        "payment.succeeded.v1",
        pid,
        PaymentSucceededV1(
            payment_id=pid,
            bill_id=bill["id"],
            table_session_id=bill["table_session_id"],
            amount_minor=amount,
            tip_minor=tip,
            currency=currency,
            provider="fake",
            provider_reference=f"ref-{pid.hex[:8]}",
            method="card",
        ),
    )
    return pid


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


# ------------------------------------------------------------------ preview vs create
def test_preview_is_read_only(
    client: TestClient, tenant: TenantFixture, menu: dict[str, str], table: dict[str, Any], db: Session
) -> None:
    order(client, table, (menu["steak"], 2), (menu["soup"], 1))
    r = client.get(f"{BILL}/preview", headers=table["headers"])
    assert r.status_code == 200, r.text
    p = r.json()
    assert p["id"] is None and p["status"] == "PREVIEW"
    # 4000 @10% = 400; 1050 @5% = 52.5 -> 53
    assert (p["subtotal_minor"], p["tax_minor"], p["total_minor"]) == (5050, 453, 5503)
    assert p["balance_due_minor"] == 5503 and p["split_allowed"] is True
    assert {t["category"]: t["tax_minor"] for t in p["taxes"]} == {"reduced": 53, "standard": 400}
    assert [ln["name"] for ln in p["lines"]] == ["Steak", "Soup"]
    created = events(db, "bill.created.v1")
    assert [e for e in created if e["payload"]["table_session_id"] == table["session_id"]] == []
    assert table_status(client, tenant, table["table_id"]) == "ORDERING"
    assert client.get(BILL, headers=table["headers"]).status_code == 404
    # empty session preview: zeros, not an error
    other = open_session(client, tenant)
    assert client.get(f"{BILL}/preview", headers=other["headers"]).json()["total_minor"] == 0


def test_request_bill_creates_once_and_moves_table(
    client: TestClient, tenant: TenantFixture, menu: dict[str, str], table: dict[str, Any], db: Session
) -> None:
    order(client, table, (menu["steak"], 1))
    bill = _request_bill(client, table)
    assert bill["status"] == "OPEN" and bill["total_minor"] == 2200
    assert bill["table_id"] == table["table_id"] and bill["settings_version"] >= 1
    assert bill["allow_tips"] is True and bill["tip_options_percent"] == [10, 15, 20]
    again = _request_bill(client, table, expect=200)
    assert again["id"] == bill["id"]
    created = events(db, "bill.created.v1", bill["id"])
    assert len(created) == 1 and created[0]["payload"]["total_minor"] == 2200
    assert table_status(client, tenant, table["table_id"]) == "PAYMENT_PENDING"
    assert client.get(f"{BILL}/preview", headers=table["headers"]).json()["id"] == bill["id"]
    assert client.get(BILL, headers=table["headers"]).json()["id"] == bill["id"]


def test_nothing_to_bill(client: TestClient, menu: dict[str, str], table: dict[str, Any]) -> None:
    r = client.post(BILL, headers=table["headers"])
    assert r.status_code == 409 and r.json()["error"]["code"] == "NOTHING_TO_BILL"


def test_service_charge_and_settings_version_snapshot(
    client: TestClient, tenant: TenantFixture, menu: dict[str, str], table: dict[str, Any], db: Session
) -> None:
    update_settings(client, tenant, service_charge_percent="12.5", service_charge_taxable=True)
    o = order(client, table, (menu["steak"], 1), (menu["soup"], 1))
    bill = _request_bill(client, table)
    # subtotal 3050; sc 381.25 -> 381; tax 200 + 52.5->53 + sc 38.1->38 = 291
    assert (bill["service_charge_minor"], bill["tax_minor"], bill["total_minor"]) == (381, 291, 3722)
    version = bill["settings_version"]

    # later settings changes do not alter this bill, even when it is recalculated
    update_settings(
        client,
        tenant,
        service_charge_percent="0",
        tax_rates=[{"category": "standard", "name": "T", "percent": "20"}],
    )
    r = client.post(
        tenant.url(f"/orders/{o['id']}/cancel"),
        headers=tenant.admin.headers,
        json={"reason": "spilled", "order_item_ids": [o["items"][1]["id"]]},
    )
    assert r.status_code == 200, r.text
    b = _staff_bill(client, tenant, bill["id"])
    assert b["settings_version"] == version
    assert [ln["name"] for ln in b["lines"]] == ["Steak"]
    # 2000; sc 250; tax 200 + 25 = 225
    assert (b["subtotal_minor"], b["service_charge_minor"], b["tax_minor"], b["total_minor"]) == (
        2000,
        250,
        225,
        2475,
    )
    assert len(_audits(db, "bill.recalculated", bill["id"])) == 1


def test_prices_include_tax(
    client: TestClient, tenant: TenantFixture, menu: dict[str, str], table: dict[str, Any]
) -> None:
    update_settings(client, tenant, prices_include_tax=True)
    order(client, table, (menu["steak"], 1), (menu["soup"], 2))
    bill = _request_bill(client, table)
    # 2000*10/110 = 181.8 -> 182; 2100*5/105 = 100
    assert (bill["tax_included"], bill["tax_minor"], bill["total_minor"]) == (True, 282, 4100)


# ------------------------------------------------------------------ payments & settlement
def test_payment_applied_once_settles_and_completes_orders(
    client: TestClient,
    tenant: TenantFixture,
    menu: dict[str, str],
    table: dict[str, Any],
    db: Session,
    dispatch: Any,
) -> None:
    o = order(client, table, (menu["steak"], 1))
    r = client.post(tenant.url(f"/orders/{o['id']}/serve"), headers=tenant.admin.headers)
    assert r.status_code == 200, r.text
    bill = _request_bill(client, table)
    pid = _paid(db, tenant, bill, 2200, tip=300)
    _paid(db, tenant, bill, 2200, tip=300, payment_id=pid)  # same payment, second delivery
    dispatch()

    b = client.get(BILL, headers=table["headers"]).json()
    assert (b["status"], b["paid_minor"], b["tip_minor"], b["balance_due_minor"]) == ("SETTLED", 2200, 300, 0)
    assert b["settled_at"] is not None
    settled = events(db, "bill.settled.v1", bill["id"])
    assert len(settled) == 1
    sp = settled[0]["payload"]
    assert (sp["paid_minor"], sp["tip_minor"], sp["total_minor"]) == (2200, 300, 2200)
    assert table_status(client, tenant, table["table_id"]) == "PAID_AWAITING_CLEARANCE"
    got = client.get(tenant.url(f"/orders/{o['id']}"), headers=tenant.admin.headers).json()
    assert got["status"] == "COMPLETED" and got["completed_at"] is not None

    db.rollback()
    payable = get_payable_bill(db, tenant.tenant_id, uuid.UUID(bill["id"]))
    assert (payable.status, payable.total_minor, payable.paid_minor, payable.balance_due_minor) == (
        "SETTLED",
        2200,
        2200,
        0,
    )
    assert payable.table_session_id == uuid.UUID(table["session_id"])
    assert payable.tip_options_percent == (10, 15, 20) and payable.allow_tips is True
    with pytest.raises(NotFound):
        get_payable_bill(db, uuid.uuid4(), uuid.UUID(bill["id"]))
    with pytest.raises(NotFound):
        get_payable_bill(db, tenant.tenant_id, uuid.uuid4())


def test_partial_payments_and_overpayment_audited(
    client: TestClient,
    tenant: TenantFixture,
    menu: dict[str, str],
    table: dict[str, Any],
    db: Session,
    dispatch: Any,
) -> None:
    order(client, table, (menu["steak"], 1))
    bill = _request_bill(client, table)
    _paid(db, tenant, bill, 1000)
    dispatch()
    b = _staff_bill(client, tenant, bill["id"])
    assert (b["status"], b["paid_minor"], b["balance_due_minor"]) == ("PARTIALLY_PAID", 1000, 1200)
    _paid(db, tenant, bill, 1500)
    dispatch()
    b = _staff_bill(client, tenant, bill["id"])
    assert (b["status"], b["paid_minor"], b["balance_due_minor"], b["overpaid_minor"]) == (
        "SETTLED",
        2500,
        0,
        300,
    )
    assert len(_audits(db, "bill.overpayment", bill["id"])) == 1
    # a late extra payment after settlement: recorded + audited, still one bill.settled
    _paid(db, tenant, bill, 100)
    dispatch()
    assert _staff_bill(client, tenant, bill["id"])["paid_minor"] == 2600
    assert len(events(db, "bill.settled.v1", bill["id"])) == 1
    assert len(_audits(db, "bill.overpayment", bill["id"])) == 2
    # wrong currency: recorded, audited, not applied
    _paid(db, tenant, bill, 100, currency="EUR")
    dispatch()
    assert _staff_bill(client, tenant, bill["id"])["paid_minor"] == 2600
    assert len(_audits(db, "bill.payment_not_applied", bill["id"])) == 1


def test_refund_recorded_once_without_reopening(
    client: TestClient,
    tenant: TenantFixture,
    menu: dict[str, str],
    table: dict[str, Any],
    db: Session,
    dispatch: Any,
) -> None:
    order(client, table, (menu["steak"], 1))
    bill = _request_bill(client, table)
    pid = _paid(db, tenant, bill, 2200)
    dispatch()
    rid = uuid.uuid4()
    refund = PaymentRefundedV1(
        payment_id=pid,
        refund_id=rid,
        bill_id=bill["id"],
        table_session_id=bill["table_session_id"],
        amount_minor=500,
        currency="USD",
    )
    publish(db, tenant, "payment.refunded.v1", pid, refund)
    publish(db, tenant, "payment.refunded.v1", pid, refund)
    dispatch()
    b = _staff_bill(client, tenant, bill["id"])
    assert (b["status"], b["refunded_minor"], b["balance_due_minor"], b["paid_minor"]) == (
        "SETTLED",
        500,
        0,
        2200,
    )
    assert len(_audits(db, "bill.refund_recorded", bill["id"])) == 1
    assert len(events(db, "bill.settled.v1", bill["id"])) == 1


def test_real_payment_through_fake_provider(
    client: TestClient, tenant: TenantFixture, menu: dict[str, str], table: dict[str, Any], db: Session
) -> None:
    order(client, table, (menu["soup"], 2))
    bill = _request_bill(client, table)  # 2100 + 105 = 2205
    r = client.post(
        "/api/v1/customer/payments",
        headers={**table["headers"], "Idempotency-Key": f"key-{uuid.uuid4().hex}"},
        json={"bill_id": bill["id"], "amount_minor": bill["balance_due_minor"], "tip_minor": 220},
    )
    assert r.status_code == 201, r.text
    ref = r.json()["redirect_url"].rsplit("/", 1)[1]
    assert client.get(BILL, headers=table["headers"]).json()["status"] == "OPEN"  # redirect is not proof
    r = client.post(f"/api/v1/payments/fake-provider/checkouts/{ref}/complete", json={"outcome": "approve"})
    assert r.status_code == 200, r.text
    b = client.get(BILL, headers=table["headers"]).json()
    assert (b["status"], b["paid_minor"], b["tip_minor"]) == ("SETTLED", 2205, 220)
    assert table_status(client, tenant, table["table_id"]) == "PAID_AWAITING_CLEARANCE"
    assert len(events(db, "bill.settled.v1", bill["id"])) == 1


# ------------------------------------------------------------------ discounts
def test_discount_permissions_validation_and_audit(
    client: TestClient,
    tenant: TenantFixture,
    menu: dict[str, str],
    table: dict[str, Any],
    db: Session,
    dispatch: Any,
) -> None:
    order(client, table, (menu["steak"], 1), (menu["soup"], 1))
    bill = _request_bill(client, table)
    url = tenant.url(f"/bills/{bill['id']}/discounts")
    server, cashier = tenant.staff("server"), tenant.staff("cashier")
    body = {"kind": "percent", "percent": "10", "reason": "birthday"}
    assert client.post(url, headers=server.headers, json=body).status_code == 403
    for bad in (
        {"kind": "percent", "reason": "x"},
        {"kind": "percent", "percent": "101", "reason": "x"},
        {"kind": "amount", "amount_minor": 0, "reason": "x"},
        {"kind": "amount", "amount_minor": 100, "percent": "5", "reason": "x"},
        {"kind": "percent", "percent": "10", "reason": ""},
        {"kind": "bogus", "percent": "10", "reason": "x"},
    ):
        assert client.post(url, headers=cashier.headers, json=bad).status_code == 422, bad
    r = client.post(url, headers=cashier.headers, json=body)
    assert r.status_code == 201, r.text
    b = r.json()
    # subtotal 3050, discount 305 pro-rated 200/105; tax 180 + 47.25->47 = 227
    assert (b["discount_minor"], b["tax_minor"], b["total_minor"]) == (305, 227, 2972)
    assert [ln["discount_minor"] for ln in b["lines"]] == [200, 105]
    assert b["discounts"][0]["kind"] == "percent" and b["discounts"][0]["percent"] == "10"
    audit = _audits(db, "bill.discount_applied", bill["id"])
    assert len(audit) == 1 and audit[0].actor_id == str(cashier.user_id)
    assert audit[0].details["total_before_minor"] == 3303 and audit[0].details["total_after_minor"] == 2972

    r = client.post(
        url, headers=cashier.headers, json={"kind": "amount", "amount_minor": 72, "reason": "sorry"}
    )
    # discount 305 + 72 = 377 pro-rated 247/130 (largest remainder); tax 175 + 46
    assert (r.json()["discount_minor"], r.json()["total_minor"]) == (377, 2894)
    _paid(db, tenant, bill, 100)
    dispatch()
    r = client.post(url, headers=cashier.headers, json=body)
    assert r.status_code == 409 and r.json()["error"]["code"] == "BILL_HAS_PAYMENTS"
    other = tenant.url(f"/bills/{uuid.uuid4()}/discounts")
    assert client.post(other, headers=cashier.headers, json=body).status_code == 404


def test_full_comp_settles_immediately(
    client: TestClient, tenant: TenantFixture, menu: dict[str, str], table: dict[str, Any], db: Session
) -> None:
    order(client, table, (menu["steak"], 1))
    bill = _request_bill(client, table)
    r = client.post(
        tenant.url(f"/bills/{bill['id']}/discounts"),
        headers=tenant.admin.headers,
        json={"kind": "percent", "percent": "100", "reason": "comp"},
    )
    assert r.json()["status"] == "SETTLED" and r.json()["total_minor"] == 0
    assert len(events(db, "bill.settled.v1", bill["id"])) == 1
    assert table_status(client, tenant, table["table_id"]) == "PAID_AWAITING_CLEARANCE"


def test_zero_priced_bill_settles_on_creation(
    client: TestClient, tenant: TenantFixture, menu: dict[str, str], table: dict[str, Any], db: Session
) -> None:
    order(client, table, (menu["water"], 2))
    bill = _request_bill(client, table)
    assert bill["status"] == "SETTLED" and bill["total_minor"] == 0
    assert len(events(db, "bill.created.v1", bill["id"])) == 1
    assert len(events(db, "bill.settled.v1", bill["id"])) == 1


# ------------------------------------------------------------------ split
def test_equal_split(
    client: TestClient, tenant: TenantFixture, menu: dict[str, str], table: dict[str, Any]
) -> None:
    url = f"{BILL}/split"
    assert client.post(url, headers=table["headers"], json={"mode": "equal", "parts": 3}).status_code == 404
    order(client, table, (menu["steak"], 1), (menu["soup"], 1))
    bill = _request_bill(client, table)  # 3303
    r = client.post(url, headers=table["headers"], json={"mode": "equal", "parts": 4})
    assert r.status_code == 200, r.text
    s = r.json()
    assert [a["amount_minor"] for a in s["allocations"]] == [826, 826, 826, 825]
    assert sum(a["amount_minor"] for a in s["allocations"]) == bill["balance_due_minor"] == 3303
    assert [a["part"] for a in s["allocations"]] == [1, 2, 3, 4]
    for parts in (1, 21, 0):
        r = client.post(url, headers=table["headers"], json={"mode": "equal", "parts": parts})
        assert r.status_code == 422 and r.json()["error"]["code"] == "INVALID_SPLIT_PARTS"
    assert client.post(url, headers=table["headers"], json={"mode": "items", "parts": 2}).status_code == 422
    update_settings(client, tenant, split_bill_policy="disabled")
    r = client.post(url, headers=table["headers"], json={"mode": "equal", "parts": 2})
    assert r.status_code == 422 and r.json()["error"]["code"] == "SPLIT_DISABLED"
    assert client.get(BILL, headers=table["headers"]).json()["split_allowed"] is False


# ------------------------------------------------------------------ staff endpoints & isolation
def test_staff_endpoints_permissions_and_isolation(
    client: TestClient,
    tenant: TenantFixture,
    other_tenant: TenantFixture,
    menu: dict[str, str],
    table: dict[str, Any],
    db: Session,
) -> None:
    order(client, table, (menu["steak"], 1))
    server, kitchen = tenant.staff("server"), tenant.staff("kitchen")
    url = tenant.url(f"/table-sessions/{table['session_id']}/bill")
    assert client.post(url).status_code == 401
    assert client.post(url, headers=kitchen.headers).status_code == 403
    r = client.post(url, headers=server.headers)
    assert r.status_code == 201, r.text
    bill = r.json()
    assert events(db, "bill.created.v1", bill["id"])[0]["actor"]["type"] == "staff"
    assert client.post(url, headers=server.headers).status_code == 200
    assert table_status(client, tenant, table["table_id"]) == "PAYMENT_PENDING"

    h = server.headers
    assert client.get(tenant.url("/bills?status=OPEN"), headers=h).json()["total"] == 1
    assert client.get(tenant.url("/bills?status=SETTLED"), headers=h).json()["total"] == 0
    assert client.get(tenant.url("/bills?status=NOPE"), headers=h).status_code == 422
    assert client.get(tenant.url(f"/bills/{bill['id']}"), headers=h).json()["total_minor"] == 2200
    assert client.get(tenant.url(f"/bills/{uuid.uuid4()}"), headers=h).status_code == 404
    assert client.get(tenant.url("/bills"), headers=kitchen.headers).status_code == 403
    unknown = tenant.url(f"/table-sessions/{uuid.uuid4()}/bill")
    assert client.post(unknown, headers=h).status_code == 404

    oh = other_tenant.admin.headers
    assert client.get(other_tenant.url(f"/bills/{bill['id']}"), headers=oh).status_code == 404
    assert client.get(tenant.url(f"/bills/{bill['id']}"), headers=oh).status_code == 404
    assert (
        client.post(other_tenant.url(f"/table-sessions/{table['session_id']}/bill"), headers=oh).status_code
        == 404
    )
    assert client.get(other_tenant.url("/bills"), headers=oh).json()["total"] == 0

    # customers: other session sees nothing, unauthenticated is 401
    other = open_session(client, tenant)
    assert client.get(BILL, headers=other["headers"]).status_code == 404
    assert client.get(BILL).status_code == 401
    assert client.get(f"{BILL}/preview").status_code == 401
    assert client.post(BILL).status_code == 401


def test_order_after_bill_is_picked_up_by_recalculation(
    client: TestClient, tenant: TenantFixture, menu: dict[str, str], table: dict[str, Any], db: Session
) -> None:
    """Staff can still cancel an order after the bill exists; the open bill follows."""
    a = order(client, table, (menu["steak"], 1))
    order(client, table, (menu["soup"], 1))
    bill = _request_bill(client, table)
    assert bill["total_minor"] == 2200 + 1103
    r = client.post(
        tenant.url(f"/orders/{a['id']}/cancel"), headers=tenant.admin.headers, json={"reason": "wrong table"}
    )
    assert r.status_code == 200, r.text
    b = _staff_bill(client, tenant, bill["id"])
    assert b["total_minor"] == 1103 and [ln["name"] for ln in b["lines"]] == ["Soup"]


def test_every_emitted_order_and_bill_event_matches_its_contract(
    client: TestClient,
    tenant: TenantFixture,
    menu: dict[str, str],
    table: dict[str, Any],
    db: Session,
    dispatch: Any,
) -> None:
    """Runs a full flow, then validates every ordering/billing event in the outbox."""
    from contracts.events import EVENT_PRODUCERS, validate_payload
    from shared_kernel.events import OutboxRecord

    a = order(client, table, (menu["steak"], 1), (menu["soup"], 1))
    b = order(client, table, (menu["soup"], 1))
    client.post(f"/api/v1/customer/orders/{b['id']}/cancel", headers=table["headers"])
    client.post(
        tenant.url(f"/orders/{a['id']}/cancel"),
        headers=tenant.admin.headers,
        json={"reason": "x", "order_item_ids": [a["items"][1]["id"]]},
    )
    client.post(tenant.url(f"/orders/{a['id']}/serve"), headers=tenant.admin.headers)
    bill = _request_bill(client, table)
    _paid(db, tenant, bill, bill["total_minor"])
    dispatch()
    db.rollback()
    rows = db.execute(select(OutboxRecord).where(OutboxRecord.tenant_id == tenant.tenant_id)).scalars().all()
    seen = set()
    for row in rows:
        if EVENT_PRODUCERS.get(row.event_type) in ("ordering", "billing"):
            validate_payload(row.event_type, row.envelope["payload"])
            assert row.location_id == tenant.location_id
            assert row.envelope["actor"]["type"] in ("customer", "staff", "system")
            seen.add(row.event_type)
    assert seen >= {
        "order.submitted.v1",
        "order.accepted.v1",
        "order.cancelled.v1",
        "order.served.v1",
        "order.status_changed.v1",
        "bill.created.v1",
        "bill.settled.v1",
    }
