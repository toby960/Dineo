"""HTTP-level helpers for ordering API tests (real menu/tables/kitchen modules, no internals)."""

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


def seed_menu(client: TestClient, tenant: TenantFixture) -> dict[str, Any]:
    """Burger (1250, Size group required 1..1: Regular +0 / Large +300, Extras 0..2) and Salad
    (900, tax_category "reduced"). Published."""
    cat = post(client, tenant, "/menu/categories", {"name": "Mains", "sort": 1})
    station = str(uuid.uuid4())
    burger = post(
        client,
        tenant,
        "/menu/items",
        {"category_id": cat["id"], "name": "Burger", "price_minor": 1250, "station_ids": [station]},
    )
    salad = post(
        client,
        tenant,
        "/menu/items",
        {"category_id": cat["id"], "name": "Salad", "price_minor": 900, "tax_category": "reduced", "sort": 2},
    )
    size = post(client, tenant, "/menu/modifier-groups", {"name": "Size", "min_select": 1, "max_select": 1})
    regular = post(client, tenant, f"/menu/modifier-groups/{size['id']}/options", {"name": "Regular"})
    large = post(
        client,
        tenant,
        f"/menu/modifier-groups/{size['id']}/options",
        {"name": "Large", "price_delta_minor": 300, "sort": 1},
    )
    extras = post(
        client, tenant, "/menu/modifier-groups", {"name": "Extras", "min_select": 0, "max_select": 2}
    )
    cheese = post(
        client,
        tenant,
        f"/menu/modifier-groups/{extras['id']}/options",
        {"name": "Cheese", "price_delta_minor": 100},
    )
    bacon = post(
        client,
        tenant,
        f"/menu/modifier-groups/{extras['id']}/options",
        {"name": "Bacon", "price_delta_minor": 200, "sort": 1},
    )
    r = client.put(
        tenant.url(f"/menu/items/{burger['id']}/modifier-groups"),
        headers=tenant.admin.headers,
        json={"group_ids": [size["id"], extras["id"]]},
    )
    assert r.status_code == 200, r.text
    post(client, tenant, "/menu/publish")
    return {
        "burger": burger["id"],
        "salad": salad["id"],
        "size": size["id"],
        "regular": regular["id"],
        "large": large["id"],
        "extras": extras["id"],
        "cheese": cheese["id"],
        "bacon": bacon["id"],
        "station": station,
    }


def open_session(client: TestClient, tenant: TenantFixture) -> dict[str, Any]:
    """Create a table, scan its QR and return {table_id, session_id, headers}."""
    t = post(client, tenant, "/tables", {"label": f"T{uuid.uuid4().hex[:5]}", "capacity": 4})
    qr = client.get(tenant.url(f"/tables/{t['id']}/qr"), headers=tenant.admin.headers).json()["url"]
    s = client.post(f"/api/v1/tables/qr/{qr.rsplit('/t/', 1)[1]}/sessions")
    client.cookies.clear()
    assert s.status_code == 201, s.text
    body = s.json()
    return {
        "table_id": t["id"],
        "label": t["label"],
        "session_id": body["table_session_id"],
        "headers": {"X-Table-Session": body["token"]},
    }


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


def burger_line(menu: dict[str, Any], *options: str, qty: int = 1, note: str | None = None) -> dict[str, Any]:
    line: dict[str, Any] = {
        "menu_item_id": menu["burger"],
        "quantity": qty,
        "modifier_option_ids": [menu[o] for o in (options or ("regular",))],
    }
    if note is not None:
        line["special_instructions"] = note
    return line


def salad_line(menu: dict[str, Any], qty: int = 1) -> dict[str, Any]:
    return {"menu_item_id": menu["salad"], "quantity": qty}


def key() -> str:
    return f"key-{uuid.uuid4().hex}"


def submit(
    client: TestClient,
    session: dict[str, Any],
    items: list[dict[str, Any]],
    *,
    idem: str | None = None,
    expect: int = 201,
) -> Any:
    r = client.post(
        "/api/v1/customer/orders",
        headers={**session["headers"], "Idempotency-Key": idem or key()},
        json={"items": items},
    )
    assert r.status_code == expect, r.text
    return r.json()


def events(db: Session, event_type: str, aggregate_id: str | uuid.UUID | None = None) -> list[dict[str, Any]]:
    """Envelopes from the outbox (fresh snapshot). Validates every payload against the contract."""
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
