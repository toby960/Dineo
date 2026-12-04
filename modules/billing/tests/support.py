"""HTTP-level helpers for billing API tests (real menu/tables/ordering modules, no internals)."""

from __future__ import annotations

import uuid
from typing import Any

from fastapi.testclient import TestClient
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session
from test_fixtures.plugin import TenantFixture

from contracts.events import validate_payload
from shared_kernel.events import Actor, OutboxRecord, emit


def post(client: TestClient, tenant: TenantFixture, path: str, body: dict[str, Any] | None = None) -> Any:
    r = client.post(tenant.url(path), headers=tenant.admin.headers, json=body)
    assert r.status_code in (200, 201), r.text
    return r.json()


def seed_menu(client: TestClient, tenant: TenantFixture) -> dict[str, str]:
    """Steak 2000 (standard), Soup 1050 (reduced), Water 0 (standard). Published."""
    cat = post(client, tenant, "/menu/categories", {"name": "Food"})
    out = {}
    for name, price, cat_ in (
        ("Steak", 2000, "standard"),
        ("Soup", 1050, "reduced"),
        ("Water", 0, "standard"),
    ):
        item = post(
            client,
            tenant,
            "/menu/items",
            {"category_id": cat["id"], "name": name, "price_minor": price, "tax_category": cat_},
        )
        out[name.lower()] = item["id"]
    post(client, tenant, "/menu/publish")
    return out


def open_session(client: TestClient, tenant: TenantFixture) -> dict[str, Any]:
    t = post(client, tenant, "/tables", {"label": f"B{uuid.uuid4().hex[:5]}", "capacity": 4})
    qr = client.get(tenant.url(f"/tables/{t['id']}/qr"), headers=tenant.admin.headers).json()["url"]
    s = client.post(f"/api/v1/tables/qr/{qr.rsplit('/t/', 1)[1]}/sessions")
    client.cookies.clear()
    assert s.status_code == 201, s.text
    body = s.json()
    return {
        "table_id": t["id"],
        "session_id": body["table_session_id"],
        "headers": {"X-Table-Session": body["token"]},
    }


def order(client: TestClient, session: dict[str, Any], *items: tuple[str, int]) -> dict[str, Any]:
    r = client.post(
        "/api/v1/customer/orders",
        headers={**session["headers"], "Idempotency-Key": f"key-{uuid.uuid4().hex}"},
        json={"items": [{"menu_item_id": i, "quantity": q} for i, q in items]},
    )
    assert r.status_code == 201, r.text
    return dict(r.json())


def table_status(client: TestClient, tenant: TenantFixture, table_id: str) -> str:
    r = client.get(tenant.url(f"/tables/{table_id}"), headers=tenant.admin.headers)
    assert r.status_code == 200, r.text
    return str(r.json()["status"])


def update_settings(client: TestClient, tenant: TenantFixture, **changes: Any) -> dict[str, Any]:
    cur = client.get(tenant.url("/settings"), headers=tenant.admin.headers).json()["settings"]
    cur.update(changes)
    r = client.put(tenant.url("/settings"), headers=tenant.admin.headers, json=cur)
    assert r.status_code == 200, r.text
    return dict(r.json())


def events(db: Session, event_type: str, aggregate_id: str | uuid.UUID | None = None) -> list[dict[str, Any]]:
    """Envelopes from the outbox (fresh snapshot); every payload is validated against the contract."""
    db.rollback()
    q = select(OutboxRecord).where(OutboxRecord.event_type == event_type)
    if aggregate_id is not None:
        q = q.where(OutboxRecord.aggregate_id == uuid.UUID(str(aggregate_id)))
    rows = list(db.execute(q.order_by(OutboxRecord.seq)).scalars())
    for r in rows:
        validate_payload(r.event_type, r.envelope["payload"])
    return [r.envelope for r in rows]


def publish(
    db: Session, tenant: TenantFixture, event_type: str, aggregate_id: Any, payload: BaseModel
) -> None:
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
