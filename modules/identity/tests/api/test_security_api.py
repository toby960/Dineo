"""Security API tests (QA workstream A): token misuse, revocation, CSRF, login abuse,
privilege escalation, onboarding bootstrap, headers/CORS, error envelopes, body limits,
route auth coverage and identity tenant isolation."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from typing import Any

import jwt
import pytest
from fastapi import FastAPI
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient
from test_fixtures.plugin import BOOTSTRAP, DEFAULT_PASSWORD, TenantFixture

from shared_kernel.config import get_settings
from shared_kernel.tokens import sign_token

pytestmark = pytest.mark.integration

ME = "/api/v1/auth/me"


def _login(client: TestClient, email: str, password: str = DEFAULT_PASSWORD) -> Any:
    return client.post("/api/v1/auth/login", json={"email": email, "password": password})


def _bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


# ============================================================================== tokens
def test_alg_none_and_forged_tokens_rejected_by_api(client: TestClient, tenant: TenantFixture) -> None:
    claims = jwt.decode(tenant.admin.token, options={"verify_signature": False})
    import base64
    import json

    def b64(o: dict[str, Any]) -> str:
        return base64.urlsafe_b64encode(json.dumps(o).encode()).rstrip(b"=").decode()

    none_token = f"{b64({'alg': 'none', 'typ': 'JWT'})}.{b64(claims)}."
    r = client.get(ME, headers=_bearer(none_token))
    assert r.status_code == 401 and r.json()["error"]["code"] == "TOKEN_INVALID"

    forged = jwt.encode(claims, "not-the-server-key-" + "x" * 30, algorithm="HS256")
    assert client.get(ME, headers=_bearer(forged)).status_code == 401

    header, payload, sig = tenant.admin.token.split(".")
    tampered = f"{header}.{payload[:-2]}{'A' if payload[-2] != 'A' else 'B'}{payload[-1]}.{sig}"
    assert client.get(ME, headers=_bearer(tampered)).status_code == 401
    assert client.get(ME, headers=_bearer("garbage")).status_code == 401
    assert client.get(ME, headers={"Authorization": "Bearer "}).status_code == 401


def test_expired_staff_token_rejected(client: TestClient, tenant: TenantFixture) -> None:
    claims = jwt.decode(tenant.admin.token, options={"verify_signature": False})
    expired = sign_token("staff", {"sub": claims["sub"], "tid": claims["tid"], "tv": claims["tv"]}, -60)
    r = client.get(ME, headers=_bearer(expired))
    assert r.status_code == 401 and r.json()["error"]["code"] == "TOKEN_EXPIRED"


def test_table_token_cannot_be_used_as_staff_token_and_vice_versa(
    client: TestClient, tenant: TenantFixture
) -> None:
    # a table-session token carrying staff-looking claims is still rejected by kind
    claims = jwt.decode(tenant.admin.token, options={"verify_signature": False})
    table_kind = sign_token("table", {"sub": claims["sub"], "tv": claims["tv"], "tid": claims["tid"]}, 600)
    r = client.get(ME, headers=_bearer(table_kind))
    assert r.status_code == 401 and r.json()["error"]["code"] == "TOKEN_INVALID"

    r = client.get("/api/v1/customer/session", headers={"X-Table-Session": tenant.admin.token})
    assert r.status_code == 401


def test_role_change_revokes_existing_tokens(client: TestClient, tenant: TenantFixture) -> None:
    server = tenant.staff("server")
    assert client.get(ME, headers=server.headers).status_code == 200
    r = client.patch(
        f"/api/v1/users/{server.user_id}",
        headers=tenant.admin.headers,
        json={"memberships": [{"location_id": str(tenant.location_id), "roles": ["kitchen"]}]},
    )
    assert r.status_code == 200, r.text
    r = client.get(ME, headers=server.headers)
    assert r.status_code == 401 and r.json()["error"]["code"] == "SESSION_REVOKED"
    fresh = tenant.login(server.email)
    perms = client.get(ME, headers=fresh.headers).json()["permissions_by_location"]
    assert "orders.manage" not in perms[str(tenant.location_id)]


def test_admin_password_reset_and_own_password_change_revoke_tokens(
    client: TestClient, tenant: TenantFixture
) -> None:
    user = tenant.staff("cashier")
    r = client.post(
        f"/api/v1/users/{user.user_id}/password-reset",
        headers=tenant.admin.headers,
        json={"new_password": "Reset-Password-2026"},
    )
    assert r.status_code == 204
    assert client.get(ME, headers=user.headers).status_code == 401

    user2 = tenant.login(user.email, "Reset-Password-2026")
    r = client.post(
        "/api/v1/auth/password",
        headers=user2.headers,
        json={"current_password": "Reset-Password-2026", "new_password": "Brand-New-Pass-77"},
    )
    assert r.status_code == 200
    client.cookies.clear()
    assert client.get(ME, headers=user2.headers).status_code == 401
    assert client.get(ME, headers=_bearer(r.json()["access_token"])).status_code == 200


def test_reactivated_user_old_token_stays_revoked(client: TestClient, tenant: TenantFixture) -> None:
    u = tenant.staff("server")
    url = f"/api/v1/users/{u.user_id}"
    client.patch(url, headers=tenant.admin.headers, json={"status": "deactivated"})
    assert _login(client, u.email).status_code == 401  # deactivated cannot log in
    client.patch(url, headers=tenant.admin.headers, json={"status": "active"})
    assert client.get(ME, headers=u.headers).status_code == 401


# ============================================================================== CSRF
@pytest.fixture
def cookie_session(client: TestClient, tenant: TenantFixture) -> Iterator[str]:
    r = _login(client, tenant.admin.email)
    assert r.status_code == 200
    yield r.json()["csrf_token"]
    client.cookies.clear()


def test_cookie_auth_unsafe_methods_require_csrf(
    client: TestClient, tenant: TenantFixture, cookie_session: str
) -> None:
    settings_url = tenant.url("/settings")
    current = client.get(settings_url).json()  # safe method: cookie alone is enough
    for method, url, body in [
        ("POST", "/api/v1/locations", {"name": "X"}),
        ("PUT", settings_url, current["settings"]),
        ("PATCH", f"/api/v1/users/{tenant.admin.user_id}", {"display_name": "Y"}),
        ("POST", "/api/v1/auth/logout-all", None),
    ]:
        r = client.request(method, url, json=body)
        assert r.status_code == 403 and r.json()["error"]["code"] == "CSRF_FAILED", (method, url)
        r = client.request(method, url, json=body, headers={"X-CSRF-Token": "wrong-value"})
        assert r.status_code == 403, (method, url)
    ok = client.post("/api/v1/locations", json={"name": "Z"}, headers={"X-CSRF-Token": cookie_session})
    assert ok.status_code == 201


def test_non_ascii_csrf_header_is_rejected_not_500(
    client: TestClient, tenant: TenantFixture, cookie_session: str
) -> None:
    r = client.post(
        "/api/v1/locations",
        json={"name": "X"},
        headers={"X-CSRF-Token": "été".encode("latin-1")},  # type: ignore[dict-item]
    )
    assert r.status_code == 403 and r.json()["error"]["code"] == "CSRF_FAILED"


def test_bearer_requests_do_not_need_csrf(client: TestClient, tenant: TenantFixture) -> None:
    client.cookies.clear()
    r = client.post("/api/v1/locations", headers=tenant.admin.headers, json={"name": "Bearer Loc"})
    assert r.status_code == 201


def test_login_rejects_form_encoded_cross_site_posts(client: TestClient, tenant: TenantFixture) -> None:
    # A cross-site <form> can only send urlencoded/multipart/text-plain; none are accepted.
    r = client.post(
        "/api/v1/auth/login",
        content=f'{{"email": "{tenant.admin.email}", "password": "{DEFAULT_PASSWORD}"}}',
        headers={"Content-Type": "text/plain"},
    )
    assert r.status_code == 422
    assert "set-cookie" not in r.headers


# ============================================================================== login abuse
def test_login_does_not_enumerate_users(client: TestClient, tenant: TenantFixture) -> None:
    deactivated = tenant.staff("server")
    client.patch(
        f"/api/v1/users/{deactivated.user_id}", headers=tenant.admin.headers, json={"status": "deactivated"}
    )
    bodies = []
    for email, pw in [
        (tenant.admin.email, "wrong-password"),
        ("nobody-" + uuid.uuid4().hex + "@example.com", "wrong-password"),
        (deactivated.email, DEFAULT_PASSWORD),
    ]:
        r = _login(client, email, pw)
        assert r.status_code == 401
        err = r.json()["error"]
        bodies.append((err["code"], err["message"]))
    assert len(set(bodies)) == 1


def test_unknown_email_still_runs_a_password_hash(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    import modules.identity.application.services as svc

    seen: list[str | None] = []
    real = svc.verify_password

    def spy(password_hash: str | None, password: str) -> bool:
        seen.append(password_hash)
        return real(password_hash, password)

    monkeypatch.setattr(svc, "verify_password", spy)
    _login(client, "ghost-" + uuid.uuid4().hex + "@example.com", "whatever-pass")
    assert seen == [None]  # verify_password hashes against the dummy hash (timing-equal path)


def test_login_rate_limited_per_account_across_ips(app: FastAPI, tenant: TenantFixture) -> None:
    codes = []
    for i in range(22):  # each attempt from a different IP: per-IP limiter never trips
        with TestClient(app, client=(f"203.0.113.{i + 1}", 5000)) as c:
            codes.append(_login(c, tenant.admin.email, f"guess-{i}").status_code)
    assert codes[:20] == [401] * 20
    assert codes[20:] == [429, 429]
    # unknown emails are limited the same way (no enumeration through 429 vs 401)
    ghost = "ghost-" + uuid.uuid4().hex + "@example.com"
    ghost_codes = []
    for i in range(21):
        with TestClient(app, client=(f"198.51.100.{i + 1}", 5000)) as c:
            ghost_codes.append(_login(c, ghost, "x").status_code)
    assert ghost_codes[-1] == 429


def test_successful_logins_do_not_consume_failure_budget(client: TestClient, tenant: TenantFixture) -> None:
    for _ in range(9):
        assert _login(client, tenant.admin.email).status_code == 200
    client.cookies.clear()


def test_login_email_case_variants_share_a_limit(client: TestClient, tenant: TenantFixture) -> None:
    variants = [tenant.admin.email.upper(), tenant.admin.email.title(), tenant.admin.email]
    codes = [_login(client, variants[i % 3], "wrong").status_code for i in range(11)]
    assert codes[-1] == 429


def test_change_password_current_password_bruteforce_limited(
    client: TestClient, tenant: TenantFixture
) -> None:
    u = tenant.staff("server")
    codes = [
        client.post(
            "/api/v1/auth/password",
            headers=u.headers,
            json={"current_password": f"guess-{i}", "new_password": "Another-Strong-Pass-1"},
        ).status_code
        for i in range(6)
    ]
    assert codes == [401] * 5 + [429]


def test_password_policy_enforced_on_user_creation(client: TestClient, tenant: TenantFixture) -> None:
    email = f"weak-{uuid.uuid4().hex[:6]}@example.com"
    for pw in ["password123", email, "aaaaaaaaaaaa"]:
        r = client.post(
            "/api/v1/users",
            headers=tenant.admin.headers,
            json={
                "email": email,
                "display_name": "W",
                "temporary_password": pw,
                "memberships": [{"location_id": None, "roles": ["server"]}],
            },
        )
        assert r.status_code == 422 and r.json()["error"]["code"] == "WEAK_PASSWORD", pw


def test_password_and_token_not_echoed_in_validation_errors(client: TestClient) -> None:
    secret = "S3cret-" + "p" * 300  # over max_length -> 422
    r = client.post("/api/v1/auth/login", json={"email": "a@example.com", "password": secret})
    assert r.status_code == 422
    assert secret not in r.text and "S3cret" not in r.text


# ============================================================================== privilege escalation
def test_manager_cannot_take_over_or_demote_admin(client: TestClient, tenant: TenantFixture) -> None:
    manager = tenant.staff("manager", location_scoped=False)
    admin_url = f"/api/v1/users/{tenant.admin.user_id}"
    r = client.post(
        f"{admin_url}/password-reset", headers=manager.headers, json={"new_password": "Attacker-Chosen-1"}
    )
    assert r.status_code == 403
    assert _login(client, tenant.admin.email, "Attacker-Chosen-1").status_code == 401
    assert client.patch(admin_url, headers=manager.headers, json={"status": "deactivated"}).status_code == 403
    r = client.patch(
        admin_url, headers=manager.headers, json={"memberships": [{"location_id": None, "roles": ["server"]}]}
    )
    assert r.status_code == 403
    assert client.get(ME, headers=tenant.admin.headers).status_code == 200  # admin untouched

    # a manager can still manage lower-privileged staff
    server = tenant.staff("server")
    r = client.post(
        f"/api/v1/users/{server.user_id}/password-reset",
        headers=manager.headers,
        json={"new_password": "Manager-Set-Pass-9"},
    )
    assert r.status_code == 204


def test_location_manager_cannot_manage_users(client: TestClient, tenant: TenantFixture) -> None:
    loc_manager = tenant.staff("manager")  # location-scoped
    assert client.get("/api/v1/users", headers=loc_manager.headers).status_code == 403


def test_admin_cannot_reset_own_password_without_current_password(
    client: TestClient, tenant: TenantFixture
) -> None:
    r = client.post(
        f"/api/v1/users/{tenant.admin.user_id}/password-reset",
        headers=tenant.admin.headers,
        json={"new_password": "No-Current-Needed-1"},
    )
    assert r.status_code == 422 and r.json()["error"]["code"] == "SELF_RESET_NOT_ALLOWED"


@pytest.mark.parametrize("role", ["kitchen", "server", "cashier", "auditor", "inventory"])
def test_non_manager_roles_cannot_use_admin_routes(
    client: TestClient, tenant: TenantFixture, role: str
) -> None:
    u = tenant.staff(role, location_scoped=False)
    assert client.get("/api/v1/users", headers=u.headers).status_code == 403
    r = client.post(
        "/api/v1/users",
        headers=u.headers,
        json={
            "email": f"x-{uuid.uuid4().hex[:6]}@example.com",
            "display_name": "X",
            "temporary_password": "Strong-Enough-Pass-1",
            "memberships": [{"location_id": None, "roles": ["admin"]}],
        },
    )
    assert r.status_code == 403
    assert client.post("/api/v1/locations", headers=u.headers, json={"name": "N"}).status_code == 403
    assert client.put(tenant.url("/settings"), headers=u.headers, json={"currency": "USD"}).status_code == 403
    assert (
        client.put("/api/v1/restaurant/profile", headers=u.headers, json={"display_name": "P"}).status_code
        == 403
    )


# ============================================================================== tenant isolation
def test_identity_tenant_isolation(
    client: TestClient, tenant: TenantFixture, other_tenant: TenantFixture
) -> None:
    victim = other_tenant.staff("server")
    a = tenant.admin.headers
    assert (
        client.post(
            f"/api/v1/users/{victim.user_id}/password-reset",
            headers=a,
            json={"new_password": "Cross-Tenant-1x"},
        ).status_code
        == 404
    )
    assert (
        client.patch(f"/api/v1/users/{victim.user_id}", headers=a, json={"display_name": "x"}).status_code
        == 404
    )
    emails = {u["email"] for u in client.get("/api/v1/users", headers=a).json()}
    assert victim.email not in emails and other_tenant.admin.email not in emails
    # cannot grant a membership at another tenant's location
    r = client.post(
        "/api/v1/users",
        headers=a,
        json={
            "email": f"x-{uuid.uuid4().hex[:6]}@example.com",
            "display_name": "X",
            "temporary_password": "Strong-Enough-Pass-1",
            "memberships": [{"location_id": str(other_tenant.location_id), "roles": ["server"]}],
        },
    )
    assert r.status_code == 404
    # victim's token still works: nothing changed
    assert client.get(ME, headers=victim.headers).status_code == 200


# ============================================================================== onboarding
_ONBOARD = {
    "tenant_name": "T",
    "location_name": "L",
    "admin_name": "A",
    "admin_password": DEFAULT_PASSWORD,
}


def _onboard_body(**kw: Any) -> dict[str, Any]:
    return {**_ONBOARD, "admin_email": f"o-{uuid.uuid4().hex[:8]}@example.com", **kw}


def test_onboarding_disabled_when_bootstrap_token_unset(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(get_settings(), "bootstrap_token", None)
    r = client.post("/api/v1/onboarding", json=_onboard_body(), headers=BOOTSTRAP)
    assert r.status_code == 404
    monkeypatch.setattr(get_settings(), "bootstrap_token", "")
    assert (
        client.post("/api/v1/onboarding", json=_onboard_body(), headers={"X-Bootstrap-Token": ""}).status_code
        == 404
    )


def test_onboarding_non_ascii_token_is_404_not_500(client: TestClient) -> None:
    r = client.post(
        "/api/v1/onboarding",
        json=_onboard_body(),
        headers={"X-Bootstrap-Token": "tést".encode("latin-1")},  # type: ignore[dict-item]
    )
    assert r.status_code == 404


def test_onboarding_bad_token_attempts_are_rate_limited(client: TestClient) -> None:
    codes = [
        client.post(
            "/api/v1/onboarding", json=_onboard_body(), headers={"X-Bootstrap-Token": f"g{i}"}
        ).status_code
        for i in range(6)
    ]
    assert codes == [404] * 5 + [429]
    # once locked out, even the right token is refused until the window passes
    assert client.post("/api/v1/onboarding", json=_onboard_body(), headers=BOOTSTRAP).status_code == 429


def test_onboarding_invalid_timezone_is_422_not_500(client: TestClient) -> None:
    for tz in ["Mars/Olympus_Mons", "../../etc/passwd", "x" * 100]:
        r = client.post("/api/v1/onboarding", json=_onboard_body(timezone=tz), headers=BOOTSTRAP)
        assert r.status_code == 422, (tz, r.text)


def test_onboarding_rejects_weak_admin_password(client: TestClient) -> None:
    r = client.post("/api/v1/onboarding", json=_onboard_body(admin_password="password123"), headers=BOOTSTRAP)
    assert r.status_code == 422 and r.json()["error"]["code"] == "WEAK_PASSWORD"


# ============================================================================== headers, CORS, errors, limits
def test_security_headers_on_api_responses(client: TestClient, tenant: TenantFixture) -> None:
    for r in [client.get("/api/health/live"), client.get(ME, headers=tenant.admin.headers), client.get(ME)]:
        h = r.headers
        assert h["X-Content-Type-Options"] == "nosniff"
        assert h["X-Frame-Options"] == "DENY"
        assert h["Referrer-Policy"] == "no-referrer"
        assert h["Cache-Control"] == "no-store"
        assert "frame-ancestors 'none'" in h["Content-Security-Policy"]


def test_hsts_only_when_secure_cookies(client: TestClient) -> None:
    assert "Strict-Transport-Security" not in client.get("/api/health/live").headers


def test_no_cors_grants_for_foreign_origins(client: TestClient, tenant: TenantFixture) -> None:
    evil = {"Origin": "https://evil.example"}
    r = client.get(ME, headers={**evil, **tenant.admin.headers})
    assert "access-control-allow-origin" not in {k.lower() for k in r.headers}
    pre = client.options(
        "/api/v1/locations",
        headers={
            **evil,
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "x-csrf-token",
        },
    )
    assert "access-control-allow-origin" not in {k.lower() for k in pre.headers}
    assert "access-control-allow-credentials" not in {k.lower() for k in pre.headers}


def test_unhandled_errors_do_not_leak_internals(database_url: str) -> None:
    from sqlalchemy import text

    from shared_kernel.db import session_factory
    from smartserve_api.main import create_app

    app = create_app(modules=["identity", "restaurants"])

    @app.get("/api/test/boom-sql")
    def boom_sql() -> None:
        with session_factory()() as s:
            s.execute(text("SELECT password_hash FROM no_such_table WHERE email = 'leak@example.com'"))

    @app.get("/api/test/boom")
    def boom() -> None:
        raise RuntimeError("secret internal detail /srv/app/config.py token=abc")

    with TestClient(app, raise_server_exceptions=False) as c:
        for path in ["/api/test/boom-sql", "/api/test/boom"]:
            r = c.get(path)
            assert r.status_code == 500
            err = r.json()["error"]
            assert err["code"] == "INTERNAL_ERROR" and err["correlation_id"]
            for leak in ("no_such_table", "SELECT", "leak@", "Traceback", "secret internal", "config.py"):
                assert leak not in r.text


def test_request_body_size_limit(client: TestClient, tenant: TenantFixture) -> None:
    limit = get_settings().max_request_body_bytes
    big = {"name": "x" * (limit + 10)}
    r = client.post("/api/v1/locations", headers=tenant.admin.headers, json=big)
    assert r.status_code == 413

    def chunks() -> Iterator[bytes]:  # no Content-Length: streamed / chunked body
        yield b'{"name": "'
        for _ in range(limit // 65536 + 2):
            yield b"x" * 65536
        yield b'"}'

    r = client.post(
        "/api/v1/locations",
        headers={**tenant.admin.headers, "Content-Type": "application/json"},
        content=chunks(),
    )
    assert r.status_code == 413
    # normal-sized requests are unaffected
    assert (
        client.post("/api/v1/locations", headers=tenant.admin.headers, json={"name": "ok"}).status_code == 201
    )


def test_correlation_id_header_cannot_inject(client: TestClient) -> None:
    r = client.get("/api/health/live", headers={"X-Correlation-Id": "abc\nINJECTED log line"})
    assert r.headers["X-Correlation-Id"] != "abc\nINJECTED log line"
    uuid.UUID(r.headers["X-Correlation-Id"])


# ============================================================================== route auth coverage
# Routes that are intentionally reachable without a staff/table-session dependency, and why.
PUBLIC_ROUTES = {
    ("POST", "/api/v1/onboarding"): "bootstrap token (constant-time, disabled when unset)",
    ("POST", "/api/v1/auth/login"): "credential check + rate limits",
    ("POST", "/api/v1/auth/logout"): "only clears cookies",
    ("GET", "/api/v1/auth/me"): "resolves principal in the handler body",
    ("POST", "/api/v1/tables/qr/{qr_token}/sessions"): "QR scan: 256-bit token + rate limits",
    ("POST", "/api/v1/payments/webhooks/{provider}"): "HMAC-signed provider webhook",
    ("GET", "/api/v1/payments/fake-provider/checkouts/{provider_reference}"): "fake provider; off in prod",
    ("POST", "/api/v1/payments/fake-provider/checkouts/{provider_reference}/complete"): "fake; off in prod",
}
_AUTH_MARKERS = (
    "require_staff",
    "require_location_staff",
    "require_table_session",
    "customer_session_dependency",
)


def _dep_names(dep: Any) -> list[str]:
    names = [getattr(dep.call, "__qualname__", "")] if dep.call is not None else []
    for d in dep.dependencies:
        names += _dep_names(d)
    return names


def test_every_route_has_an_auth_dependency(app: FastAPI) -> None:
    from smartserve_api.onboarding import router as onboarding_router
    from smartserve_api.realtime import customer_router
    from smartserve_api.realtime import router as realtime_router

    routers = [onboarding_router, realtime_router, *app.state.registry.routers]
    if "tables" in app.state.registry.modules:
        routers.append(customer_router())
    missing: list[str] = []
    for router in routers:
        for route in router.routes:
            if not isinstance(route, APIRoute):
                continue
            names = _dep_names(route.dependant)
            for method in route.methods:
                if (method, route.path) in PUBLIC_ROUTES:
                    continue
                if not any(marker in n for n in names for marker in _AUTH_MARKERS):
                    missing.append(f"{method} {route.path}")
    assert not missing, f"routes without an auth dependency: {missing}"


def test_public_routes_still_exist(app: FastAPI) -> None:
    """Keeps the allow-list honest: a renamed public route must be re-reviewed."""
    schema = app.openapi()["paths"]
    for method, path in PUBLIC_ROUTES:
        if path.startswith("/api/v1/payments") and "payments" not in app.state.registry.modules:
            continue
        if path.startswith("/api/v1/tables") and "tables" not in app.state.registry.modules:
            continue
        assert method.lower() in schema.get(path, {}), (method, path)


def test_temporary_password_must_be_changed_before_any_other_call(
    client: TestClient, tenant: TenantFixture
) -> None:
    """A user created or reset by an admin holds a temporary password: the API (not just the UI)
    allows only me/password/logout until it is changed."""
    user = tenant.staff("server")
    r = client.post(
        f"/api/v1/users/{user.user_id}/password-reset",
        headers=tenant.admin.headers,
        json={"new_password": "Reset-Password-2026"},
    )
    assert r.status_code == 204
    temp = tenant.login(user.email, "Reset-Password-2026")

    blocked = client.get(tenant.url("/tables"), headers=temp.headers)
    assert blocked.status_code == 403 and blocked.json()["error"]["code"] == "PASSWORD_CHANGE_REQUIRED"
    me = client.get(ME, headers=temp.headers)
    assert me.status_code == 200 and me.json()["must_change_password"] is True

    r = client.post(
        "/api/v1/auth/password",
        headers=temp.headers,
        json={"current_password": "Reset-Password-2026", "new_password": "Brand-New-Pass-77"},
    )
    assert r.status_code == 200
    client.cookies.clear()
    fresh = _bearer(r.json()["access_token"])
    assert client.get(tenant.url("/tables"), headers=fresh).status_code == 200
    assert client.get(ME, headers=fresh).json()["must_change_password"] is False
