"""Route sweep (QA workstream C): every notifications route, unauthenticated, wrong tenant and malformed
input. Never a 5xx; errors always use the standard envelope."""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from test_fixtures.plugin import TenantFixture

pytestmark = pytest.mark.integration

PREFIX = "/notifications"
BODIES: list[Any] = [
    None,
    {},
    [],
    "text",
    {"unexpected": 1},
    *({field: "x\x00"} for field in ("name", "title", "reason", "label", "description", "notes")),
    {"name": "x" * 50_000, "title": "x" * 50_000, "reason": "x" * 50_000},
    {
        "price_minor": 10**40,
        "sort": -(10**40),
        "capacity": "many",
        "user_id": "nope",
        "is_available": "maybe",
    },
]


def _routes(app: FastAPI) -> list[tuple[str, str]]:
    """From the OpenAPI document (included routers are nested, not flat, in app.routes)."""
    out = [
        (method.upper(), path)
        for path, ops in app.openapi()["paths"].items()
        if PREFIX in path
        for method in ops
    ]
    assert out, f"no routes under {PREFIX}"
    return out


def _fill(path: str, location_id: uuid.UUID, value: str) -> str:
    path = path.replace("{location_id}", str(location_id))
    while "{" in path:
        start = path.index("{")
        path = path[:start] + value + path[path.index("}", start) + 1 :]
    return path


def _check(r: Any, problems: list[str], what: str) -> None:
    if r.status_code >= 500:
        problems.append(f"{what}: {r.status_code} {r.text[:200]}")
    elif r.status_code >= 400 and set(r.json().get("error", {})) != {
        "code",
        "message",
        "details",
        "correlation_id",
    }:
        problems.append(f"{what}: bad envelope {r.text[:200]}")


def test_route_sweep(app: FastAPI, tenant: TenantFixture, other_tenant: TenantFixture) -> None:
    client = TestClient(app, raise_server_exceptions=False)
    problems: list[str] = []
    for method, raw in _routes(app):
        staff_route = "{location_id}" in raw
        path = _fill(raw, tenant.location_id, str(uuid.uuid4()))
        what = f"{method} {raw}"
        r = client.request(method, path)
        _check(r, problems, what + " [anonymous]")
        if r.status_code not in (401, 404, 422):  # public QR scan: 404 for an unknown token
            problems.append(f"{what} [anonymous]: {r.status_code}")
        if staff_route:
            r = client.request(method, path, headers=other_tenant.admin.headers)
            _check(r, problems, what + " [other tenant]")
            if r.status_code != 404:
                problems.append(f"{what} [other tenant]: {r.status_code}")
        if raw.count("{") > int(staff_route):
            r = client.request(
                method, _fill(raw, tenant.location_id, "not-a-uuid"), headers=tenant.admin.headers
            )
            _check(r, problems, what + " [bad id]")
        if method in ("POST", "PUT", "PATCH"):
            headers = {**tenant.admin.headers, "Idempotency-Key": f"sweep-{uuid.uuid4().hex}"}
            for body in BODIES:
                kw = {} if body is None else {"json": body}
                _check(
                    client.request(method, path, headers=headers, **kw),
                    problems,
                    f"{what} body={str(body)[:40]}",
                )
        client.cookies.clear()
    assert not problems, "\n".join(problems)
