from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session
from test_fixtures.plugin import TenantFixture

from contracts.events import validate_payload
from modules.payments.application.ports import CheckoutRequest
from modules.payments.infrastructure.adapters import fake_gateway
from modules.payments.infrastructure.models import (
    PaymentModel,
    ReconciliationRunModel,
    RefundModel,
)
from modules.payments.tests.api.conftest import Customers, FakeBills
from modules.payments.tests.api.helpers import outbox_events
from shared_kernel.audit import AuditRecord

pytestmark = pytest.mark.integration

PAY = "/api/v1/customer/payments"
WEBHOOK = "/api/v1/payments/webhooks/fake"


def _key() -> str:
    return f"key-{uuid.uuid4().hex}"


def _hdr(headers: dict[str, str], key: str | None = None) -> dict[str, str]:
    return {**headers, "Idempotency-Key": key or _key()}


def _ref_of(db: Session, payment_id: str) -> str:
    db.rollback()
    p = db.get(PaymentModel, uuid.UUID(payment_id))
    assert p is not None and p.provider_reference
    return p.provider_reference


def _paid_online(
    client: TestClient,
    tenant: TenantFixture,
    bills: FakeBills,
    customers: Customers,
    db: Session,
    *,
    amount: int = 4000,
    tip: int = 400,
    approve: bool = True,
) -> dict[str, Any]:
    cust = customers.open(tenant)
    bill = bills.add(tenant, table_session_id=cust.ctx.table_session_id, total_minor=amount)
    r = client.post(
        PAY,
        json={"bill_id": str(bill.bill_id), "amount_minor": amount, "tip_minor": tip},
        headers=cust.with_key(_key()),
    )
    assert r.status_code == 201, r.text
    created = r.json()
    if approve:
        ref = _ref_of(db, created["payment_id"])
        done = client.post(
            f"/api/v1/payments/fake-provider/checkouts/{ref}/complete", json={"outcome": "approve"}
        )
        assert done.json()["webhook_outcome"] == "succeeded"
    return created


def test_staff_list_get_auth_and_permissions(
    client: TestClient, tenant: TenantFixture, bills: FakeBills, customers: Customers, db: Session
) -> None:
    created = _paid_online(client, tenant, bills, customers, db)
    pid = created["payment_id"]
    pending = _paid_online(client, tenant, bills, customers, db, approve=False)

    assert client.get(tenant.url("/payments")).status_code == 401
    kitchen = tenant.staff("kitchen")
    assert client.get(tenant.url("/payments"), headers=kitchen.headers).status_code == 403

    server = tenant.staff("server")  # has PAYMENTS_READ
    r = client.get(tenant.url("/payments"), headers=server.headers)
    assert r.status_code == 200 and r.json()["total"] == 2
    r = client.get(tenant.url("/payments?status=SUCCEEDED"), headers=server.headers)
    assert [p["payment_id"] for p in r.json()["items"]] == [pid]
    r = client.get(tenant.url("/payments?status=PENDING"), headers=server.headers)
    assert [p["payment_id"] for p in r.json()["items"]] == [pending["payment_id"]]
    assert client.get(tenant.url("/payments?status=BOGUS"), headers=server.headers).status_code == 422

    d = client.get(tenant.url(f"/payments/{pid}"), headers=server.headers)
    assert d.status_code == 200
    body = d.json()
    assert body["status"] == "SUCCEEDED" and body["provider"] == "fake" and body["refunds"] == []
    assert body["amount_minor"] == 4000 and body["tip_minor"] == 400
    assert client.get(tenant.url(f"/payments/{uuid.uuid4()}"), headers=server.headers).status_code == 404
    assert client.get(tenant.url("/payments/not-a-uuid"), headers=server.headers).status_code == 422


def test_wrong_tenant_sees_nothing(
    client: TestClient,
    tenant: TenantFixture,
    other_tenant: TenantFixture,
    bills: FakeBills,
    customers: Customers,
    db: Session,
) -> None:
    pid = _paid_online(client, tenant, bills, customers, db)["payment_id"]
    other = other_tenant.admin.headers
    # other tenant addressing the first tenant's location
    assert client.get(tenant.url("/payments"), headers=other).status_code == 404
    assert client.get(tenant.url(f"/payments/{pid}"), headers=other).status_code == 404
    # other tenant addressing its own location with a foreign payment id
    assert client.get(other_tenant.url(f"/payments/{pid}"), headers=other).status_code == 404
    r = client.post(
        other_tenant.url(f"/payments/{pid}/refunds"),
        json={"amount_minor": 1, "reason": "x"},
        headers=_hdr(other),
    )
    assert r.status_code == 404
    assert client.get(other_tenant.url("/payments"), headers=other).json()["total"] == 0
    foreign_bill = bills.add(tenant)
    r = client.post(
        other_tenant.url(f"/bills/{foreign_bill.bill_id}/manual-payments"),
        json={"amount_minor": 100, "method": "cash"},
        headers=_hdr(other),
    )
    assert r.status_code == 404


def test_refund_flow_limits_permissions_idempotency_and_audit(
    client: TestClient, tenant: TenantFixture, bills: FakeBills, customers: Customers, db: Session
) -> None:
    pid = _paid_online(client, tenant, bills, customers, db, amount=4000, tip=400)["payment_id"]
    url = tenant.url(f"/payments/{pid}/refunds")

    for role in ("server", "cashier", "kitchen", "auditor"):
        staff = tenant.staff(role)
        r = client.post(url, json={"amount_minor": 100, "reason": "cold"}, headers=_hdr(staff.headers))
        assert r.status_code == 403, role

    admin = tenant.admin.headers
    assert client.post(url, json={"amount_minor": 100, "reason": "cold"}, headers=admin).status_code == 422
    assert client.post(url, json={"amount_minor": 0, "reason": "x"}, headers=_hdr(admin)).status_code == 422
    assert client.post(url, json={"amount_minor": 10, "reason": ""}, headers=_hdr(admin)).status_code == 422

    key = _key()
    r1 = client.post(url, json={"amount_minor": 1000, "reason": "cold soup"}, headers=_hdr(admin, key))
    r2 = client.post(url, json={"amount_minor": 1000, "reason": "cold soup"}, headers=_hdr(admin, key))
    assert r1.status_code == r2.status_code == 201, r1.text
    assert r1.json() == r2.json() and r1.json()["status"] == "SUCCEEDED"
    refund_id = r1.json()["refund_id"]

    detail = client.get(tenant.url(f"/payments/{pid}"), headers=admin).json()
    assert detail["status"] == "PARTIALLY_REFUNDED" and detail["refunded_minor"] == 1000
    assert len(detail["refunds"]) == 1

    refunded = outbox_events(db, pid, "payment.refunded.v1")
    assert len(refunded) == 1
    payload = validate_payload("payment.refunded.v1", refunded[0].envelope["payload"])
    assert str(payload.refund_id) == refund_id and payload.amount_minor == 1000  # type: ignore[attr-defined]

    over = client.post(url, json={"amount_minor": 3401, "reason": "x"}, headers=_hdr(admin))
    assert over.status_code == 409 and over.json()["error"]["code"] == "REFUND_EXCEEDS_REFUNDABLE"

    rest = client.post(url, json={"amount_minor": 3400, "reason": "comp"}, headers=_hdr(admin))
    assert rest.status_code == 201
    detail = client.get(tenant.url(f"/payments/{pid}"), headers=admin).json()
    assert detail["status"] == "REFUNDED" and detail["refunded_minor"] == 4400
    again = client.post(url, json={"amount_minor": 1, "reason": "x"}, headers=_hdr(admin))
    assert again.status_code == 409 and again.json()["error"]["code"] == "PAYMENT_NOT_REFUNDABLE"
    assert len(outbox_events(db, pid, "payment.refunded.v1")) == 2

    audits = (
        db.execute(
            select(AuditRecord).where(
                AuditRecord.action == "payment.refund_requested", AuditRecord.tenant_id == tenant.tenant_id
            )
        )
        .scalars()
        .all()
    )
    assert len(audits) == 2 and all(a.details["payment_id"] == pid for a in audits)

    # pending payments cannot be refunded
    pending = _paid_online(client, tenant, bills, customers, db, approve=False)["payment_id"]
    r = client.post(
        tenant.url(f"/payments/{pending}/refunds"),
        json={"amount_minor": 1, "reason": "x"},
        headers=_hdr(admin),
    )
    assert r.status_code == 409 and r.json()["error"]["code"] == "PAYMENT_NOT_REFUNDABLE"


def test_refund_provider_outage_records_failed_refund(
    client: TestClient,
    tenant: TenantFixture,
    bills: FakeBills,
    customers: Customers,
    db: Session,
    provider: fake_gateway.FakeProviderControls,
) -> None:
    pid = _paid_online(client, tenant, bills, customers, db)["payment_id"]
    provider.outage = True
    r = client.post(
        tenant.url(f"/payments/{pid}/refunds"),
        json={"amount_minor": 500, "reason": "x"},
        headers=_hdr(tenant.admin.headers),
    )
    assert r.status_code == 503 and r.json()["error"]["code"] == "PROVIDER_UNAVAILABLE"
    assert r.json()["error"]["details"][0]["status"] == "FAILED"
    detail = client.get(tenant.url(f"/payments/{pid}"), headers=tenant.admin.headers).json()
    assert detail["status"] == "SUCCEEDED" and detail["refunded_minor"] == 0
    assert [x["status"] for x in detail["refunds"]] == ["FAILED"]
    assert outbox_events(db, pid, "payment.refunded.v1") == []
    # failed refunds do not reserve the refundable amount
    provider.reset()
    ok = client.post(
        tenant.url(f"/payments/{pid}/refunds"),
        json={"amount_minor": 4400, "reason": "x"},
        headers=_hdr(tenant.admin.headers),
    )
    assert ok.status_code == 201 and ok.json()["status"] == "SUCCEEDED"


def test_refund_pending_then_completed_by_webhook_and_provider_initiated_refund(
    client: TestClient,
    tenant: TenantFixture,
    bills: FakeBills,
    customers: Customers,
    db: Session,
    provider: fake_gateway.FakeProviderControls,
) -> None:
    pid = _paid_online(client, tenant, bills, customers, db, amount=4000, tip=0)["payment_id"]
    ref = _ref_of(db, pid)
    provider.refund_outcome = "pending"
    r = client.post(
        tenant.url(f"/payments/{pid}/refunds"),
        json={"amount_minor": 1000, "reason": "x"},
        headers=_hdr(tenant.admin.headers),
    )
    assert r.status_code == 201 and r.json()["status"] == "PENDING"
    assert outbox_events(db, pid, "payment.refunded.v1") == []
    db.rollback()
    refund = db.get(RefundModel, uuid.UUID(r.json()["refund_id"]))
    assert refund is not None and refund.provider_refund_reference

    raw = fake_gateway.build_event_body(
        "refund.succeeded",
        checkout_ref=ref,
        amount_minor=1000,
        currency="USD",
        refund_ref=refund.provider_refund_reference,
    )
    headers = {"X-Fake-Signature": fake_gateway.sign_webhook(raw)}
    assert client.post(WEBHOOK, content=raw, headers=headers).json()["outcome"] == "refunded"
    assert client.post(WEBHOOK, content=raw, headers=headers).json()["duplicate"] is True
    assert len(outbox_events(db, pid, "payment.refunded.v1")) == 1

    # refund done in the provider's dashboard (unknown to us) is recorded once
    raw2 = fake_gateway.build_event_body(
        "refund.succeeded", checkout_ref=ref, amount_minor=500, currency="USD", refund_ref="fr_dashboard_1"
    )
    h2 = {"X-Fake-Signature": fake_gateway.sign_webhook(raw2)}
    assert client.post(WEBHOOK, content=raw2, headers=h2).json()["outcome"] == "refunded"
    assert client.post(WEBHOOK, content=raw2, headers=h2).json()["duplicate"] is True
    detail = client.get(tenant.url(f"/payments/{pid}"), headers=tenant.admin.headers).json()
    assert detail["refunded_minor"] == 1500 and detail["status"] == "PARTIALLY_REFUNDED"
    assert len(outbox_events(db, pid, "payment.refunded.v1")) == 2

    # a provider refund exceeding what is refundable is flagged, not applied
    raw3 = fake_gateway.build_event_body(
        "refund.succeeded", checkout_ref=ref, amount_minor=999999, currency="USD", refund_ref="fr_dashboard_2"
    )
    r3 = client.post(WEBHOOK, content=raw3, headers={"X-Fake-Signature": fake_gateway.sign_webhook(raw3)})
    assert r3.json()["outcome"] == "exception_refund"
    assert len(outbox_events(db, pid, "payment.refunded.v1")) == 2


def test_manual_cash_payment_is_human_fallback(
    client: TestClient, tenant: TenantFixture, bills: FakeBills, db: Session
) -> None:
    bill = bills.add(tenant, total_minor=3000)
    url = tenant.url(f"/bills/{bill.bill_id}/manual-payments")
    body = {"amount_minor": 3000, "tip_minor": 200, "method": "cash"}

    server = tenant.staff("server")
    assert client.post(url, json=body, headers=_hdr(server.headers)).status_code == 403
    assert client.post(url, json=body).status_code == 401

    cashier = tenant.staff("cashier")
    assert client.post(url, json=body, headers=cashier.headers).status_code == 422  # key required
    assert client.post(url, json={**body, "method": "card"}, headers=_hdr(cashier.headers)).status_code == 422
    over = client.post(url, json={**body, "amount_minor": 3001}, headers=_hdr(cashier.headers))
    assert over.status_code == 409

    key = _key()
    r1 = client.post(url, json=body, headers=_hdr(cashier.headers, key))
    r2 = client.post(url, json=body, headers=_hdr(cashier.headers, key))
    assert r1.status_code == r2.status_code == 201, r1.text
    assert r1.json() == r2.json()
    p = r1.json()
    assert p["status"] == "SUCCEEDED" and p["provider"] == "manual" and p["method"] == "cash"
    assert p["initiated_by_type"] == "staff"

    succeeded = outbox_events(db, p["payment_id"], "payment.succeeded.v1")
    assert len(succeeded) == 1
    payload = validate_payload("payment.succeeded.v1", succeeded[0].envelope["payload"])
    assert payload.method == "cash" and payload.provider == "manual"  # type: ignore[attr-defined]
    assert succeeded[0].envelope["actor"]["type"] == "staff"
    assert len(outbox_events(db, p["payment_id"], "payment.initiated.v1")) == 1
    audit = db.execute(
        select(AuditRecord).where(
            AuditRecord.resource_id == p["payment_id"], AuditRecord.action == "payment.manual_recorded"
        )
    ).scalar_one()
    assert audit.details["method"] == "cash"

    # balance is now fully collected (even before billing applies the event)
    again = client.post(url, json={**body, "tip_minor": 0, "amount_minor": 1}, headers=_hdr(cashier.headers))
    assert again.status_code == 409

    # another location's bill is invisible here
    other_loc_bill = bills.add(tenant, location_id=uuid.uuid4())
    r = client.post(
        tenant.url(f"/bills/{other_loc_bill.bill_id}/manual-payments"),
        json=body,
        headers=_hdr(cashier.headers),
    )
    assert r.status_code == 404

    # external terminal + manual refund by a manager
    b2 = bills.add(tenant, total_minor=1000)
    t = client.post(
        tenant.url(f"/bills/{b2.bill_id}/manual-payments"),
        json={"amount_minor": 1000, "method": "external_terminal"},
        headers=_hdr(cashier.headers),
    )
    assert t.status_code == 201 and t.json()["method"] == "external_terminal"
    manager = tenant.staff("manager")
    ref = client.post(
        tenant.url(f"/payments/{t.json()['payment_id']}/refunds"),
        json={"amount_minor": 1000, "reason": "wrong table"},
        headers=_hdr(manager.headers),
    )
    assert ref.status_code == 201 and ref.json()["status"] == "SUCCEEDED"
    assert len(outbox_events(db, t.json()["payment_id"], "payment.refunded.v1")) == 1


def test_reconciliation_detects_mismatches(
    client: TestClient, tenant: TenantFixture, bills: FakeBills, customers: Customers, db: Session
) -> None:
    ok = _paid_online(client, tenant, bills, customers, db)["payment_id"]
    # approved at the provider but the webhook never reached us
    lost = _paid_online(client, tenant, bills, customers, db, approve=False)["payment_id"]
    fake_gateway.complete_checkout(_ref_of(db, lost), "approve")  # webhook intentionally not delivered
    # provider has an approved charge we know nothing about (e.g. rolled-back request)
    gw = fake_gateway.FakePaymentGateway()
    orphan = gw.create_checkout(
        CheckoutRequest(uuid.uuid4(), tenant.tenant_id, tenant.location_id, amount_minor=777, currency="USD")
    )
    fake_gateway.complete_checkout(orphan.provider_reference, "approve")
    cash_bill = bills.add(tenant, total_minor=1500)
    client.post(
        tenant.url(f"/bills/{cash_bill.bill_id}/manual-payments"),
        json={"amount_minor": 1500, "method": "cash"},
        headers=_hdr(tenant.admin.headers),
    )

    today = datetime.now(UTC).astimezone(ZoneInfo("America/New_York")).date().isoformat()
    server = tenant.staff("server")
    r = client.get(tenant.url(f"/payments/reconciliation?date={today}"), headers=server.headers)
    assert r.status_code == 200, r.text
    rep = r.json()
    kinds = {(m["kind"], m["payment_id"] or m["provider_reference"]) for m in rep["mismatches"]}
    assert ("STATUS_MISMATCH", lost) in kinds
    assert ("MISSING_INTERNALLY", orphan.provider_reference) in kinds
    assert not any(m["payment_id"] == ok for m in rep["mismatches"])
    assert rep["manual_collected_minor_by_method"] == {"cash": 1500}
    fake = next(p for p in rep["providers"] if p["provider"] == "fake")
    assert fake["provider_approved_count"] == 3 and fake["internal_collected_count"] == 1

    assert client.get(tenant.url("/payments/reconciliation"), headers=server.headers).status_code == 422
    assert (
        client.get(
            tenant.url(f"/payments/reconciliation?date={today}"), headers=tenant.staff("kitchen").headers
        ).status_code
        == 403
    )

    # saving a run writes a record: read-only roles (server, auditor) are refused
    for read_only in (server, tenant.staff("auditor")):
        denied = client.post(
            tenant.url("/payments/reconciliation/runs"), json={"date": today}, headers=read_only.headers
        )
        assert denied.status_code == 403, denied.text
    run = client.post(
        tenant.url("/payments/reconciliation/runs"),
        json={"date": today},
        headers=tenant.staff("cashier").headers,
    )
    assert run.status_code == 201 and run.json()["mismatch_count"] == rep["mismatch_count"]
    db.rollback()
    saved = db.get(ReconciliationRunModel, uuid.UUID(run.json()["run_id"]))
    assert (
        saved is not None
        and saved.tenant_id == tenant.tenant_id
        and len(saved.mismatches) == rep["mismatch_count"]
    )
