"""A guest who opens the provider page and comes back without paying (browser Back) must be able
to pay again straight away, without ever being able to pay the same balance twice."""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session
from test_fixtures.plugin import TenantFixture

from modules.payments.infrastructure.adapters import fake_gateway
from modules.payments.infrastructure.models import PaymentModel
from modules.payments.tests.api.conftest import Customers, FakeBills

pytestmark = pytest.mark.integration

PAY = "/api/v1/customer/payments"


def _key() -> str:
    return f"key-{uuid.uuid4().hex}"


def _payments(db: Session, bill_id: uuid.UUID) -> list[PaymentModel]:
    db.rollback()
    return list(
        db.execute(
            select(PaymentModel).where(PaymentModel.bill_id == bill_id).order_by(PaymentModel.created_at)
        )
        .scalars()
        .all()
    )


def test_same_amount_resumes_the_abandoned_checkout(
    client: TestClient, tenant: TenantFixture, bills: FakeBills, customers: Customers, db: Session
) -> None:
    cust = customers.open(tenant)
    bill = bills.add(tenant, table_session_id=cust.ctx.table_session_id, total_minor=3000)
    body = {"bill_id": str(bill.bill_id), "amount_minor": 3000, "tip_minor": 300}
    first = client.post(PAY, json=body, headers=cust.with_key(_key()))
    assert first.status_code == 201
    again = client.post(PAY, json=body, headers=cust.with_key(_key()))  # new key: a fresh attempt
    assert again.status_code == 200, again.text
    assert again.json()["payment_id"] == first.json()["payment_id"]
    assert again.json()["redirect_url"] == first.json()["redirect_url"]
    assert len(_payments(db, bill.bill_id)) == 1


def test_different_tip_cancels_the_abandoned_checkout_and_releases_the_balance(
    client: TestClient, tenant: TenantFixture, bills: FakeBills, customers: Customers, db: Session
) -> None:
    cust = customers.open(tenant)
    bill = bills.add(tenant, table_session_id=cust.ctx.table_session_id, total_minor=3000)
    first = client.post(
        PAY,
        json={"bill_id": str(bill.bill_id), "amount_minor": 3000, "tip_minor": 0},
        headers=cust.with_key(_key()),
    )
    assert first.status_code == 201
    second = client.post(
        PAY,
        json={"bill_id": str(bill.bill_id), "amount_minor": 3000, "tip_minor": 450},
        headers=cust.with_key(_key()),
    )
    assert second.status_code == 201, second.text
    old, new = _payments(db, bill.bill_id)
    assert old.status == "FAILED" and old.failure_reason == "SUPERSEDED"
    assert new.status == "PENDING" and new.tip_minor == 450
    # the old provider page can no longer be paid
    assert old.provider_reference is not None
    assert fake_gateway.get_checkout(old.provider_reference).status == "expired"
    r = client.post(
        f"/api/v1/payments/fake-provider/checkouts/{old.provider_reference}/complete",
        json={"outcome": "approve"},
    )
    assert r.status_code == 409


def test_checkout_paid_meanwhile_is_never_released(
    client: TestClient, tenant: TenantFixture, bills: FakeBills, customers: Customers, db: Session
) -> None:
    cust = customers.open(tenant)
    bill = bills.add(tenant, table_session_id=cust.ctx.table_session_id, total_minor=3000)
    first = client.post(
        PAY,
        json={"bill_id": str(bill.bill_id), "amount_minor": 3000, "tip_minor": 0},
        headers=cust.with_key(_key()),
    )
    (old,) = _payments(db, bill.bill_id)
    assert old.provider_reference is not None
    # approved at the provider, webhook not delivered yet
    fake_gateway.complete_checkout(old.provider_reference, "approve")
    second = client.post(
        PAY,
        json={"bill_id": str(bill.bill_id), "amount_minor": 3000, "tip_minor": 100},
        headers=cust.with_key(_key()),
    )
    assert second.status_code == 409 and second.json()["error"]["code"] == "AMOUNT_EXCEEDS_BALANCE"
    (still,) = _payments(db, bill.bill_id)
    assert still.id == old.id and still.status == "PENDING"
    assert first.status_code == 201


def test_other_phone_at_a_shared_table_is_not_affected(
    client: TestClient, tenant: TenantFixture, bills: FakeBills, customers: Customers, db: Session
) -> None:
    a = customers.open(tenant)
    b = customers.open(tenant, table_session_id=a.ctx.table_session_id)
    bill = bills.add(tenant, table_session_id=a.ctx.table_session_id, total_minor=3000)
    ra = client.post(
        PAY,
        json={"bill_id": str(bill.bill_id), "amount_minor": 1000, "tip_minor": 0},
        headers=a.with_key(_key()),
    )
    assert ra.status_code == 201
    rb = client.post(
        PAY,
        json={"bill_id": str(bill.bill_id), "amount_minor": 2000, "tip_minor": 0},
        headers=b.with_key(_key()),
    )
    assert rb.status_code == 201
    assert [p.status for p in _payments(db, bill.bill_id)] == ["PENDING", "PENDING"]


def test_reused_key_with_a_different_body_has_no_side_effect(
    client: TestClient, tenant: TenantFixture, bills: FakeBills, customers: Customers, db: Session
) -> None:
    cust = customers.open(tenant)
    bill = bills.add(tenant, table_session_id=cust.ctx.table_session_id, total_minor=3000)
    key = _key()
    first = client.post(
        PAY,
        json={"bill_id": str(bill.bill_id), "amount_minor": 3000, "tip_minor": 0},
        headers=cust.with_key(key),
    )
    assert first.status_code == 201
    reused = client.post(
        PAY,
        json={"bill_id": str(bill.bill_id), "amount_minor": 3000, "tip_minor": 200},
        headers=cust.with_key(key),
    )
    assert reused.status_code == 422 and reused.json()["error"]["code"] == "IDEMPOTENCY_KEY_REUSED"
    (only,) = _payments(db, bill.bill_id)
    assert only.status == "PENDING"
