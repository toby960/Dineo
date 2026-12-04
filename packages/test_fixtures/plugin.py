"""Pytest plugin: isolated Postgres DB per test run, app client, tenant/staff factories."""

from __future__ import annotations

import os
import uuid
from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import Any

os.environ.setdefault("SMARTSERVE_ENVIRONMENT", "test")
os.environ["SMARTSERVE_EVENT_DISPATCH"] = "inline"
os.environ["SMARTSERVE_BACKGROUND_DISPATCH"] = "false"
os.environ["SMARTSERVE_BOOTSTRAP_TOKEN"] = "test-bootstrap-token"
os.environ.setdefault("SMARTSERVE_SECRET_KEY", "test-secret-key-" + "x" * 40)
os.environ["SMARTSERVE_ENABLE_FAKE_PAYMENTS"] = "true"

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

ADMIN_URL = os.environ.get(
    "SMARTSERVE_TEST_DATABASE_URL",
    "postgresql+psycopg://smartserve:smartserve@localhost:55432/smartserve",
)
BOOTSTRAP = {"X-Bootstrap-Token": "test-bootstrap-token"}
DEFAULT_PASSWORD = "correct-horse-battery"
TEMPORARY_PASSWORD = "temporary-horse-battery"  # replaced on first login by staff()


def _create_database() -> str:
    name = f"smartserve_test_{uuid.uuid4().hex[:12]}"
    admin = create_engine(ADMIN_URL, isolation_level="AUTOCOMMIT")
    with admin.connect() as c:
        c.execute(text(f'CREATE DATABASE "{name}"'))
    admin.dispose()
    return make_url(ADMIN_URL).set(database=name).render_as_string(hide_password=False)


def _drop_database(url: str) -> None:
    name = make_url(url).database
    admin = create_engine(ADMIN_URL, isolation_level="AUTOCOMMIT")
    with admin.connect() as c:
        c.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
    admin.dispose()


@pytest.fixture(scope="session")
def database_url() -> Iterator[str]:
    url = _create_database()
    os.environ["SMARTSERVE_DATABASE_URL"] = url
    from shared_kernel.config import get_settings

    get_settings.cache_clear()
    from alembic import command

    from smartserve_api.migrate import alembic_config
    from smartserve_api.modules import ENABLED_MODULES

    cfg = alembic_config(url)
    # Only migrate enabled modules so a half-written migration elsewhere can't break this run.
    for branch in ["platform", *ENABLED_MODULES]:
        command.upgrade(cfg, f"{branch}@head")
    from shared_kernel.db import configure_engine

    configure_engine(url)
    try:
        yield url
    finally:
        from shared_kernel.db import get_engine

        get_engine().dispose()
        if not os.environ.get("SMARTSERVE_KEEP_TEST_DB"):
            _drop_database(url)


@pytest.fixture(scope="session")
def app(database_url: str) -> FastAPI:
    from smartserve_api.main import create_app

    return create_app()


@pytest.fixture(autouse=True)
def _reset_process_state() -> Iterator[None]:
    from shared_kernel.clock import reset_clock
    from shared_kernel.ratelimit import reset_all

    reset_all()
    yield
    reset_clock()


@pytest.fixture
def client(app: FastAPI) -> Iterator[TestClient]:
    with TestClient(app) as c:
        yield c


@pytest.fixture
def db(database_url: str) -> Iterator[Session]:
    from shared_kernel.db import session_factory

    s = session_factory()()
    try:
        yield s
    finally:
        s.rollback()
        s.close()


@dataclass
class StaffUser:
    user_id: uuid.UUID
    email: str
    token: str

    @property
    def headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.token}"}


@dataclass
class TenantFixture:
    tenant_id: uuid.UUID
    location_id: uuid.UUID
    admin: StaffUser
    client: TestClient
    _counter: list[int] = field(default_factory=lambda: [0])

    def login(self, email: str, password: str = DEFAULT_PASSWORD) -> StaffUser:
        r = self.client.post("/api/v1/auth/login", json={"email": email, "password": password})
        assert r.status_code == 200, r.text
        body = r.json()
        self.client.cookies.clear()  # tests use bearer tokens explicitly
        return StaffUser(uuid.UUID(body["user"]["user_id"]), email, body["access_token"])

    def staff(self, *roles: str, location_scoped: bool = True) -> StaffUser:
        """Create a staff user with roles at this tenant's location (or tenant-wide)."""
        self._counter[0] += 1
        email = f"staff{self._counter[0]}-{uuid.uuid4().hex[:6]}@example.com"
        r = self.client.post(
            "/api/v1/users",
            headers=self.admin.headers,
            json={
                "email": email,
                "display_name": f"Staff {self._counter[0]}",
                "temporary_password": TEMPORARY_PASSWORD,
                "memberships": [
                    {
                        "location_id": str(self.location_id) if location_scoped else None,
                        "roles": list(roles),
                    }
                ],
            },
        )
        assert r.status_code == 201, r.text
        # first login must replace the temporary password (enforced by the API)
        temp = self.login(email, TEMPORARY_PASSWORD)
        r = self.client.post(
            "/api/v1/auth/password",
            headers=temp.headers,
            json={"current_password": TEMPORARY_PASSWORD, "new_password": DEFAULT_PASSWORD},
        )
        assert r.status_code == 200, r.text
        self.client.cookies.clear()
        return StaffUser(temp.user_id, email, r.json()["access_token"])

    def url(self, path: str) -> str:
        """Location-scoped URL helper: url('/menu/items') -> /api/v1/locations/{id}/menu/items"""
        return f"/api/v1/locations/{self.location_id}{path}"


def onboard_tenant(client: TestClient, *, name: str | None = None, **overrides: Any) -> TenantFixture:
    suffix = uuid.uuid4().hex[:8]
    email = f"admin-{suffix}@example.com"
    body = {
        "tenant_name": name or f"Test Bistro {suffix}",
        "location_name": "Main",
        "admin_email": email,
        "admin_password": DEFAULT_PASSWORD,
        "admin_name": "Admin",
        "currency": "USD",
        "timezone": "America/New_York",
        **overrides,
    }
    r = client.post("/api/v1/onboarding", json=body, headers=BOOTSTRAP)
    assert r.status_code == 201, r.text
    data = r.json()
    lr = client.post("/api/v1/auth/login", json={"email": email, "password": DEFAULT_PASSWORD})
    assert lr.status_code == 200, lr.text
    client.cookies.clear()
    admin = StaffUser(uuid.UUID(data["admin_user_id"]), email, lr.json()["access_token"])
    return TenantFixture(uuid.UUID(data["tenant_id"]), uuid.UUID(data["location_id"]), admin, client)


@pytest.fixture
def tenant(client: TestClient) -> TenantFixture:
    return onboard_tenant(client)


@pytest.fixture
def other_tenant(client: TestClient) -> TenantFixture:
    """A second, unrelated tenant for cross-tenant isolation tests."""
    return onboard_tenant(client, name="Other Diner")


@pytest.fixture
def dispatch(app: FastAPI) -> Any:
    """Call to synchronously drain the outbox (inline mode already does this after writes)."""
    return app.state.dispatcher.dispatch_pending


@pytest.fixture
def run_jobs(app: FastAPI) -> Any:
    """Force-run all periodic jobs once."""
    return lambda: app.state.jobs.run_due(force=True)
