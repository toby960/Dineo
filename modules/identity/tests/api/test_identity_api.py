from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session
from test_fixtures.plugin import BOOTSTRAP, DEFAULT_PASSWORD, TenantFixture

from shared_kernel.audit import AuditRecord

pytestmark = pytest.mark.integration


def test_login_me_and_bad_credentials(client: TestClient, tenant: TenantFixture) -> None:
    r = client.get("/api/v1/auth/me", headers=tenant.admin.headers)
    assert r.status_code == 200
    body = r.json()
    assert body["tenant_id"] == str(tenant.tenant_id)
    assert "users.manage" in body["permissions_by_location"]["*"]
    assert "password_hash" not in r.text

    bad = client.post("/api/v1/auth/login", json={"email": tenant.admin.email, "password": "nope"})
    assert bad.status_code == 401
    assert bad.json()["error"]["code"] == "INVALID_CREDENTIALS"
    unknown = client.post("/api/v1/auth/login", json={"email": "x@nowhere.test", "password": "nope"})
    assert unknown.json()["error"]["code"] == "INVALID_CREDENTIALS"


def test_unauthenticated_and_error_envelope(client: TestClient) -> None:
    r = client.get("/api/v1/auth/me")
    assert r.status_code == 401
    err = r.json()["error"]
    assert err["code"] == "UNAUTHENTICATED" and err["correlation_id"]
    assert r.headers["X-Correlation-Id"] == err["correlation_id"]


def test_login_rate_limited(client: TestClient, tenant: TenantFixture) -> None:
    codes = [
        client.post("/api/v1/auth/login", json={"email": tenant.admin.email, "password": "wrong"}).status_code
        for _ in range(12)
    ]
    assert codes[-1] == 429


def test_cookie_auth_requires_csrf_for_writes(client: TestClient, tenant: TenantFixture) -> None:
    r = client.post("/api/v1/auth/login", json={"email": tenant.admin.email, "password": DEFAULT_PASSWORD})
    csrf = r.json()["csrf_token"]
    assert client.get("/api/v1/auth/me").status_code == 200  # cookie works for reads
    no_csrf = client.post("/api/v1/locations", json={"name": "Second"})
    assert no_csrf.status_code == 403 and no_csrf.json()["error"]["code"] == "CSRF_FAILED"
    ok = client.post("/api/v1/locations", json={"name": "Second"}, headers={"X-CSRF-Token": csrf})
    assert ok.status_code == 201
    client.cookies.clear()


def test_user_management_roles_and_revocation(client: TestClient, tenant: TenantFixture) -> None:
    server = tenant.staff("server")
    # server cannot manage users
    assert client.get("/api/v1/users", headers=server.headers).status_code == 403
    users = client.get("/api/v1/users", headers=tenant.admin.headers).json()
    assert {u["email"] for u in users} >= {server.email, tenant.admin.email}

    # deactivation revokes existing tokens immediately
    r = client.patch(
        f"/api/v1/users/{server.user_id}", headers=tenant.admin.headers, json={"status": "deactivated"}
    )
    assert r.status_code == 200
    me = client.get("/api/v1/auth/me", headers=server.headers)
    assert me.status_code == 401 and me.json()["error"]["code"] == "SESSION_REVOKED"


def test_manager_cannot_grant_admin(client: TestClient, tenant: TenantFixture) -> None:
    manager = tenant.staff("manager")
    r = client.post(
        "/api/v1/users",
        headers=manager.headers,
        json={
            "email": f"x-{uuid.uuid4().hex[:6]}@example.com",
            "display_name": "X",
            "temporary_password": DEFAULT_PASSWORD,
            "memberships": [{"location_id": None, "roles": ["admin"]}],
        },
    )
    assert r.status_code == 403


def test_logout_all_revokes(client: TestClient, tenant: TenantFixture) -> None:
    u = tenant.staff("kitchen")
    assert client.post("/api/v1/auth/logout-all", headers=u.headers).status_code == 204
    assert client.get("/api/v1/auth/me", headers=u.headers).status_code == 401


def test_cross_tenant_isolation(
    client: TestClient, tenant: TenantFixture, other_tenant: TenantFixture
) -> None:
    victim = other_tenant.staff("server")
    r = client.patch(
        f"/api/v1/users/{victim.user_id}", headers=tenant.admin.headers, json={"status": "deactivated"}
    )
    assert r.status_code == 404
    locs = client.get("/api/v1/locations", headers=tenant.admin.headers).json()
    assert str(other_tenant.location_id) not in {loc["id"] for loc in locs}
    r = client.get(f"/api/v1/locations/{other_tenant.location_id}/settings", headers=tenant.admin.headers)
    assert r.status_code == 404


def test_location_scoped_staff_cannot_reach_other_location(client: TestClient, tenant: TenantFixture) -> None:
    second = client.post("/api/v1/locations", headers=tenant.admin.headers, json={"name": "Uptown"}).json()
    server = tenant.staff("server")
    assert client.get(tenant.url("/settings"), headers=server.headers).status_code == 200
    r = client.get(f"/api/v1/locations/{second['id']}/settings", headers=server.headers)
    assert r.status_code == 404


def test_onboarding_requires_bootstrap_token(client: TestClient) -> None:
    body = {
        "tenant_name": "T",
        "location_name": "L",
        "admin_email": "a@example.com",
        "admin_password": DEFAULT_PASSWORD,
        "admin_name": "A",
    }
    assert client.post("/api/v1/onboarding", json=body).status_code == 404
    assert (
        client.post("/api/v1/onboarding", json=body, headers={"X-Bootstrap-Token": "wrong"}).status_code
        == 404
    )
    weak = {**body, "admin_password": "short"}
    assert client.post("/api/v1/onboarding", json=weak, headers=BOOTSTRAP).status_code == 422


def test_sensitive_actions_are_audited(client: TestClient, tenant: TenantFixture, db: Session) -> None:
    u = tenant.staff("cashier")
    rows = (
        db.execute(
            select(AuditRecord).where(
                AuditRecord.tenant_id == tenant.tenant_id,
                AuditRecord.action == "user.created",
                AuditRecord.resource_id == str(u.user_id),
            )
        )
        .scalars()
        .all()
    )
    assert len(rows) == 1 and rows[0].actor_id == str(tenant.admin.user_id)


def test_get_staff_member(
    client: TestClient, tenant: TenantFixture, other_tenant: TenantFixture, db: Session
) -> None:
    from modules.identity.public import get_staff_member

    u = tenant.staff("server")
    assert get_staff_member(db, tenant.tenant_id, tenant.location_id, u.user_id) is not None
    assert get_staff_member(db, other_tenant.tenant_id, other_tenant.location_id, u.user_id) is None


def test_editing_only_the_display_name_with_unchanged_memberships(
    client: TestClient, tenant: TenantFixture
) -> None:
    """QA KI-03: the edit form always sends memberships; unchanged ones are not a role change."""
    users = {u["id"]: u for u in client.get("/api/v1/users", headers=tenant.admin.headers).json()}
    mine = users[str(tenant.admin.user_id)]
    same = [{"location_id": m["location_id"], "roles": m["roles"]} for m in mine["memberships"]]
    r = client.patch(
        f"/api/v1/users/{tenant.admin.user_id}",
        headers=tenant.admin.headers,
        json={"display_name": "Renamed Admin", "memberships": same},
    )
    assert r.status_code == 200, r.text
    assert r.json()["display_name"] == "Renamed Admin"
    # not a role change, so the admin's own session stays valid
    assert client.get("/api/v1/auth/me", headers=tenant.admin.headers).status_code == 200

    # a real change to one's own roles is still refused
    r = client.patch(
        f"/api/v1/users/{tenant.admin.user_id}",
        headers=tenant.admin.headers,
        json={"memberships": [{"location_id": None, "roles": ["manager"]}]},
    )
    assert r.status_code == 422 and "own roles" in r.json()["error"]["message"]


def test_unchanged_memberships_do_not_sign_the_user_out(client: TestClient, tenant: TenantFixture) -> None:
    server = tenant.staff("server")
    users = {u["id"]: u for u in client.get("/api/v1/users", headers=tenant.admin.headers).json()}
    same = [
        {"location_id": m["location_id"], "roles": m["roles"]}
        for m in users[str(server.user_id)]["memberships"]
    ]
    r = client.patch(
        f"/api/v1/users/{server.user_id}",
        headers=tenant.admin.headers,
        json={"display_name": "Sam S.", "memberships": same},
    )
    assert r.status_code == 200
    assert client.get("/api/v1/auth/me", headers=server.headers).status_code == 200
