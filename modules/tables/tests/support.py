"""Test helpers for the tables module (HTTP-level, no internals)."""

from __future__ import annotations

import uuid
from typing import Any

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session
from test_fixtures.plugin import TenantFixture

from shared_kernel.events import Actor, emit


def create_table(client: TestClient, tenant: TenantFixture, label: str | None = None) -> dict[str, Any]:
    r = client.post(
        tenant.url("/tables"),
        headers=tenant.admin.headers,
        json={"label": label or f"T{uuid.uuid4().hex[:5]}", "capacity": 4},
    )
    assert r.status_code == 201, r.text
    return dict(r.json())


def qr_token(client: TestClient, tenant: TenantFixture, table_id: str) -> str:
    r = client.get(tenant.url(f"/tables/{table_id}/qr"), headers=tenant.admin.headers)
    assert r.status_code == 200, r.text
    return str(r.json()["url"].rsplit("/t/", 1)[1])


def scan(client: TestClient, token: str, headers: dict[str, str] | None = None) -> Any:
    r = client.post(f"/api/v1/tables/qr/{token}/sessions", headers=headers or {})
    client.cookies.clear()  # tests pass the customer token explicitly
    return r


def open_session(client: TestClient, tenant: TenantFixture, label: str | None = None) -> dict[str, Any]:
    """Create a table and open a customer session on it."""
    table = create_table(client, tenant, label)
    token = qr_token(client, tenant, table["id"])
    r = scan(client, token)
    assert r.status_code == 201, r.text
    body = dict(r.json())
    return {
        "table": table,
        "qr_token": token,
        "session_id": body["table_session_id"],
        "token": body["token"],
        "headers": {"X-Table-Session": body["token"]},
    }


def get_table(client: TestClient, tenant: TenantFixture, table_id: str) -> dict[str, Any]:
    r = client.get(tenant.url(f"/tables/{table_id}"), headers=tenant.admin.headers)
    assert r.status_code == 200, r.text
    return dict(r.json())


def publish_event(
    db: Session,
    event_type: str,
    tenant: TenantFixture,
    aggregate_id: uuid.UUID | str,
    payload: Any,
) -> None:
    """Emit a contract event as if another module produced it, and commit."""
    emit(
        db,
        event_type,
        tenant_id=tenant.tenant_id,
        location_id=tenant.location_id,
        aggregate_id=uuid.UUID(str(aggregate_id)),
        payload=payload,
        actor=Actor.system("test"),
    )
    db.commit()
