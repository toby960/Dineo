"""QA workstream B: payments edge cases (webhooks, outage, idempotency, permissions, card data,
malformed input, wrong tenant, pagination, outbox atomicity). Billing is the in-memory fake
from conftest; real-stack money flows are in modules/billing/tests/api/test_billing_qa.py."""

from __future__ import annotations

import json
import threading
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session
from test_fixtures.plugin import TenantFixture

from modules.payments.application import services as svc
from modules.payments.infrastructure.adapters import fake_gateway
from modules.payments.infrastructure.models import PaymentModel, RefundModel, WebhookEventModel
from modules.payments.tests.api.conftest import Customer, Customers, FakeBills
from modules.payments.tests.api.helpers import outbox_events
from shared_kernel.audit import AuditRecord
from shared_kernel.clock import FixedClock, set_clock
from shared_kernel.db import session_factory
from shared_kernel.events import Actor, OutboxRecord

pytestmark = pytest.mark.integration

PAY = "/api/v1/customer/payments"
WEBHOOK = "/api/v1/payments/webhooks/fake"
PAN = "4242424242424242"


def _key() -> str:
    return f"key-{uuid.uuid4().hex}"


def _envelope(r: Any, status: int, code: str | None = None) -> dict[str, Any]:
    assert r.status_code == status, r.text
    err = r.json()["error"]
    assert err["message"] and isinstance(err["details"], list) and err["correlation_id"]
    if code:
        assert err["code"] == code, err
    return dict(err)


def _pay(
    client: TestClient, cust: Customer, bill_id: uuid.UUID, amount: int, tip: int = 0, key: str | None = None
) -> Any:
    return client.post(
        PAY,
        json={"bill_id": str(bill_id), "amount_minor": amount, "tip_minor": tip},
        headers=cust.with_key(key or _key()),
    )


def _ref(db: Session, payment_id: str) -> str:
    db.rollback()
    p = db.get(PaymentModel, uuid.UUID(payment_id))
    assert p is not None and p.provider_reference
    return p.provider_reference


def _status(db: Session, payment_id: str) -> str:
    db.rollback()
    p = db.get(PaymentModel, uuid.UUID(payment_id))
    assert p is not None
    return p.status


def _send(
    client: TestClient,
    event_type: str,
    data: dict[str, Any],
    *,
    event_id: str | None = None,
    sign: bool = True,
    raw: bytes | None = None,
) -> Any:
    body = (
        raw
        or json.dumps(
            {"id": event_id or f"evt_{uuid.uuid4().hex}", "type": event_type, "created": 0, "data": data}
        ).encode()
    )
    headers = {"Content-Type": "application/json"}
    if sign:
        headers["X-Fake-Signature"] = fake_gateway.sign_webhook(body)
    return client.post(WEBHOOK, content=body, headers=headers)


def _approved_raw(data: dict[str, Any]) -> bytes:
    return json.dumps({"id": "e1", "type": "checkout.approved", "data": data}).encode()


def _webhook_rows(db: Session) -> int:
    db.rollback()
    return len(db.execute(select(WebhookEventModel.id)).all())


def _approved(ref: str, amount: int, **extra: Any) -> dict[str, Any]:
    return {"checkout": ref, "amount_minor": amount, "currency": "USD", **extra}


@pytest.fixture
def started(
    client: TestClient, tenant: TenantFixture, bills: FakeBills, customers: Customers, db: Session
) -> dict[str, Any]:
    cust = customers.open(tenant)
    bill = bills.add(tenant, table_session_id=cust.ctx.table_session_id, total_minor=5000)
    r = _pay(client, cust, bill.bill_id, 5000, tip=500)
    assert r.status_code == 201, r.text
    pid = r.json()["payment_id"]
    return {"cust": cust, "bill": bill, "pid": pid, "ref": _ref(db, pid)}


# ------------------------------------------------------------------ webhooks
@pytest.mark.parametrize(
    ("mutate", "code"),
    [
        ("non_ascii", "WEBHOOK_SIGNATURE_INVALID"),
        ("non_ascii_ts", "WEBHOOK_SIGNATURE_INVALID"),
        ("missing", "WEBHOOK_SIGNATURE_INVALID"),
        ("garbage", "WEBHOOK_SIGNATURE_INVALID"),
        ("wrong_secret", "WEBHOOK_SIGNATURE_INVALID"),
        ("tampered_body", "WEBHOOK_SIGNATURE_INVALID"),
        ("expired", "WEBHOOK_SIGNATURE_EXPIRED"),
        ("future", "WEBHOOK_SIGNATURE_EXPIRED"),
    ],
)
def test_bad_signature_never_pays(
    client: TestClient, db: Session, started: dict[str, Any], mutate: str, code: str
) -> None:
    body = json.dumps(
        {
            "id": f"evt_{uuid.uuid4().hex}",
            "type": "checkout.approved",
            "data": _approved(started["ref"], 5500),
        }
    ).encode()
    now = int(datetime.now(UTC).timestamp())
    headers = {
        # non-ASCII signature value: must be a clean 400, not a TypeError 500
        "non_ascii": {"X-Fake-Signature": f"t={now},v1=\u00e9\u00e9\u00e9".encode()},
        "non_ascii_ts": {"X-Fake-Signature": "t=\u00e9,v1=ab".encode("utf-8")},
        "missing": {},
        "garbage": {"X-Fake-Signature": "nonsense"},
        "wrong_secret": {"X-Fake-Signature": fake_gateway.sign_webhook(body, secret="not-the-secret")},
        "tampered_body": {"X-Fake-Signature": fake_gateway.sign_webhook(body.replace(b"5500", b"5501"))},
        "expired": {"X-Fake-Signature": fake_gateway.sign_webhook(body, timestamp=now - 301)},
        "future": {"X-Fake-Signature": fake_gateway.sign_webhook(body, timestamp=now + 301)},
    }[mutate]
    before = _webhook_rows(db)
    r = client.post(WEBHOOK, content=body, headers=headers)
    _envelope(r, 400, code)
    assert _status(db, started["pid"]) == "PENDING"
    assert outbox_events(db, started["pid"], "payment.succeeded.v1") == []
    assert _webhook_rows(db) == before


@pytest.mark.parametrize(
    "raw",
    [
        b"not json",
        b"[]",
        b'"x"',
        b"{}",
        b'{"id": "e1"}',
        b'{"id": 5, "type": "checkout.approved", "data": {}}',
        _approved_raw({"checkout": "r", "amount_minor": 5500.9, "currency": "USD"}),
        _approved_raw({"checkout": "r", "amount_minor": "5500", "currency": "USD"}),
        _approved_raw({"checkout": "r", "amount_minor": True, "currency": "USD"}),
        _approved_raw({"checkout": "r", "amount_minor": 1, "currency": 840}),
        _approved_raw({"checkout": 7, "amount_minor": 1, "currency": "USD"}),
        b'{"id": "e1", "type": "refund.succeeded", "data": {"checkout": "r", "refund": ["x"]}}',
        ('{"id": "' + "e" * 201 + '", "type": "checkout.approved", "data": {}}').encode(),
        b'{"id": "e\\u0000", "type": "checkout.approved", "data": {}}',
    ],
)
def test_malformed_signed_payload_is_400_not_500(client: TestClient, db: Session, raw: bytes) -> None:
    before = _webhook_rows(db)
    r = _send(client, "", {}, raw=raw)
    _envelope(r, 400, "WEBHOOK_PAYLOAD_INVALID")
    assert _webhook_rows(db) == before


def test_float_amount_cannot_match_by_truncation(
    client: TestClient, db: Session, started: dict[str, Any]
) -> None:
    body = json.dumps(
        {"id": "evt_float", "type": "checkout.approved", "data": _approved(started["ref"], 5500.4)}
    ).encode()
    r = _send(client, "", {}, raw=body)
    _envelope(r, 400, "WEBHOOK_PAYLOAD_INVALID")
    assert _status(db, started["pid"]) == "PENDING"


def test_replay_same_event_and_same_payment_new_event_id(
    client: TestClient, db: Session, started: dict[str, Any]
) -> None:
    data = _approved(started["ref"], 5500)
    first = _send(client, "checkout.approved", data, event_id="evt_same")
    assert first.status_code == 200 and first.json()["outcome"] == "succeeded"
    replay = _send(client, "checkout.approved", data, event_id="evt_same")
    assert replay.json() == {"received": True, "duplicate": True, "outcome": "duplicate"}
    other_id = _send(client, "checkout.approved", data)
    assert other_id.json()["outcome"] == "already_succeeded"
    assert len(outbox_events(db, started["pid"], "payment.succeeded.v1")) == 1


def test_failed_after_succeeded_is_ignored(client: TestClient, db: Session, started: dict[str, Any]) -> None:
    assert (
        _send(client, "checkout.approved", _approved(started["ref"], 5500)).json()["outcome"] == "succeeded"
    )
    late = _send(client, "checkout.declined", _approved(started["ref"], 5500, decline_code="card_declined"))
    assert late.json()["outcome"] == "ignored_stale"
    assert _status(db, started["pid"]) == "SUCCEEDED"
    assert outbox_events(db, started["pid"], "payment.failed.v1") == []


def test_succeeded_after_failed_is_the_truth(
    client: TestClient, db: Session, started: dict[str, Any]
) -> None:
    """A verified capture after a decline means money was taken: it must be credited."""
    assert _send(client, "checkout.declined", _approved(started["ref"], 5500)).json()["outcome"] == "failed"
    assert _status(db, started["pid"]) == "FAILED"
    assert (
        _send(client, "checkout.approved", _approved(started["ref"], 5500)).json()["outcome"] == "succeeded"
    )
    assert _status(db, started["pid"]) == "SUCCEEDED"
    kinds = [e.event_type for e in outbox_events(db, started["pid"])]
    assert kinds == ["payment.initiated.v1", "payment.failed.v1", "payment.succeeded.v1"]


def test_unknown_reference_and_unknown_provider(client: TestClient, db: Session) -> None:
    before = _webhook_rows(db)
    r = _send(client, "checkout.approved", _approved("fk_does_not_exist", 100))
    _envelope(r, 404, "WEBHOOK_PAYMENT_UNKNOWN")
    assert _webhook_rows(db) == before  # nothing recorded: the provider's retry is processed later
    _envelope(client.post("/api/v1/payments/webhooks/stripe", content=b"{}"), 404)


def test_concurrent_duplicate_webhooks_processed_once(
    client: TestClient, db: Session, started: dict[str, Any]
) -> None:
    body = json.dumps(
        {"id": "evt_race", "type": "checkout.approved", "data": _approved(started["ref"], 5500)}
    ).encode()
    n = 5
    barrier = threading.Barrier(n)
    out: list[Any] = []

    def go() -> None:
        barrier.wait()
        out.append(_send(client, "", {}, raw=body))

    threads = [threading.Thread(target=go) for _ in range(n)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sorted(r.status_code for r in out) == [200] * n
    assert sorted(r.json()["outcome"] for r in out) == ["duplicate"] * (n - 1) + ["succeeded"]
    assert len(outbox_events(db, started["pid"], "payment.succeeded.v1")) == 1


def test_redirect_and_polling_alone_never_pay(
    client: TestClient, db: Session, started: dict[str, Any]
) -> None:
    for _ in range(3):
        assert (
            client.get(f"{PAY}/{started['pid']}", headers=started["cust"].headers).json()["status"]
            == "PENDING"
        )
        assert client.get(f"/api/v1/payments/fake-provider/checkouts/{started['ref']}").status_code == 200
    assert outbox_events(db, started["pid"], "payment.succeeded.v1") == []


# ------------------------------------------------------------------ outage, holds, policy
def test_outage_and_timeout_are_failed_503_and_do_not_reserve(
    client: TestClient,
    tenant: TenantFixture,
    bills: FakeBills,
    customers: Customers,
    db: Session,
    provider: fake_gateway.FakeProviderControls,
) -> None:
    cust = customers.open(tenant)
    bill = bills.add(tenant, table_session_id=cust.ctx.table_session_id, total_minor=3000)
    for setup in ("outage", "timeout"):
        provider.reset()
        if setup == "outage":
            provider.outage = True
        else:
            provider.latency_seconds = 11.0
        k = _key()
        err = _envelope(_pay(client, cust, bill.bill_id, 3000, key=k), 503, "PROVIDER_UNAVAILABLE")
        assert err["details"][0]["status"] == "FAILED"
        _envelope(_pay(client, cust, bill.bill_id, 3000, key=k), 503, "PROVIDER_UNAVAILABLE")  # replay
    provider.reset()
    ok = _pay(client, cust, bill.bill_id, 3000)  # FAILED attempts reserve nothing
    assert ok.status_code == 201, ok.text
    db.rollback()
    rows = list(db.execute(select(PaymentModel).where(PaymentModel.bill_id == bill.bill_id)).scalars())
    assert sorted(p.status for p in rows) == ["FAILED", "FAILED", "PENDING"]
    for p in rows:
        assert outbox_events(db, p.id, "payment.succeeded.v1") == []


def test_pending_checkout_keeps_its_reservation_while_it_can_still_be_approved(
    client: TestClient, tenant: TenantFixture, bills: FakeBills, customers: Customers, db: Session
) -> None:
    """Regression: the hold (15 min) was shorter than the provider checkout lifetime (30 min),
    so a second guest could pay the whole balance while the first checkout could still be
    approved -> the bill was collected twice."""
    clock = FixedClock(datetime.now(UTC))
    set_clock(clock)
    a = customers.open(tenant)
    sid = a.ctx.table_session_id
    b = customers.open(tenant, table_session_id=sid)  # second device on the same table
    bill = bills.add(tenant, table_session_id=sid, total_minor=4000)
    first = _pay(client, a, bill.bill_id, 4000)
    assert first.status_code == 201
    clock.advance(minutes=20)
    _envelope(_pay(client, b, bill.bill_id, 4000), 409, "AMOUNT_EXCEEDS_BALANCE")
    # the first guest can still finish the hosted page
    ref = _ref(db, first.json()["payment_id"])
    done = client.post(
        f"/api/v1/payments/fake-provider/checkouts/{ref}/complete", json={"outcome": "approve"}
    )
    assert done.status_code == 200 and done.json()["webhook_outcome"] == "succeeded", done.text
    # once a checkout has expired at the provider (+ skew) its hold is released
    c = _pay(client, a, bill.bill_id, 1)  # nothing left: collected bound
    _envelope(c, 409, "AMOUNT_EXCEEDS_BALANCE")
    assert svc.pending_hold() >= fake_gateway.CHECKOUT_TTL


def test_expired_pending_releases_the_balance(
    client: TestClient, tenant: TenantFixture, bills: FakeBills, customers: Customers
) -> None:
    clock = FixedClock(datetime.now(UTC))
    set_clock(clock)
    cust = customers.open(tenant)
    bill = bills.add(tenant, table_session_id=cust.ctx.table_session_id, total_minor=4000)
    assert _pay(client, cust, bill.bill_id, 4000).status_code == 201
    clock.advance(seconds=(svc.pending_hold() + timedelta(seconds=1)).total_seconds())
    assert _pay(client, cust, bill.bill_id, 4000).status_code == 201


def test_split_disabled_requires_full_balance_from_guests_only(
    client: TestClient, tenant: TenantFixture, bills: FakeBills, customers: Customers
) -> None:
    cur = client.get(tenant.url("/settings"), headers=tenant.admin.headers).json()["settings"]
    cur["split_bill_policy"] = "disabled"
    assert client.put(tenant.url("/settings"), headers=tenant.admin.headers, json=cur).status_code == 200
    cust = customers.open(tenant)
    bill = bills.add(tenant, table_session_id=cust.ctx.table_session_id, total_minor=3000)
    _envelope(_pay(client, cust, bill.bill_id, 1000), 422, "PARTIAL_PAYMENT_NOT_ALLOWED")
    # staff may still take a partial cash payment (human fallback)
    r = client.post(
        tenant.url(f"/bills/{bill.bill_id}/manual-payments"),
        headers={**tenant.admin.headers, "Idempotency-Key": _key()},
        json={"amount_minor": 1000, "method": "cash"},
    )
    assert r.status_code == 201, r.text
    bills.update(bill.bill_id, paid_minor=1000, balance_due_minor=2000, status="PARTIALLY_PAID")
    assert _pay(client, cust, bill.bill_id, 2000, tip=100).status_code == 201


# ------------------------------------------------------------------ idempotency
def test_concurrent_initiation_with_one_key_creates_one_payment(
    client: TestClient, tenant: TenantFixture, bills: FakeBills, customers: Customers, db: Session
) -> None:
    cust = customers.open(tenant)
    bill = bills.add(tenant, table_session_id=cust.ctx.table_session_id, total_minor=3000)
    k = _key()
    n = 5
    barrier = threading.Barrier(n)
    out: list[Any] = []

    def go() -> None:
        barrier.wait()
        out.append(_pay(client, cust, bill.bill_id, 3000, key=k))

    threads = [threading.Thread(target=go) for _ in range(n)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert all(r.status_code in (201, 409) for r in out), [r.text for r in out]
    ids = {r.json()["payment_id"] for r in out if r.status_code == 201}
    assert len(ids) == 1
    db.rollback()
    assert (
        len(db.execute(select(PaymentModel).where(PaymentModel.bill_id == bill.bill_id)).scalars().all()) == 1
    )
    # same key, different body: rejected, not replayed
    _envelope(_pay(client, cust, bill.bill_id, 2999, key=k), 422, "IDEMPOTENCY_KEY_REUSED")
    for bad in (None, "short", "x" * 201):
        hdr = cust.headers if bad is None else {**cust.headers, "Idempotency-Key": bad}
        r = client.post(PAY, json={"bill_id": str(bill.bill_id), "amount_minor": 1}, headers=hdr)
        _envelope(r, 422, "IDEMPOTENCY_KEY_REQUIRED")


# ------------------------------------------------------------------ permissions & audit
@pytest.mark.parametrize(
    ("role", "manual", "refund", "read"),
    [
        ("kitchen", 403, 403, 403),
        ("server", 403, 403, 200),
        ("auditor", 403, 403, 200),
        ("cashier", 201, 403, 200),
        ("manager", 201, 201, 200),
    ],
)
def test_manual_payment_and_refund_permissions(
    client: TestClient,
    tenant: TenantFixture,
    bills: FakeBills,
    db: Session,
    role: str,
    manual: int,
    refund: int,
    read: int,
) -> None:
    user = tenant.staff(role)
    bill = bills.add(tenant, total_minor=10_000)
    r = client.post(
        tenant.url(f"/bills/{bill.bill_id}/manual-payments"),
        headers={**user.headers, "Idempotency-Key": _key()},
        json={"amount_minor": 1000, "tip_minor": 0, "method": "cash"},
    )
    assert r.status_code == manual, r.text
    pay = client.post(
        tenant.url(f"/bills/{bill.bill_id}/manual-payments"),
        headers={**tenant.admin.headers, "Idempotency-Key": _key()},
        json={"amount_minor": 1000, "tip_minor": 0, "method": "external_terminal"},
    ).json()
    rr = client.post(
        tenant.url(f"/payments/{pay['payment_id']}/refunds"),
        headers={**user.headers, "Idempotency-Key": _key()},
        json={"amount_minor": 100, "reason": "cold soup"},
    )
    assert rr.status_code == refund, rr.text
    assert client.get(tenant.url("/payments"), headers=user.headers).status_code == read
    db.rollback()
    audited = {
        a.action
        for a in db.execute(select(AuditRecord).where(AuditRecord.tenant_id == tenant.tenant_id)).scalars()
    }
    assert "payment.manual_recorded" in audited
    if refund == 201:
        refund_audits = (
            db.execute(
                select(AuditRecord).where(
                    AuditRecord.action == "payment.refund_requested",
                    AuditRecord.actor_id.contains(str(user.user_id)),
                )
            )
            .scalars()
            .all()
        )
        assert len(refund_audits) == 1 and refund_audits[0].details["amount_minor"] == 100


def test_refund_reason_is_sanitized_and_nul_rejected(
    client: TestClient, tenant: TenantFixture, bills: FakeBills, db: Session
) -> None:
    bill = bills.add(tenant, total_minor=10_000)
    pay = client.post(
        tenant.url(f"/bills/{bill.bill_id}/manual-payments"),
        headers={**tenant.admin.headers, "Idempotency-Key": _key()},
        json={"amount_minor": 1000, "method": "cash"},
    ).json()
    url = tenant.url(f"/payments/{pay['payment_id']}/refunds")
    for reason in ("\x00", " ​\t\n "):
        r = client.post(
            url,
            headers={**tenant.admin.headers, "Idempotency-Key": _key()},
            json={"amount_minor": 1, "reason": reason},
        )
        _envelope(r, 422)
    r = client.post(
        url,
        headers={**tenant.admin.headers, "Idempotency-Key": _key()},
        json={"amount_minor": 1, "reason": "bad\x00 <script>x</script>\n\u05e9\u05dc\u05d5\u05dd 🍕"},
    )
    assert r.status_code == 201, r.text
    db.rollback()
    row = db.execute(
        select(RefundModel).where(RefundModel.payment_id == uuid.UUID(pay["payment_id"]))
    ).scalar_one()
    assert row.reason == "bad <script>x</script> \u05e9\u05dc\u05d5\u05dd 🍕"


# ------------------------------------------------------------------ card data
def test_no_card_data_accepted_stored_or_logged(
    client: TestClient,
    tenant: TenantFixture,
    bills: FakeBills,
    customers: Customers,
    db: Session,
    caplog: pytest.LogCaptureFixture,
) -> None:
    cust = customers.open(tenant)
    bill = bills.add(tenant, table_session_id=cust.ctx.table_session_id, total_minor=3000)
    for field in ("card_number", "pan", "cvv", "cvc", "expiry"):
        r = client.post(
            PAY,
            json={"bill_id": str(bill.bill_id), "amount_minor": 3000, field: PAN},
            headers=cust.with_key(_key()),
        )
        _envelope(r, 422)
        assert PAN not in r.text  # validation errors never echo the input
    ok = _pay(client, cust, bill.bill_id, 3000)
    assert ok.status_code == 201
    ref = _ref(db, ok.json()["payment_id"])
    # the provider (fake) may send extra card-ish fields; we never persist them
    r = _send(client, "checkout.approved", _approved(ref, 3000, card_number=PAN, last4="4242"))
    assert r.json()["outcome"] == "succeeded"
    db.rollback()
    blobs = [json.dumps(e.envelope) for e in db.execute(select(OutboxRecord)).scalars()]
    blobs += [json.dumps(a.details) for a in db.execute(select(AuditRecord)).scalars()]
    blobs += [repr(w.__dict__) for w in db.execute(select(WebhookEventModel)).scalars()]
    blobs += [repr(p.__dict__) for p in db.execute(select(PaymentModel)).scalars()]
    assert not any(PAN in b for b in blobs)
    assert PAN not in caplog.text


# ------------------------------------------------------------------ malformed input, tenant, pagination
@pytest.mark.parametrize(
    "body",
    [
        {"amount_minor": 1},
        {"bill_id": "nope", "amount_minor": 1},
        {"bill_id": "{bill}", "amount_minor": 0},
        {"bill_id": "{bill}", "amount_minor": -5},
        {"bill_id": "{bill}", "amount_minor": 1.5},
        {"bill_id": "{bill}", "amount_minor": 10**13},
        {"bill_id": "{bill}", "amount_minor": 10**30},
        {"bill_id": "{bill}", "amount_minor": 100, "tip_minor": -1},
        {"bill_id": "{bill}", "amount_minor": 100, "total_minor": 1},
        [],
        "x",
        None,
    ],
)
def test_customer_payment_malformed_input(
    client: TestClient, tenant: TenantFixture, bills: FakeBills, customers: Customers, body: Any
) -> None:
    cust = customers.open(tenant)
    bill = bills.add(tenant, table_session_id=cust.ctx.table_session_id, total_minor=3000)
    if isinstance(body, dict):
        body = {k: (str(bill.bill_id) if v == "{bill}" else v) for k, v in body.items()}
    r = client.post(PAY, json=body, headers=cust.with_key(_key()))
    _envelope(r, 422)


def test_tip_and_amount_business_rules(
    client: TestClient, tenant: TenantFixture, bills: FakeBills, customers: Customers
) -> None:
    cust = customers.open(tenant)
    bill = bills.add(tenant, table_session_id=cust.ctx.table_session_id, total_minor=3000, allow_tips=False)
    _envelope(_pay(client, cust, bill.bill_id, 3000, tip=1), 422, "TIPS_NOT_ALLOWED")
    _envelope(_pay(client, cust, bill.bill_id, 3001), 409, "AMOUNT_EXCEEDS_BALANCE")
    for st in ("SETTLED", "VOID"):
        b2 = bills.add(tenant, table_session_id=cust.ctx.table_session_id, status=st)
        _envelope(_pay(client, cust, b2.bill_id, 1), 409, "BILL_NOT_PAYABLE")


def test_wrong_tenant_on_every_payments_route_and_pagination(
    client: TestClient,
    tenant: TenantFixture,
    other_tenant: TenantFixture,
    bills: FakeBills,
    customers: Customers,
    db: Session,
) -> None:
    cust = customers.open(tenant)
    bill = bills.add(tenant, table_session_id=cust.ctx.table_session_id, total_minor=3000)
    pay = client.post(
        tenant.url(f"/bills/{bill.bill_id}/manual-payments"),
        headers={**tenant.admin.headers, "Idempotency-Key": _key()},
        json={"amount_minor": 1000, "method": "cash"},
    ).json()
    pid = pay["payment_id"]
    oh = {**other_tenant.admin.headers, "Idempotency-Key": _key()}
    routes = [
        ("get", f"/payments/{pid}", None),
        ("post", f"/payments/{pid}/refunds", {"amount_minor": 1, "reason": "x"}),
        ("post", f"/bills/{bill.bill_id}/manual-payments", {"amount_minor": 1, "method": "cash"}),
    ]
    for method, path, body in routes:
        r = client.request(method, other_tenant.url(path), headers=oh, json=body)
        assert r.status_code == 404, (path, r.text)
        r = client.request(method, tenant.url(path), headers=oh, json=body)
        assert r.status_code in (403, 404), (path, r.text)
    assert client.get(other_tenant.url("/payments"), headers=oh).json()["total"] == 0
    # other tenant's customer session cannot read or pay this tenant's bill/payment
    stranger = customers.open(other_tenant)
    _envelope(client.get(f"{PAY}/{pid}", headers=stranger.headers), 404)
    _envelope(_pay(client, stranger, bill.bill_id, 1), 404)
    # malformed ids and query params
    h = tenant.admin.headers
    _envelope(client.get(tenant.url("/payments/not-a-uuid"), headers=h), 422)
    _envelope(client.get(f"{PAY}/not-a-uuid", headers=cust.headers), 422)
    for q in ("limit=0", "limit=201", "offset=-1", "status=BOGUS", "bill_id=zzz"):
        _envelope(client.get(tenant.url(f"/payments?{q}"), headers=h), 422)
    for q in ("", "?date=2026-13-01", "?date=yesterday"):
        _envelope(client.get(tenant.url(f"/payments/reconciliation{q}"), headers=h), 422)
    page = client.get(tenant.url("/payments?limit=200"), headers=h).json()
    assert page["total"] == 1 and page["limit"] == 200
    # no foreign request created a refund
    db.rollback()
    assert (
        db.execute(select(RefundModel).where(RefundModel.payment_id == uuid.UUID(pid))).scalars().all() == []
    )


# ------------------------------------------------------------------ outbox atomicity
def test_rolled_back_manual_payment_publishes_nothing(
    tenant: TenantFixture, bills: FakeBills, db: Session
) -> None:
    bill = bills.add(tenant, total_minor=3000)
    s = session_factory()()
    try:
        p = svc.record_manual_payment(
            s,
            svc.PayerContext(tenant.tenant_id, tenant.location_id, Actor(type="staff", id="u1")),
            bill_id=bill.bill_id,
            amount_minor=3000,
            tip_minor=0,
            method=svc.PaymentMethod.CASH,
        )
        s.flush()
        assert (
            len(s.execute(select(OutboxRecord).where(OutboxRecord.aggregate_id == p.id)).scalars().all()) == 2
        )
        pid = p.id
        s.rollback()
    finally:
        s.close()
    assert outbox_events(db, pid) == []
    assert db.get(PaymentModel, pid) is None


def test_concurrent_refunds_cannot_exceed_the_charged_total(
    client: TestClient, tenant: TenantFixture, bills: FakeBills, db: Session
) -> None:
    bill = bills.add(tenant, total_minor=10_000)
    pay = client.post(
        tenant.url(f"/bills/{bill.bill_id}/manual-payments"),
        headers={**tenant.admin.headers, "Idempotency-Key": _key()},
        json={"amount_minor": 1000, "tip_minor": 100, "method": "cash"},
    ).json()
    url = tenant.url(f"/payments/{pay['payment_id']}/refunds")
    n = 5
    barrier = threading.Barrier(n)
    out: list[Any] = []

    def go() -> None:
        barrier.wait()
        out.append(
            client.post(
                url,
                headers={**tenant.admin.headers, "Idempotency-Key": _key()},
                json={"amount_minor": 1100, "reason": "full refund"},
            )
        )

    threads = [threading.Thread(target=go) for _ in range(n)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sorted(r.status_code for r in out) == [201] + [409] * (n - 1), [r.text for r in out]
    db.rollback()
    refunds = (
        db.execute(select(RefundModel).where(RefundModel.payment_id == uuid.UUID(pay["payment_id"])))
        .scalars()
        .all()
    )
    assert sum(r.amount_minor for r in refunds if r.status == "SUCCEEDED") == 1100
    assert len(outbox_events(db, pay["payment_id"], "payment.refunded.v1")) == 1


# ------------------------------------------------------------------ LT-5: initiation in three steps
def _bill_lock_free(bill_id: uuid.UUID) -> bool:
    from sqlalchemy import func

    s = session_factory()()
    try:
        return bool(
            s.execute(
                select(func.pg_try_advisory_xact_lock(func.hashtextextended(f"payments.bill:{bill_id}", 0)))
            ).scalar_one()
        )
    finally:
        s.rollback()
        s.close()


def test_provider_is_called_outside_any_transaction_or_lock(
    client: TestClient,
    tenant: TenantFixture,
    bills: FakeBills,
    customers: Customers,
    db: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cust = customers.open(tenant)
    bill = bills.add(tenant, table_session_id=cust.ctx.table_session_id, total_minor=3000)
    original = fake_gateway.FakePaymentGateway.create_checkout
    seen: dict[str, Any] = {}

    def spy(self: fake_gateway.FakePaymentGateway, request: Any) -> Any:
        # step 1 is committed (visible to others) and the bill lock is free during the call
        s = session_factory()()
        try:
            p = s.get(PaymentModel, request.payment_id)
            seen["committed"] = p is not None and p.status == "PENDING" and p.provider_reference is None
        finally:
            s.close()
        seen["lock_free"] = _bill_lock_free(bill.bill_id)
        return original(self, request)

    monkeypatch.setattr(fake_gateway.FakePaymentGateway, "create_checkout", spy)
    r = _pay(client, cust, bill.bill_id, 3000)
    assert r.status_code == 201 and r.json()["redirect_url"], r.text
    assert seen == {"committed": True, "lock_free": True}
    assert _ref(db, r.json()["payment_id"])


def test_webhook_before_step_three_settles_correctly(
    client: TestClient,
    tenant: TenantFixture,
    bills: FakeBills,
    customers: Customers,
    db: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cust = customers.open(tenant)
    bill = bills.add(tenant, table_session_id=cust.ctx.table_session_id, total_minor=3000)
    original = fake_gateway.FakePaymentGateway.create_checkout

    def approve_immediately(self: fake_gateway.FakePaymentGateway, request: Any) -> Any:
        checkout = original(self, request)
        headers, raw = fake_gateway.complete_checkout(checkout.provider_reference, "approve")
        s = session_factory()()
        try:
            result = svc.handle_webhook(s, "fake", headers, raw)
            s.commit()
        finally:
            s.close()
        assert result.outcome == "succeeded"  # matched by merchant reference, before step 3
        return checkout

    monkeypatch.setattr(fake_gateway.FakePaymentGateway, "create_checkout", approve_immediately)
    r = _pay(client, cust, bill.bill_id, 3000)
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["status"] == "SUCCEEDED" and body["redirect_url"] is None  # nothing left to pay
    assert _status(db, body["payment_id"]) == "SUCCEEDED"
    assert len(outbox_events(db, body["payment_id"], "payment.succeeded.v1")) == 1
    assert _ref(db, body["payment_id"]).startswith("fk_")


def test_crash_between_steps_replay_resumes_and_never_shows_success(
    client: TestClient,
    tenant: TenantFixture,
    bills: FakeBills,
    customers: Customers,
    db: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cust = customers.open(tenant)
    bill = bills.add(tenant, table_session_id=cust.ctx.table_session_id, total_minor=3000)
    original = fake_gateway.FakePaymentGateway.create_checkout
    calls = {"n": 0}

    def crash_once(self: fake_gateway.FakePaymentGateway, request: Any) -> Any:
        calls["n"] += 1
        checkout = original(self, request)
        if calls["n"] == 1:
            raise RuntimeError("process died after the provider call")
        return checkout

    monkeypatch.setattr(fake_gateway.FakePaymentGateway, "create_checkout", crash_once)
    k = _key()
    with pytest.raises(RuntimeError):
        _pay(client, cust, bill.bill_id, 3000, key=k)
    db.rollback()
    orphan = db.execute(select(PaymentModel).where(PaymentModel.bill_id == bill.bill_id)).scalar_one()
    assert (orphan.status, orphan.provider_reference) == ("PENDING", None)
    g = client.get(f"{PAY}/{orphan.id}", headers=cust.headers)
    assert g.json()["status"] == "PENDING"  # never success
    # the in-progress initiation still reserves the balance
    _envelope(_pay(client, cust, bill.bill_id, 3000), 409, "AMOUNT_EXCEEDS_BALANCE")
    # replaying the same key resumes: same payment, same provider checkout (idempotent)
    r = _pay(client, cust, bill.bill_id, 3000, key=k)
    assert r.status_code == 201 and r.json()["payment_id"] == str(orphan.id) and r.json()["redirect_url"]
    again = _pay(client, cust, bill.bill_id, 3000, key=k)
    assert again.json() == r.json() and calls["n"] == 2  # final body stored: no further provider call
    db.rollback()
    assert (
        len(db.execute(select(PaymentModel).where(PaymentModel.bill_id == bill.bill_id)).scalars().all()) == 1
    )


def test_abandoned_initiation_expires_but_a_late_approval_is_still_credited(
    client: TestClient,
    tenant: TenantFixture,
    bills: FakeBills,
    customers: Customers,
    db: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clock = FixedClock(datetime.now(UTC))
    set_clock(clock)
    cust = customers.open(tenant)
    bill = bills.add(tenant, table_session_id=cust.ctx.table_session_id, total_minor=3000)
    original = fake_gateway.FakePaymentGateway.create_checkout
    refs: list[str] = []

    def crash(self: fake_gateway.FakePaymentGateway, request: Any) -> Any:
        checkout = original(self, request)
        refs.append(checkout.provider_reference)
        raise RuntimeError("crash")

    monkeypatch.setattr(fake_gateway.FakePaymentGateway, "create_checkout", crash)
    k = _key()
    with pytest.raises(RuntimeError):
        _pay(client, cust, bill.bill_id, 3000, key=k)
    monkeypatch.setattr(fake_gateway.FakePaymentGateway, "create_checkout", original)
    clock.advance(seconds=svc.INITIATION_GRACE.total_seconds() + 1)
    # no longer blocks the bill; it is marked FAILED (no success)
    fresh = _pay(client, cust, bill.bill_id, 3000)
    assert fresh.status_code == 201, fresh.text
    db.rollback()
    orphan = db.execute(
        select(PaymentModel).where(
            PaymentModel.bill_id == bill.bill_id, PaymentModel.id != uuid.UUID(fresh.json()["payment_id"])
        )
    ).scalar_one()
    assert (orphan.status, orphan.failure_reason) == ("FAILED", "INITIATION_ABANDONED")
    err = _envelope(_pay(client, cust, bill.bill_id, 3000, key=k), 503, "PROVIDER_UNAVAILABLE")
    assert err["details"][0]["failure_reason"] == "INITIATION_ABANDONED"
    # the provider-side checkout existed and is approved anyway: the money is real, credit it
    done = client.post(
        f"/api/v1/payments/fake-provider/checkouts/{refs[0]}/complete", json={"outcome": "approve"}
    )
    assert done.status_code == 200 and done.json()["webhook_outcome"] == "succeeded", done.text
    assert _status(db, str(orphan.id)) == "SUCCEEDED"
    assert len(outbox_events(db, orphan.id, "payment.succeeded.v1")) == 1


def test_provider_timeout_leaves_no_lock_and_a_clear_failed_state(
    client: TestClient,
    tenant: TenantFixture,
    bills: FakeBills,
    customers: Customers,
    db: Session,
    provider: fake_gateway.FakeProviderControls,
) -> None:
    cust = customers.open(tenant)
    bill = bills.add(tenant, table_session_id=cust.ctx.table_session_id, total_minor=3000)
    provider.latency_seconds = 11.0  # > gateway timeout
    err = _envelope(_pay(client, cust, bill.bill_id, 3000), 503, "PROVIDER_UNAVAILABLE")
    pid = err["details"][0]["payment_id"]
    assert _status(db, pid) == "FAILED"
    kinds = [e.event_type for e in outbox_events(db, pid)]
    assert kinds == ["payment.initiated.v1", "payment.failed.v1"]
    assert _bill_lock_free(bill.bill_id)
