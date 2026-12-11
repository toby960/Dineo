from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session
from test_fixtures.plugin import TenantFixture

from contracts.events import validate_payload
from modules.payments.infrastructure.adapters import fake_gateway
from modules.payments.infrastructure.models import PaymentModel, WebhookEventModel
from modules.payments.tests.api.conftest import Customers, FakeBills
from modules.payments.tests.api.helpers import outbox_events
from shared_kernel.audit import AuditRecord
from shared_kernel.config import get_settings

pytestmark = pytest.mark.integration

PAY = "/api/v1/customer/payments"
WEBHOOK = "/api/v1/payments/webhooks/fake"


def _key() -> str:
    return f"key-{uuid.uuid4().hex}"


def _ref_of(db: Session, payment_id: str) -> str:
    db.rollback()
    p = db.get(PaymentModel, uuid.UUID(payment_id))
    assert p is not None and p.provider_reference
    return p.provider_reference


def _start(client: TestClient, tenant: TenantFixture, bills: FakeBills, customers: Customers, **kw: int):  # type: ignore[no-untyped-def]
    cust = customers.open(tenant)
    bill = bills.add(tenant, table_session_id=cust.ctx.table_session_id, total_minor=kw.pop("total", 5000))
    body = {
        "bill_id": str(bill.bill_id),
        "amount_minor": kw.get("amount", 5000),
        "tip_minor": kw.get("tip", 0),
    }
    r = client.post(PAY, json=body, headers=cust.with_key(_key()))
    assert r.status_code == 201, r.text
    return cust, bill, r.json()


def test_happy_path_redirect_is_not_proof_and_webhook_succeeds(
    client: TestClient, tenant: TenantFixture, bills: FakeBills, customers: Customers, db: Session
) -> None:
    cust, bill, created = _start(client, tenant, bills, customers, amount=4000, tip=500)
    pid = created["payment_id"]
    assert created["status"] == "PENDING"
    assert created["redirect_url"].endswith("/fake-pay/" + _ref_of(db, pid))
    assert created["amount_minor"] == 4000 and created["tip_minor"] == 500 and created["currency"] == "USD"

    # The customer returning from the provider page and polling does NOT make it paid.
    for _ in range(2):
        g = client.get(f"{PAY}/{pid}", headers=cust.headers)
        assert g.status_code == 200 and g.json()["status"] == "PENDING"
    assert outbox_events(db, pid, "payment.succeeded.v1") == []

    ref = _ref_of(db, pid)
    page = client.get(f"/api/v1/payments/fake-provider/checkouts/{ref}")
    assert page.status_code == 200
    assert page.json()["amount_minor"] == 4500 and page.json()["status"] == "open"

    done = client.post(
        f"/api/v1/payments/fake-provider/checkouts/{ref}/complete", json={"outcome": "approve"}
    )
    assert done.status_code == 200, done.text
    assert done.json()["webhook_outcome"] == "succeeded"

    g = client.get(f"{PAY}/{pid}", headers=cust.headers)
    assert g.json()["status"] == "SUCCEEDED" and g.json()["succeeded_at"]

    succeeded = outbox_events(db, pid, "payment.succeeded.v1")
    assert len(succeeded) == 1
    payload = validate_payload("payment.succeeded.v1", succeeded[0].envelope["payload"])
    assert payload.model_dump(mode="json") | {} == {
        "payment_id": pid,
        "bill_id": str(bill.bill_id),
        "table_session_id": str(cust.ctx.table_session_id),
        "amount_minor": 4000,
        "tip_minor": 500,
        "currency": "USD",
        "provider": "fake",
        "provider_reference": ref,
        "method": "card",
    }
    env = succeeded[0].envelope
    assert env["tenant_id"] == str(tenant.tenant_id) and env["location_id"] == str(tenant.location_id)
    assert env["actor"]["type"] == "system" and env["correlation_id"]
    initiated = outbox_events(db, pid, "payment.initiated.v1")
    assert len(initiated) == 1
    validate_payload("payment.initiated.v1", initiated[0].envelope["payload"])

    # completing again at the provider is refused; no second event
    again = client.post(
        f"/api/v1/payments/fake-provider/checkouts/{ref}/complete", json={"outcome": "approve"}
    )
    assert again.status_code == 409
    assert len(outbox_events(db, pid, "payment.succeeded.v1")) == 1


def test_idempotent_create_replay_and_key_reuse(
    client: TestClient, tenant: TenantFixture, bills: FakeBills, customers: Customers, db: Session
) -> None:
    cust = customers.open(tenant)
    bill = bills.add(tenant, table_session_id=cust.ctx.table_session_id)
    body = {"bill_id": str(bill.bill_id), "amount_minor": 2000, "tip_minor": 0}
    key = _key()
    r1 = client.post(PAY, json=body, headers=cust.with_key(key))
    r2 = client.post(PAY, json=body, headers=cust.with_key(key))
    assert r1.status_code == r2.status_code == 201
    assert r1.json() == r2.json()
    db.rollback()
    count = db.execute(select(PaymentModel).where(PaymentModel.bill_id == bill.bill_id)).scalars().all()
    assert len(count) == 1

    reused = client.post(PAY, json={**body, "amount_minor": 1000}, headers=cust.with_key(key))
    assert reused.status_code == 422 and reused.json()["error"]["code"] == "IDEMPOTENCY_KEY_REUSED"

    missing = client.post(PAY, json=body, headers=cust.headers)
    assert missing.status_code == 422 and missing.json()["error"]["code"] == "IDEMPOTENCY_KEY_REQUIRED"


def test_amount_and_bill_validation(
    client: TestClient, tenant: TenantFixture, bills: FakeBills, customers: Customers
) -> None:
    cust = customers.open(tenant)
    bill = bills.add(tenant, table_session_id=cust.ctx.table_session_id, total_minor=3000, paid_minor=1000)

    def post(**body: object) -> tuple[int, str]:
        r = client.post(PAY, json={"bill_id": str(bill.bill_id), **body}, headers=cust.with_key(_key()))
        return r.status_code, r.json().get("error", {}).get("code", "")

    assert post(amount_minor=2001) == (409, "AMOUNT_EXCEEDS_BALANCE")
    assert post(amount_minor=0)[0] == 422
    assert post(amount_minor=-5)[0] == 422
    assert post(amount_minor=100, tip_minor=101) == (422, "INVALID_TIP")
    assert post(amount_minor=100, total_minor=1)[0] == 422  # browser totals are rejected (extra=forbid)
    # a live pending payment reserves the balance against a second device
    assert post(amount_minor=1500)[0] == 201
    other = customers.open(tenant, table_session_id=cust.ctx.table_session_id)

    def post_other(**body: object) -> tuple[int, str]:
        r = client.post(PAY, json={"bill_id": str(bill.bill_id), **body}, headers=other.with_key(_key()))
        return r.status_code, r.json().get("error", {}).get("code", "")

    assert post_other(amount_minor=501) == (409, "AMOUNT_EXCEEDS_BALANCE")
    assert post_other(amount_minor=500)[0] == 201

    no_tips = bills.add(tenant, table_session_id=cust.ctx.table_session_id, allow_tips=False)
    r = client.post(
        PAY,
        json={"bill_id": str(no_tips.bill_id), "amount_minor": 100, "tip_minor": 10},
        headers=cust.with_key(_key()),
    )
    assert r.status_code == 422 and r.json()["error"]["code"] == "TIPS_NOT_ALLOWED"

    for status in ("SETTLED", "VOID"):
        b = bills.add(tenant, table_session_id=cust.ctx.table_session_id, status=status)
        r = client.post(
            PAY, json={"bill_id": str(b.bill_id), "amount_minor": 100}, headers=cust.with_key(_key())
        )
        assert r.status_code == 409 and r.json()["error"]["code"] == "BILL_NOT_PAYABLE"


def test_bill_access_is_scoped_to_session_and_tenant(
    client: TestClient,
    tenant: TenantFixture,
    other_tenant: TenantFixture,
    bills: FakeBills,
    customers: Customers,
) -> None:
    cust = customers.open(tenant)
    other_session_bill = bills.add(tenant)  # same tenant, different table session
    other_tenant_bill = bills.add(other_tenant)
    for bill_id in (other_session_bill.bill_id, other_tenant_bill.bill_id, uuid.uuid4()):
        r = client.post(
            PAY, json={"bill_id": str(bill_id), "amount_minor": 100}, headers=cust.with_key(_key())
        )
        assert r.status_code == 404, r.text

    # payments of another session are invisible
    _, _, created = _start(client, tenant, bills, customers)
    assert client.get(f"{PAY}/{created['payment_id']}", headers=cust.headers).status_code == 404

    # no table session at all
    assert client.post(PAY, json={"bill_id": str(uuid.uuid4()), "amount_minor": 1}).status_code == 401
    assert client.get(f"{PAY}/{uuid.uuid4()}").status_code == 401


def test_duplicate_webhook_is_processed_once_and_webhook_before_poll(
    client: TestClient, tenant: TenantFixture, bills: FakeBills, customers: Customers, db: Session
) -> None:
    cust, _, created = _start(client, tenant, bills, customers)
    pid = created["payment_id"]
    headers, raw = fake_gateway.complete_checkout(_ref_of(db, pid), "approve")
    first = client.post(WEBHOOK, content=raw, headers=headers)
    assert first.status_code == 200 and first.json() == {
        "received": True,
        "duplicate": False,
        "outcome": "succeeded",
    }
    for _ in range(3):
        dup = client.post(WEBHOOK, content=raw, headers=headers)
        assert dup.status_code == 200 and dup.json()["duplicate"] is True
    assert len(outbox_events(db, pid, "payment.succeeded.v1")) == 1
    # the webhook arrived before the customer ever polled; the poll then shows the truth
    assert client.get(f"{PAY}/{pid}", headers=cust.headers).json()["status"] == "SUCCEEDED"


def test_bad_signatures_change_nothing(
    client: TestClient, tenant: TenantFixture, bills: FakeBills, customers: Customers, db: Session
) -> None:
    cust, _, created = _start(client, tenant, bills, customers)
    pid = created["payment_id"]
    ref = _ref_of(db, pid)
    raw = fake_gateway.build_event_body(
        "checkout.approved", checkout_ref=ref, amount_minor=5000, currency="USD"
    )
    good = fake_gateway.sign_webhook(raw)
    tampered = raw.replace(b"5000", b"5001")
    old_ts = int(__import__("time").time()) - 3600
    cases = [
        (raw, {}),  # missing header
        (raw, {"X-Fake-Signature": fake_gateway.sign_webhook(raw, secret="not-the-secret")}),
        (tampered, {"X-Fake-Signature": good}),
        (raw, {"X-Fake-Signature": fake_gateway.sign_webhook(raw, timestamp=old_ts)}),
        (raw, {"X-Fake-Signature": "garbage"}),
    ]
    for body, headers in cases:
        r = client.post(WEBHOOK, content=body, headers=headers)
        assert r.status_code == 400, r.text
        assert r.json()["error"]["code"].startswith("WEBHOOK_SIGNATURE")
    db.rollback()
    assert (
        db.execute(select(WebhookEventModel).where(WebhookEventModel.payment_id == uuid.UUID(pid))).first()
        is None
    )
    assert client.get(f"{PAY}/{pid}", headers=cust.headers).json()["status"] == "PENDING"
    assert outbox_events(db, pid, "payment.succeeded.v1") == []

    # unknown provider
    assert (
        client.post(
            "/api/v1/payments/webhooks/nope", content=raw, headers={"X-Fake-Signature": good}
        ).status_code
        == 404
    )


def test_declined_payment_and_stale_decline_after_success(
    client: TestClient, tenant: TenantFixture, bills: FakeBills, customers: Customers, db: Session
) -> None:
    cust, _, created = _start(client, tenant, bills, customers)
    pid = created["payment_id"]
    r = client.post(
        f"/api/v1/payments/fake-provider/checkouts/{_ref_of(db, pid)}/complete", json={"outcome": "decline"}
    )
    assert r.status_code == 200 and r.json()["webhook_outcome"] == "failed"
    g = client.get(f"{PAY}/{pid}", headers=cust.headers).json()
    assert g["status"] == "FAILED" and g["failure_reason"] == "DECLINED"
    failed = outbox_events(db, pid, "payment.failed.v1")
    assert len(failed) == 1
    assert validate_payload("payment.failed.v1", failed[0].envelope["payload"]).reason == "DECLINED"  # type: ignore[attr-defined]
    assert outbox_events(db, pid, "payment.succeeded.v1") == []

    # a decline arriving after a verified success is ignored
    _, _, ok = _start(client, tenant, bills, customers)
    ref = _ref_of(db, ok["payment_id"])
    client.post(f"/api/v1/payments/fake-provider/checkouts/{ref}/complete", json={"outcome": "approve"})
    late = fake_gateway.build_event_body(
        "checkout.declined", checkout_ref=ref, amount_minor=5000, currency="USD"
    )
    r = client.post(WEBHOOK, content=late, headers={"X-Fake-Signature": fake_gateway.sign_webhook(late)})
    assert r.json()["outcome"] == "ignored_stale"
    db.rollback()
    p = db.get(PaymentModel, uuid.UUID(ok["payment_id"]))
    assert p is not None and p.status == "SUCCEEDED"


@pytest.mark.parametrize("mode", ["outage", "timeout"])
def test_provider_outage_is_failed_503_never_success(
    mode: str,
    client: TestClient,
    tenant: TenantFixture,
    bills: FakeBills,
    customers: Customers,
    db: Session,
    provider: fake_gateway.FakeProviderControls,
) -> None:
    if mode == "outage":
        provider.outage = True
    else:
        provider.latency_seconds = 3600  # longer than the gateway timeout => treated as timeout
    cust = customers.open(tenant)
    bill = bills.add(tenant, table_session_id=cust.ctx.table_session_id)
    key = _key()
    body = {"bill_id": str(bill.bill_id), "amount_minor": 5000}
    r = client.post(PAY, json=body, headers=cust.with_key(key))
    assert r.status_code == 503
    err = r.json()["error"]
    assert err["code"] == "PROVIDER_UNAVAILABLE"
    detail = err["details"][0]
    assert detail["status"] == "FAILED" and detail["failure_reason"] == "PROVIDER_UNAVAILABLE"
    pid = detail["payment_id"]
    assert client.get(f"{PAY}/{pid}", headers=cust.headers).json()["status"] == "FAILED"
    assert len(outbox_events(db, pid, "payment.failed.v1")) == 1
    assert outbox_events(db, pid, "payment.succeeded.v1") == []
    # replay is stable
    again = client.post(PAY, json=body, headers=cust.with_key(key))
    assert again.status_code == 503 and again.json()["error"]["details"][0]["payment_id"] == pid
    # the failed attempt does not block a retry once the provider is back
    provider.reset()
    retry = client.post(PAY, json=body, headers=cust.with_key(_key()))
    assert retry.status_code == 201 and retry.json()["status"] == "PENDING"


def test_amount_mismatch_becomes_exception_without_success_event(
    client: TestClient, tenant: TenantFixture, bills: FakeBills, customers: Customers, db: Session
) -> None:
    cust, _, created = _start(client, tenant, bills, customers)
    pid = created["payment_id"]
    r = client.post(
        f"/api/v1/payments/fake-provider/checkouts/{_ref_of(db, pid)}/complete",
        json={"outcome": "approve", "simulate_amount_minor": 4999},
    )
    assert r.json()["webhook_outcome"] == "exception_amount_mismatch"
    g = client.get(f"{PAY}/{pid}", headers=cust.headers).json()
    assert g["status"] == "EXCEPTION" and g["failure_reason"] == "AMOUNT_MISMATCH"
    assert outbox_events(db, pid, "payment.succeeded.v1") == []
    audit = db.execute(
        select(AuditRecord).where(AuditRecord.resource_id == pid, AuditRecord.action == "payment.exception")
    ).scalar_one()
    assert audit.details["reported_minor"] == 4999


def test_webhook_for_unknown_payment_is_not_recorded_so_provider_can_retry(
    client: TestClient, db: Session
) -> None:
    raw = fake_gateway.build_event_body(
        "checkout.approved", checkout_ref="fk_unknown", amount_minor=1, currency="USD"
    )
    headers = {"X-Fake-Signature": fake_gateway.sign_webhook(raw)}
    r = client.post(WEBHOOK, content=raw, headers=headers)
    assert r.status_code == 404 and r.json()["error"]["code"] == "WEBHOOK_PAYMENT_UNKNOWN"
    db.rollback()
    event_id = __import__("json").loads(raw)["id"]
    assert (
        db.execute(select(WebhookEventModel).where(WebhookEventModel.provider_event_id == event_id)).first()
        is None
    )


def test_fake_provider_disabled(
    client: TestClient,
    tenant: TenantFixture,
    bills: FakeBills,
    customers: Customers,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(get_settings(), "enable_fake_payments", False)
    assert client.get("/api/v1/payments/fake-provider/checkouts/fk_x").status_code == 404
    assert (
        client.post(
            "/api/v1/payments/fake-provider/checkouts/fk_x/complete", json={"outcome": "approve"}
        ).status_code
        == 404
    )
    assert client.post(WEBHOOK, content=b"{}").status_code == 404
    cust = customers.open(tenant)
    bill = bills.add(tenant, table_session_id=cust.ctx.table_session_id)
    r = client.post(
        PAY, json={"bill_id": str(bill.bill_id), "amount_minor": 100}, headers=cust.with_key(_key())
    )
    assert r.status_code == 503 and r.json()["error"]["code"] == "PAYMENT_PROVIDER_NOT_CONFIGURED"
