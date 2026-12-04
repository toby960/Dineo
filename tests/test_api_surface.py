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


def test_admission_control_queues_then_sheds_with_503(
    database_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """LT-1: requests beyond the in-flight limit wait for a slot, then get 503 instead of
    starving the DB pool; SSE streams and liveness bypass the limit."""
    import asyncio

    import httpx

    from shared_kernel.config import get_settings
    from smartserve_api.main import create_app

    monkeypatch.setenv("SMARTSERVE_MAX_INFLIGHT_REQUESTS", "1")
    monkeypatch.setenv("SMARTSERVE_ADMISSION_TIMEOUT_S", "0.2")
    get_settings.cache_clear()
    try:
        app = create_app()
        assert app.state.admission_limit == 1

        async def slow() -> dict[str, str]:
            await asyncio.sleep(0.6)
            return {"ok": "yes"}

        app.router.add_api_route("/api/v1/__test/slow", slow, methods=["GET"])

        async def run() -> list[httpx.Response]:
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://t") as c:
                first = asyncio.create_task(c.get("/api/v1/__test/slow"))
                await asyncio.sleep(0.05)
                shed, live = await asyncio.gather(c.get("/api/v1/__test/slow"), c.get("/api/health/live"))
                return [await first, shed, live]

        first, shed, live = asyncio.run(run())
        assert first.status_code == 200
        assert shed.status_code == 503 and shed.json()["error"]["code"] == "SERVER_BUSY"
        assert shed.headers["retry-after"] == "2" and "x-correlation-id" in shed.headers
        assert live.status_code == 200
    finally:
        get_settings.cache_clear()


def test_default_admission_limit_leaves_pool_headroom() -> None:
    from shared_kernel.db import default_max_inflight, pool_capacity

    assert 4 <= default_max_inflight() < pool_capacity()


def test_realtime_hints_cross_processes_via_postgres_notify(database_url: str) -> None:
    """LT-3: a hint published by one process (here: the sink) reaches SSE subscribers held by
    another process's broker through LISTEN/NOTIFY, filtered by tenant/location/session."""
    import asyncio
    import uuid

    from shared_kernel.clock import utcnow
    from shared_kernel.events import Actor, EventEnvelope
    from shared_kernel.realtime import (
        PostgresFanout,
        RealtimeBroker,
        Subscriber,
        _pg_notify,
        listener_conninfo,
    )

    tenant, location, other = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    receiving = RealtimeBroker()  # stands in for another API process's broker
    publisher = PostgresFanout(_pg_notify, RealtimeBroker())
    listener = PostgresFanout(_pg_notify, receiving)

    def envelope(loc: uuid.UUID) -> EventEnvelope:
        return EventEnvelope(
            event_id=uuid.uuid4(),
            event_type="order.status_changed.v1",
            occurred_at=utcnow(),
            tenant_id=tenant,
            location_id=loc,
            aggregate_id=uuid.uuid4(),
            aggregate_version=1,
            correlation_id=uuid.uuid4(),
            actor=Actor.system("test"),
            payload={"order_id": "o1", "status": "READY", "customer_name": "never forwarded"},
        )

    async def run() -> dict[str, object]:
        sub = Subscriber(tenant, location, None, asyncio.get_running_loop())
        receiving.subscribe(sub)
        stop = threading.Event()
        t = threading.Thread(
            target=listener.listen_forever, args=(listener_conninfo(database_url), stop), daemon=True
        )
        t.start()
        try:
            await asyncio.sleep(0.5)  # LISTEN established
            await asyncio.to_thread(publisher, envelope(other))  # other location: filtered out
            await asyncio.to_thread(publisher, envelope(location))
            return await asyncio.wait_for(sub.queue.get(), timeout=5)
        finally:
            stop.set()
            t.join(timeout=5)

    hint = asyncio.run(run())
    assert hint["status"] == "READY" and hint["order_id"] == "o1"
    assert "customer_name" not in hint


def test_worker_dispatch_defaults_to_cross_process_fanout(monkeypatch: pytest.MonkeyPatch) -> None:
    from shared_kernel.config import Settings

    monkeypatch.setenv("SMARTSERVE_EVENT_DISPATCH", "worker")
    assert Settings().effective_realtime_fanout == "postgres"
    monkeypatch.setenv("SMARTSERVE_EVENT_DISPATCH", "inline")
    assert Settings().effective_realtime_fanout == "local"
    monkeypatch.setenv("SMARTSERVE_REALTIME_FANOUT", "postgres")
    assert Settings().effective_realtime_fanout == "postgres"
