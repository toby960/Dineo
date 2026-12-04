"""Integration with the REAL tables session dependency (runs only when tables is enabled)."""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from test_fixtures.plugin import TenantFixture

from modules.payments.tests.api.conftest import FakeBills
from smartserve_api.modules import ENABLED_MODULES

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif("tables" not in ENABLED_MODULES, reason="tables module not enabled"),
]


def test_real_table_token_scopes_payments(
    client: TestClient, tenant: TenantFixture, bills: FakeBills
) -> None:
    t = client.post(
        tenant.url("/tables"), json={"label": f"P{uuid.uuid4().hex[:4]}"}, headers=tenant.admin.headers
    )
    assert t.status_code == 201, t.text
    qr = client.get(tenant.url(f"/tables/{t.json()['id']}/qr"), headers=tenant.admin.headers).json()
    token = qr["url"].rsplit("/t/", 1)[1]
    opened = client.post(f"/api/v1/tables/qr/{token}/sessions")
    assert opened.status_code in (200, 201), opened.text
    client.cookies.clear()
    session = opened.json()
    headers = {"X-Table-Session": session["token"]}
    bill = bills.add(tenant, table_session_id=uuid.UUID(session["table_session_id"]))

    r = client.post(
        "/api/v1/customer/payments",
        json={"bill_id": str(bill.bill_id), "amount_minor": 1000},
        headers={**headers, "Idempotency-Key": f"key-{uuid.uuid4().hex}"},
    )
    assert r.status_code == 201, r.text
    assert (
        client.get(f"/api/v1/customer/payments/{r.json()['payment_id']}", headers=headers).status_code == 200
    )
    # someone else's bill and an unauthenticated device
    other = bills.add(tenant)
    r = client.post(
        "/api/v1/customer/payments",
        json={"bill_id": str(other.bill_id), "amount_minor": 1000},
        headers={**headers, "Idempotency-Key": f"key-{uuid.uuid4().hex}"},
    )
    assert r.status_code == 404
    assert client.get(f"/api/v1/customer/payments/{uuid.uuid4()}").status_code == 401
