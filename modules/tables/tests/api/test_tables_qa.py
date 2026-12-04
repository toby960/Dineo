"""QA regressions (workstream C): QR token hygiene, session reuse, lifecycle edges via the API,
malformed input."""

from __future__ import annotations

import re
import uuid
from datetime import UTC, datetime
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from test_fixtures.plugin import TenantFixture

from modules.tables.tests.support import create_table, get_table, open_session, qr_token, scan
from shared_kernel.clock import FixedClock, reset_clock, set_clock

pytestmark = pytest.mark.integration


@pytest.fixture
def lenient_client(app: FastAPI) -> TestClient:
    """Returns 500 responses instead of raising, so a 5xx is asserted, not crashed on."""
    return TestClient(app, raise_server_exceptions=False)


@pytest.mark.parametrize(
    "token",
    [
        "a" * 30 + "%00",  # NUL reached PostgreSQL -> 500 before the fix
        "a" * 30 + "%00" + "b" * 10,
        "a" * 30 + "'--",
        "a" * 30 + "%C0%80",
        "a" * 30 + "%E2%80%AE",  # bidi override
        "a" * 30 + "%20",
        "a" * 30 + "*",
    ],
)
def test_qr_token_outside_alphabet_is_plain_404(lenient_client: TestClient, token: str) -> None:
    r = lenient_client.post(f"/api/v1/tables/qr/{token}/sessions")
    assert r.status_code == 404, r.text
    assert r.json()["error"] == {
        "code": "NOT_FOUND",
        "message": "Not found",
        "details": [],
        "correlation_id": r.json()["error"]["correlation_id"],
    }


def test_qr_tokens_are_high_entropy_opaque_and_unique(client: TestClient, tenant: TenantFixture) -> None:
    tokens = set()
    for _ in range(8):
        t = create_table(client, tenant)
        assert "qr_token" not in t  # never in the floor view
        tok = qr_token(client, tenant, t["id"])
        assert re.fullmatch(r"[A-Za-z0-9_-]{43,}", tok)  # >= 256 bits, URL-safe
        assert t["id"] not in tok and t["label"] not in tok  # not derived from table identity
        tokens.add(tok)
    assert len(tokens) == 8
    listing = client.get(tenant.url("/tables"), headers=tenant.admin.headers).text
    assert not any(tok in listing for tok in tokens)


def test_rotation_invalidates_every_previous_qr(client: TestClient, tenant: TenantFixture) -> None:
    t = create_table(client, tenant)
    seen = [qr_token(client, tenant, t["id"])]
    for _ in range(2):
        r = client.post(tenant.url(f"/tables/{t['id']}/qr/rotate"), headers=tenant.admin.headers)
        seen.append(r.json()["url"].rsplit("/t/", 1)[1])
    for old in seen[:-1]:
        assert scan(client, old).status_code == 404
    assert scan(client, seen[-1]).status_code == 201


def test_expired_customer_token_is_rejected_and_rescan_recovers(
    client: TestClient, tenant: TenantFixture
) -> None:
    s = open_session(client, tenant)
    clock = FixedClock(datetime.now(UTC))
    set_clock(clock)
    try:
        clock.advance(hours=7)  # table_token_ttl_seconds = 6h
        r = client.get("/api/v1/customer/session", headers=s["headers"])
        assert r.status_code == 401 and r.json()["error"]["code"] == "TOKEN_EXPIRED"
        again = scan(client, s["qr_token"])  # the session itself is still open: join it
        assert again.status_code == 200 and again.json()["table_session_id"] == s["session_id"]
    finally:
        reset_clock()


def test_closed_session_token_cannot_be_reused_on_the_next_session(
    client: TestClient, tenant: TenantFixture
) -> None:
    s = open_session(client, tenant)
    tid = s["table"]["id"]
    h = tenant.admin.headers
    assert client.post(tenant.url(f"/tables/{tid}/vacate"), headers=h).status_code == 200
    assert client.post(tenant.url(f"/tables/{tid}/cleaning/complete"), headers=h).status_code == 200
    settings = client.get(tenant.url("/settings"), headers=h).json()["settings"]
    assert client.put(tenant.url("/settings"), headers=h, json={**settings, "shared_table_sessions": False})

    nxt = scan(client, s["qr_token"])  # next party
    assert nxt.status_code == 201 and nxt.json()["table_session_id"] != s["session_id"]
    # the previous party's token: not valid for anything, and not "the same device" on re-scan
    for method, path in (("GET", "/api/v1/customer/session"), ("GET", "/api/v1/customer/menu")):
        r = client.request(method, path, headers=s["headers"])
        assert r.status_code == 401 and r.json()["error"]["code"] == "TABLE_SESSION_CLOSED"
    r = client.post("/api/v1/customer/assistance", headers=s["headers"], json={"reason": "help"})
    assert r.status_code == 401
    r = scan(client, s["qr_token"], headers=s["headers"])
    assert r.status_code == 409 and r.json()["error"]["code"] == "TABLE_OCCUPIED"


def test_two_devices_share_session_state(client: TestClient, tenant: TenantFixture) -> None:
    a = open_session(client, tenant)
    b = scan(client, a["qr_token"]).json()
    hb = {"X-Table-Session": b["token"]}
    assert b["table_session_id"] == a["session_id"] and b["token"] != a["token"]
    r = client.post("/api/v1/customer/assistance", headers=hb, json={"reason": "payment"})
    assert r.json()["already_pending"] is False
    r = client.post("/api/v1/customer/assistance", headers=a["headers"], json={"reason": "help"})
    assert r.json()["already_pending"] is True  # one pending request per table, any device
    assert client.get("/api/v1/customer/session", headers=a["headers"]).json()["assistance_requested"]
    # force-closing the session revokes every device
    tid = a["table"]["id"]
    client.post(
        tenant.url(f"/tables/{tid}/session/close"), headers=tenant.admin.headers, json={"reason": "x"}
    )
    for hh in (a["headers"], hb):
        assert client.get("/api/v1/customer/session", headers=hh).status_code == 401


def _post(client: TestClient, tenant: TenantFixture, tid: str, action: str, body: Any = None) -> Any:
    return client.post(tenant.url(f"/tables/{tid}/{action}"), headers=tenant.admin.headers, json=body)


def test_invalid_staff_transitions_are_409_and_leave_state_unchanged(
    client: TestClient, tenant: TenantFixture
) -> None:
    t = create_table(client, tenant)
    tid = t["id"]
    # AVAILABLE
    for action, code in (
        ("cleaning/start", "INVALID_STATE_TRANSITION"),
        ("cleaning/complete", "INVALID_STATE_TRANSITION"),
        ("vacate", "TABLE_NOT_OCCUPIED"),
        ("return-to-service", "INVALID_STATE_TRANSITION"),
        ("session/close", "NO_OPEN_SESSION"),
    ):
        body = {"reason": "x"} if action == "session/close" else None
        r = _post(client, tenant, tid, action, body)
        assert r.status_code == 409 and r.json()["error"]["code"] == code, (action, r.text)
    assert get_table(client, tenant, tid)["status"] == "AVAILABLE"
    # OUT_OF_SERVICE: nothing but return-to-service; QR blocked
    assert _post(client, tenant, tid, "out-of-service", {"reason": "wobbly"}).status_code == 200
    for action in ("cleaning/start", "cleaning/complete", "vacate", "out-of-service"):
        assert _post(client, tenant, tid, action).status_code == 409, action
    assert scan(client, qr_token(client, tenant, tid)).status_code == 409
    assert get_table(client, tenant, tid)["status"] == "OUT_OF_SERVICE"
    assert _post(client, tenant, tid, "return-to-service").json()["out_of_service_reason"] is None


def test_vacated_and_cleaning_states(client: TestClient, tenant: TenantFixture) -> None:
    s = open_session(client, tenant)
    tid = s["table"]["id"]
    client.post("/api/v1/customer/assistance", headers=s["headers"], json={"reason": "help"})
    v = _post(client, tenant, tid, "vacate")
    assert v.json()["status"] == "VACATED" and v.json()["assistance_requested"] is False
    assert scan(client, s["qr_token"]).status_code == 409  # not seatable before cleaning
    assert _post(client, tenant, tid, "vacate").status_code == 409
    assert _post(client, tenant, tid, "cleaning/start").json()["status"] == "CLEANING"
    assert _post(client, tenant, tid, "cleaning/start").status_code == 409
    assert scan(client, s["qr_token"]).status_code == 409
    # a table being cleaned may be taken out of service (no session is open)
    assert _post(client, tenant, tid, "out-of-service").json()["status"] == "OUT_OF_SERVICE"
    assert _post(client, tenant, tid, "return-to-service").json()["status"] == "AVAILABLE"
    assert scan(client, s["qr_token"]).status_code == 201


@pytest.mark.parametrize(
    "body",
    [
        {"label": "T\x00"},
        {"label": "x" * 41},
        {"label": "<b>"},
        {"label": "T1", "capacity": 0},
        {"label": "T1", "capacity": "four"},
        {"label": "T1", "extra": True},
        [],
    ],
)
def test_create_table_malformed_is_422(client: TestClient, tenant: TenantFixture, body: Any) -> None:
    r = client.post(tenant.url("/tables"), headers=tenant.admin.headers, json=body)
    assert r.status_code == 422 and r.json()["error"]["code"] == "VALIDATION_FAILED", r.text


def test_reason_fields_reject_nul_and_oversize(client: TestClient, tenant: TenantFixture) -> None:
    s = open_session(client, tenant)
    tid = s["table"]["id"]
    for action in ("vacate", "session/close", "out-of-service"):
        for reason in ("bad\x00reason", "r" * 201):
            r = _post(client, tenant, tid, action, {"reason": reason})
            assert r.status_code == 422, (action, r.text)
    assert get_table(client, tenant, tid)["status"] == "SESSION_OPEN"
    r = client.post("/api/v1/customer/assistance", headers=s["headers"], json={"reason": "fire"})
    assert r.status_code == 422


def test_wrong_tenant_on_every_staff_table_route(
    client: TestClient, tenant: TenantFixture, other_tenant: TenantFixture
) -> None:
    tid = create_table(client, tenant)["id"]
    oh = other_tenant.admin.headers
    # other tenant's admin, this tenant's location: location not found
    assert client.get(tenant.url("/tables"), headers=oh).status_code == 404
    # other tenant's admin, own location, this tenant's table: table not found
    for method, path in (
        ("GET", f"/tables/{tid}"),
        ("PATCH", f"/tables/{tid}"),
        ("GET", f"/tables/{tid}/history"),
        ("GET", f"/tables/{tid}/qr"),
        ("POST", f"/tables/{tid}/qr/rotate"),
        ("POST", f"/tables/{tid}/vacate"),
        ("POST", f"/tables/{tid}/out-of-service"),
        ("POST", f"/tables/{tid}/return-to-service"),
        ("POST", f"/tables/{tid}/cleaning/start"),
        ("POST", f"/tables/{tid}/cleaning/complete"),
        ("POST", f"/tables/{tid}/assistance/clear"),
        ("POST", f"/tables/{tid}/session/close"),
    ):
        body = (
            {"reason": "x"}
            if path.endswith("session/close")
            else ({"capacity": 2} if method == "PATCH" else None)
        )
        r = client.request(method, other_tenant.url(path), headers=oh, json=body)
        assert r.status_code == 404, (method, path, r.text)
    assert get_table(client, tenant, tid)["status"] == "AVAILABLE"
    assert str(uuid.UUID(tid)) == tid


@pytest.mark.parametrize("sent", ["é".encode() * 8, b"\xff\xfe" * 8, "token-‮".encode()])
def test_cookie_write_with_non_ascii_csrf_header_is_403_not_500(
    client: TestClient, lenient_client: TestClient, tenant: TenantFixture, sent: bytes
) -> None:
    """hmac.compare_digest on non-ASCII str raises TypeError -> 500 before the fix."""
    table = create_table(client, tenant)
    token = qr_token(client, tenant, table["id"])
    r = lenient_client.post(f"/api/v1/tables/qr/{token}/sessions")
    assert r.status_code in (200, 201), r.text
    assert lenient_client.cookies.get("ss_table") and lenient_client.cookies.get("ss_table_csrf")
    r = lenient_client.post(
        "/api/v1/customer/assistance", headers={"X-CSRF-Token": sent}, json={"reason": "help"}
    )
    assert r.status_code == 403, r.text
    assert r.json()["error"]["code"] == "CSRF_FAILED"
    ok = lenient_client.post(
        "/api/v1/customer/assistance",
        headers={"X-CSRF-Token": lenient_client.cookies["ss_table_csrf"]},
        json={"reason": "help"},
    )
    assert ok.status_code < 400, ok.text
