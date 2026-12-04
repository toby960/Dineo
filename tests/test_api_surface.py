"""App-level surface checks: OpenAPI schema renders, realtime streams authenticate."""

from __future__ import annotations

import threading

import pytest
from fastapi.testclient import TestClient
from test_fixtures.plugin import TenantFixture

pytestmark = pytest.mark.integration


def test_openapi_schema_renders(client: TestClient) -> None:
    r = client.get("/api/v1/openapi.json")
    assert r.status_code == 200, r.text
    paths = r.json()["paths"]
    assert "/api/v1/customer/realtime" in paths and "/api/v1/customer/orders" in paths


def _first_line(client: TestClient, url: str, headers: dict[str, str]) -> tuple[int, str]:
    out: dict[str, object] = {}

    def run() -> None:
        with client.stream("GET", url, headers=headers) as r:
            out["status"] = r.status_code
            if r.status_code == 200:
                out["line"] = next(r.iter_lines())

    t = threading.Thread(target=run, daemon=True)
    t.start()
    t.join(timeout=10)
    return int(out.get("status", 0)), str(out.get("line", ""))  # type: ignore[call-overload]


def test_customer_and_staff_realtime_streams(client: TestClient, tenant: TenantFixture) -> None:
    table = client.post(tenant.url("/tables"), headers=tenant.admin.headers, json={"label": "RT1"}).json()
    qr = client.get(tenant.url(f"/tables/{table['id']}/qr"), headers=tenant.admin.headers).json()
    assert 'xmlns="http://www.w3.org/2000/svg"' in qr["svg"]
    sess = client.post(f"/api/v1/tables/qr/{qr['url'].rsplit('/t/', 1)[1]}/sessions").json()
    client.cookies.clear()

    assert client.get("/api/v1/customer/realtime").status_code == 401
    status, line = _first_line(client, "/api/v1/customer/realtime", {"X-Table-Session": sess["token"]})
    assert status == 200 and line == "event: hello"
    status, line = _first_line(client, tenant.url("/realtime"), tenant.admin.headers)
    assert status == 200 and line == "event: hello"


def test_database_errors_reaching_the_boundary_are_not_500(app, client: TestClient) -> None:  # type: ignore[no-untyped-def]
    from sqlalchemy.exc import DataError, IntegrityError

    def boom_integrity() -> None:
        raise IntegrityError("insert", {}, Exception("duplicate key"))

    def boom_data() -> None:
        raise DataError("insert", {}, Exception("invalid byte sequence"))

    app.router.add_api_route("/api/v1/__test/integrity", boom_integrity, methods=["GET"])
    app.router.add_api_route("/api/v1/__test/data", boom_data, methods=["GET"])
    r = client.get("/api/v1/__test/integrity")
    assert r.status_code == 409 and r.json()["error"]["code"] == "CONFLICT"
    assert "duplicate key" not in r.text
    r = client.get("/api/v1/__test/data")
    assert r.status_code == 422 and r.json()["error"]["code"] == "INVALID_DATA"

    from sqlalchemy.exc import OperationalError

    def boom_db_down() -> None:
        raise OperationalError("select 1", {}, Exception("connection refused"))

    app.router.add_api_route("/api/v1/__test/down", boom_db_down, methods=["GET"])
    r = client.get("/api/v1/__test/down")
    assert r.status_code == 503 and r.headers["retry-after"] == "5"
    assert r.json()["error"]["code"] == "SERVICE_UNAVAILABLE" and "refused" not in r.text


def test_postgres_error_details_are_redacted_in_logs() -> None:
    from shared_kernel.logging import redact

    out = redact(
        'duplicate key value violates unique constraint "uq"\nDETAIL:  Key (email)=(jo@x.com) exists.'
    )
    assert "jo@" not in out and "Key (email)=([REDACTED])" in out
    out = redact('invalid input syntax for type uuid: "secret-ish value"')
    assert "secret-ish" not in out
    out = redact("new row violates check constraint\nDETAIL:  Failing row contains (1, Jo Smith, 555).")
    assert "Jo Smith" not in out
