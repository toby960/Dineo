from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session
from test_fixtures.plugin import TenantFixture

from modules.tables.public import assert_session_accepts_orders, get_table_session
from modules.tables.tests.support import create_table, get_table, open_session, qr_token, scan
from shared_kernel.config import get_settings
from shared_kernel.errors import Conflict, NotFound
from shared_kernel.events import OutboxRecord

pytestmark = pytest.mark.integration


def _events(db: Session, event_type: str, aggregate_id: str) -> int:
    db.rollback()  # fresh snapshot
    return int(
        db.execute(
            select(func.count())
            .select_from(OutboxRecord)
            .where(
                OutboxRecord.event_type == event_type, OutboxRecord.aggregate_id == uuid.UUID(aggregate_id)
            )
        ).scalar_one()
    )


# ---------------------------------------------------------------- staff: table management
def test_table_crud_validation_and_permissions(
    client: TestClient, tenant: TenantFixture, other_tenant: TenantFixture
) -> None:
    h = tenant.admin.headers
    assert client.post(tenant.url("/tables"), json={"label": "T1"}).status_code == 401
    kitchen = tenant.staff("kitchen")
    r = client.post(tenant.url("/tables"), headers=kitchen.headers, json={"label": "T1"})
    assert r.status_code == 403
    assert client.get(tenant.url("/tables"), headers=kitchen.headers).status_code == 403
    server = tenant.staff("server")
    assert client.post(tenant.url("/tables"), headers=server.headers, json={"label": "T1"}).status_code == 403

    for bad in (
        {},
        {"label": ""},
        {"label": "T1", "capacity": 0},
        {"label": "T1", "extra": 1},
        {"label": "<b>"},
    ):
        assert client.post(tenant.url("/tables"), headers=h, json=bad).status_code == 422, bad

    r = client.post(tenant.url("/tables"), headers=h, json={"label": "T1", "capacity": 2})
    assert r.status_code == 201, r.text
    table = r.json()
    assert table["status"] == "AVAILABLE" and table["current_session"] is None
    assert "qr_token" not in table

    dup = client.post(tenant.url("/tables"), headers=h, json={"label": "T1"})
    assert dup.status_code == 409 and dup.json()["error"]["code"] == "TABLE_LABEL_TAKEN"

    listed = client.get(tenant.url("/tables"), headers=server.headers)
    assert listed.status_code == 200 and [t["label"] for t in listed.json()] == ["T1"]
    assert "qr_token" not in listed.text

    r = client.patch(
        tenant.url(f"/tables/{table['id']}"), headers=h, json={"label": "Patio 1", "capacity": 6}
    )
    assert r.status_code == 200 and r.json()["label"] == "Patio 1" and r.json()["capacity"] == 6
    assert (
        client.patch(tenant.url(f"/tables/{table['id']}"), headers=h, json={"capacity": -1}).status_code
        == 422
    )
    create_table(client, tenant, "T2")
    clash = client.patch(tenant.url(f"/tables/{table['id']}"), headers=h, json={"label": "T2"})
    assert clash.status_code == 409

    missing = uuid.uuid4()
    assert client.get(tenant.url(f"/tables/{missing}"), headers=h).status_code == 404
    assert client.patch(tenant.url(f"/tables/{missing}"), headers=h, json={"capacity": 2}).status_code == 404

    # wrong tenant: both the other tenant's location URL and our location URL => 404
    oh = other_tenant.admin.headers
    assert client.get(tenant.url("/tables"), headers=oh).status_code == 404
    assert client.get(other_tenant.url(f"/tables/{table['id']}"), headers=oh).status_code == 404
    assert client.get(other_tenant.url(f"/tables/{table['id']}/qr"), headers=oh).status_code == 404
    assert client.post(other_tenant.url(f"/tables/{table['id']}/vacate"), headers=oh).status_code == 404
    assert client.get(other_tenant.url("/tables"), headers=oh).json() == []


def test_qr_code_and_rotation(client: TestClient, tenant: TenantFixture) -> None:
    s = open_session(client, tenant, "R1")
    table_id = s["table"]["id"]
    server = tenant.staff("server")
    assert client.get(tenant.url(f"/tables/{table_id}/qr"), headers=server.headers).status_code == 403
    assert client.post(tenant.url(f"/tables/{table_id}/qr/rotate"), headers=server.headers).status_code == 403

    r = client.get(tenant.url(f"/tables/{table_id}/qr"), headers=tenant.admin.headers)
    body = r.json()
    assert body["url"] == f"{get_settings().public_web_url}/t/{s['qr_token']}"
    assert body["svg"].startswith("<svg") and body["table_label"] == "R1"
    assert len(s["qr_token"]) >= 43  # 256-bit url-safe token

    r = client.post(tenant.url(f"/tables/{table_id}/qr/rotate"), headers=tenant.admin.headers)
    assert r.status_code == 200 and r.json()["qr_rotated_at"]
    new_token = r.json()["url"].rsplit("/t/", 1)[1]
    assert new_token != s["qr_token"]

    old = scan(client, s["qr_token"])
    assert old.status_code == 404
    # the open session keeps working, and the new QR joins it
    assert client.get("/api/v1/customer/session", headers=s["headers"]).status_code == 200
    joined = scan(client, new_token)
    assert joined.status_code == 200 and joined.json()["table_session_id"] == s["session_id"]


def test_unknown_or_malformed_qr_token_is_404_without_detail(client: TestClient) -> None:
    for token in ("x" * 43, "short", "a" * 101):
        r = scan(client, token)
        assert r.status_code == 404
        assert r.json()["error"]["details"] == []
        assert r.json()["error"]["message"] == "Not found"


def test_qr_scans_are_rate_limited(client: TestClient) -> None:
    codes = [scan(client, uuid.uuid4().hex * 2).status_code for _ in range(32)]
    assert codes[0] == 404 and codes[-1] == 429


# ---------------------------------------------------------------- customer sessions
def test_open_join_and_occupied(client: TestClient, tenant: TenantFixture) -> None:
    s = open_session(client, tenant, "J1")
    table = get_table(client, tenant, s["table"]["id"])
    assert table["status"] == "SESSION_OPEN"
    assert table["current_session"]["id"] == s["session_id"]
    assert table["current_session"]["device_count"] == 1

    # shared sessions are on by default: a second device joins the same session
    r = scan(client, s["qr_token"])
    assert r.status_code == 200
    joined = r.json()
    assert joined["joined"] is True and joined["table_session_id"] == s["session_id"]
    assert joined["location_name"] == "Main" and joined["table_label"] == "J1"
    assert get_table(client, tenant, s["table"]["id"])["current_session"]["device_count"] == 2

    settings = client.get(tenant.url("/settings"), headers=tenant.admin.headers).json()["settings"]
    r = client.put(
        tenant.url("/settings"),
        headers=tenant.admin.headers,
        json={**settings, "shared_table_sessions": False},
    )
    assert r.status_code == 200
    occupied = scan(client, s["qr_token"])
    assert occupied.status_code == 409 and occupied.json()["error"]["code"] == "TABLE_OCCUPIED"
    # the device already seated at the table can always re-scan
    again = scan(client, s["qr_token"], headers=s["headers"])
    assert again.status_code == 200 and again.json()["table_session_id"] == s["session_id"]


def test_customer_session_scoping_and_token_checks(
    client: TestClient, tenant: TenantFixture, other_tenant: TenantFixture
) -> None:
    a = open_session(client, tenant, "A")
    b = open_session(client, tenant, "B")
    c = open_session(client, other_tenant, "C")
    assert client.get("/api/v1/customer/session").status_code == 401
    ra = client.get("/api/v1/customer/session", headers=a["headers"]).json()
    assert ra["table_session_id"] == a["session_id"] and ra["table_label"] == "A"
    assert ra["table_status"] == "SESSION_OPEN" and ra["status"] == "OPEN"
    rb = client.get("/api/v1/customer/session", headers=b["headers"]).json()
    assert rb["table_session_id"] == b["session_id"] != a["session_id"]
    rc = client.get("/api/v1/customer/session", headers=c["headers"]).json()
    assert rc["location_id"] == str(other_tenant.location_id)

    tampered = a["token"][:-3] + ("aaa" if not a["token"].endswith("aaa") else "bbb")
    r = client.get("/api/v1/customer/session", headers={"X-Table-Session": tampered})
    assert r.status_code == 401
    # a staff token is not a table token
    r = client.get("/api/v1/customer/session", headers={"X-Table-Session": tenant.admin.token})
    assert r.status_code == 401
    # customer tokens do not grant staff access
    assert (
        client.get(tenant.url("/tables"), headers={"Authorization": f"Bearer {a['token']}"}).status_code
        == 401
    )


def test_cookie_auth_requires_csrf_for_writes(client: TestClient, tenant: TenantFixture) -> None:
    table = create_table(client, tenant, "CK")
    token = qr_token(client, tenant, table["id"])
    r = client.post(f"/api/v1/tables/qr/{token}/sessions")
    assert r.status_code == 201
    assert client.cookies.get("ss_table") and client.cookies.get("ss_table_csrf")
    csrf = r.json()["csrf_token"]
    assert client.cookies.get("ss_table_csrf") == csrf
    try:
        assert client.get("/api/v1/customer/session").status_code == 200  # cookie works for reads
        no_csrf = client.post("/api/v1/customer/assistance", json={"reason": "help"})
        assert no_csrf.status_code == 403 and no_csrf.json()["error"]["code"] == "CSRF_FAILED"
        bad = client.post(
            "/api/v1/customer/assistance", json={"reason": "help"}, headers={"X-CSRF-Token": "x"}
        )
        assert bad.status_code == 403
        ok = client.post(
            "/api/v1/customer/assistance", json={"reason": "help"}, headers={"X-CSRF-Token": csrf}
        )
        assert ok.status_code == 200
    finally:
        client.cookies.clear()


def test_closed_session_token_is_rejected(client: TestClient, tenant: TenantFixture) -> None:
    s = open_session(client, tenant)
    r = client.post(tenant.url(f"/tables/{s['table']['id']}/vacate"), headers=tenant.admin.headers)
    assert r.status_code == 200 and r.json()["status"] == "VACATED"
    r = client.get("/api/v1/customer/session", headers=s["headers"])
    assert r.status_code == 401 and r.json()["error"]["code"] == "TABLE_SESSION_CLOSED"
    blocked = scan(client, s["qr_token"])
    assert blocked.status_code == 409 and blocked.json()["error"]["code"] == "TABLE_NOT_AVAILABLE"


def test_assistance_flag_emits_once_and_staff_clears(
    client: TestClient, tenant: TenantFixture, db: Session
) -> None:
    s = open_session(client, tenant)
    table_id = s["table"]["id"]
    assert (
        client.post("/api/v1/customer/assistance", json={"reason": "nope"}, headers=s["headers"]).status_code
        == 422
    )
    assert client.post("/api/v1/customer/assistance", json={"reason": "help"}).status_code == 401
    r = client.post("/api/v1/customer/assistance", json={"reason": "allergy_question"}, headers=s["headers"])
    assert r.status_code == 200 and r.json()["already_pending"] is False
    r = client.post("/api/v1/customer/assistance", json={}, headers=s["headers"])
    assert r.json()["already_pending"] is True
    assert _events(db, "table.assistance_requested.v1", table_id) == 1

    floor = get_table(client, tenant, table_id)
    assert floor["assistance_requested"] is True and floor["assistance_reason"] == "allergy_question"
    server = tenant.staff("server")
    kitchen = tenant.staff("kitchen")
    url = tenant.url(f"/tables/{table_id}/assistance/clear")
    assert client.post(url, headers=kitchen.headers).status_code == 403
    r = client.post(url, headers=server.headers)
    assert r.status_code == 200 and r.json()["assistance_requested"] is False
    assert _events(db, "table.assistance_cleared.v1", table_id) == 1
    client.post(url, headers=server.headers)  # nothing pending: no second event
    assert _events(db, "table.assistance_cleared.v1", table_id) == 1


# ---------------------------------------------------------------- staff lifecycle operations
def test_vacate_clean_and_history(client: TestClient, tenant: TenantFixture, db: Session) -> None:
    server = tenant.staff("server")
    s = open_session(client, tenant)
    tid = s["table"]["id"]
    url = lambda p: tenant.url(f"/tables/{tid}{p}")  # noqa: E731

    assert client.post(url("/cleaning/start"), headers=server.headers).status_code == 409
    assert client.post(url("/vacate"), headers=server.headers, json={"reason": "x" * 201}).status_code == 422
    r = client.post(url("/vacate"), headers=server.headers, json={"reason": "walked out"})
    assert r.status_code == 200 and r.json()["status"] == "VACATED"
    assert r.json()["current_session"]["status"] == "CLOSED"
    assert r.json()["current_session"]["close_reason"] == "walked out"
    again = client.post(url("/vacate"), headers=server.headers)
    assert again.status_code == 409 and again.json()["error"]["code"] == "TABLE_NOT_OCCUPIED"

    assert client.post(url("/cleaning/start"), headers=server.headers).json()["status"] == "CLEANING"
    r = client.post(url("/cleaning/complete"), headers=server.headers)
    assert r.status_code == 200 and r.json()["status"] == "AVAILABLE" and r.json()["current_session"] is None
    assert client.post(url("/cleaning/complete"), headers=server.headers).status_code == 409

    history = client.get(url("/history"), headers=server.headers).json()
    assert [h["to_status"] for h in reversed(history)] == ["SESSION_OPEN", "VACATED", "CLEANING", "AVAILABLE"]
    for event_type in (
        "table.session_opened.v1",
        "table.session_closed.v1",
        "table.vacated.v1",
        "table.available.v1",
    ):
        assert _events(db, event_type, tid) == 1, event_type
    assert _events(db, "table.status_changed.v1", tid) == 4

    # a fresh session can be opened afterwards
    assert scan(client, s["qr_token"]).status_code == 201


def test_close_session_and_out_of_service(client: TestClient, tenant: TenantFixture) -> None:
    server = tenant.staff("server")
    s = open_session(client, tenant)
    tid = s["table"]["id"]
    url = lambda p: tenant.url(f"/tables/{tid}{p}")  # noqa: E731

    oos = client.post(url("/out-of-service"), headers=tenant.admin.headers, json={"reason": "broken leg"})
    assert oos.status_code == 409 and oos.json()["error"]["code"] == "TABLE_HAS_OPEN_SESSION"
    assert client.post(url("/session/close"), headers=server.headers, json={}).status_code == 422
    r = client.post(url("/session/close"), headers=server.headers, json={"reason": "abandoned"})
    assert r.status_code == 200 and r.json()["status"] == "VACATED"
    assert client.get("/api/v1/customer/session", headers=s["headers"]).status_code == 401
    nothing = client.post(url("/session/close"), headers=server.headers, json={"reason": "again"})
    assert nothing.status_code == 409 and nothing.json()["error"]["code"] == "NO_OPEN_SESSION"

    assert client.post(url("/out-of-service"), headers=server.headers).status_code == 403
    r = client.post(url("/out-of-service"), headers=tenant.admin.headers, json={"reason": "broken leg"})
    assert r.status_code == 200 and r.json()["status"] == "OUT_OF_SERVICE"
    assert r.json()["out_of_service_reason"] == "broken leg"
    blocked = scan(client, s["qr_token"])
    assert blocked.status_code == 409 and blocked.json()["error"]["code"] == "TABLE_NOT_AVAILABLE"
    r = client.post(url("/return-to-service"), headers=tenant.admin.headers)
    assert r.status_code == 200 and r.json()["status"] == "AVAILABLE"
    assert client.post(url("/return-to-service"), headers=tenant.admin.headers).status_code == 409
    # out of service without a body is fine too
    assert client.post(url("/out-of-service"), headers=tenant.admin.headers).status_code == 200


# ---------------------------------------------------------------- public interface
def test_public_queries(
    client: TestClient, tenant: TenantFixture, other_tenant: TenantFixture, db: Session
) -> None:
    s = open_session(client, tenant, "P1")
    sid = uuid.UUID(s["session_id"])
    info = get_table_session(db, tenant.tenant_id, sid)
    assert info.status == "OPEN" and info.table_status == "SESSION_OPEN" and info.table_label == "P1"
    assert assert_session_accepts_orders(db, tenant.tenant_id, sid).table_session_id == sid
    db.rollback()
    with pytest.raises(NotFound):
        get_table_session(db, other_tenant.tenant_id, sid)
    with pytest.raises(NotFound):
        get_table_session(db, tenant.tenant_id, uuid.uuid4())

    client.post(tenant.url(f"/tables/{s['table']['id']}/vacate"), headers=tenant.admin.headers)
    db.rollback()
    assert get_table_session(db, tenant.tenant_id, sid).status == "CLOSED"
    with pytest.raises(Conflict) as exc:
        assert_session_accepts_orders(db, tenant.tenant_id, sid)
    assert exc.value.code == "TABLE_SESSION_NOT_ORDERABLE"
