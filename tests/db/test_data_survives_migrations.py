"""Seeded data survives migrations of other modules and of non-destructive revisions.

A database populated through the real API is downgraded/upgraded:
- leaf read-model modules (analytics, notifications): their own rows are dropped by design
  (documented in the runbook) but every other module's data is untouched and the app keeps
  working afterwards;
- non-root revisions (index/column additions such as platform_0002) round-trip with data.
"""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from alembic import command
from alembic.script import ScriptDirectory
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from test_fixtures.plugin import TenantFixture, onboard_tenant

from smartserve_api.migrate import alembic_config
from smartserve_api.modules import ENABLED_MODULES

from .catalog import row_counts
from .conftest import scratch_db, use_database
from .test_migration_roundtrip import _branch_of

pytestmark = pytest.mark.integration

LEAF_READ_MODELS = [m for m in ("analytics", "notifications") if m in ENABLED_MODULES]


def ok(r: Any, *codes: int) -> Any:
    assert r.status_code in (codes or (200, 201)), f"{r.request.method} {r.request.url}: {r.text}"
    return r.json() if r.content else None


def _serve_one_order(c: TestClient, t: TenantFixture, item_id: str) -> None:
    table = ok(c.post(t.url("/tables"), headers=t.admin.headers, json={"label": uuid.uuid4().hex[:6]}))
    qr = ok(c.get(t.url(f"/tables/{table['id']}/qr"), headers=t.admin.headers))["url"]
    sess = ok(c.post(f"/api/v1/tables/qr/{qr.rsplit('/t/', 1)[1]}/sessions"), 201)
    c.cookies.clear()
    h = {"X-Table-Session": sess["token"]}
    order = ok(
        c.post(
            "/api/v1/customer/orders",
            headers={**h, "Idempotency-Key": f"k-{uuid.uuid4().hex}"},
            json={"items": [{"menu_item_id": item_id, "quantity": 2}]},
        ),
        201,
    )
    ok(c.post(t.url(f"/orders/{order['id']}/serve"), headers=t.admin.headers))
    ok(c.post("/api/v1/customer/bill", headers=h), 201)


@pytest.mark.skipif(not LEAF_READ_MODELS, reason="no leaf read-model module enabled")
def test_leaf_module_downgrade_keeps_other_modules_data(client: TestClient) -> None:
    with scratch_db("smartserve_qa_data") as url, use_database(url):
        cfg = alembic_config(url)
        for branch in ["platform", *ENABLED_MODULES]:
            command.upgrade(cfg, f"{branch}@head")
        t = onboard_tenant(client)
        cat = ok(client.post(t.url("/menu/categories"), headers=t.admin.headers, json={"name": "Food"}))
        item = ok(
            client.post(
                t.url("/menu/items"),
                headers=t.admin.headers,
                json={"category_id": cat["id"], "name": "Soup", "price_minor": 700},
            )
        )
        ok(client.post(t.url("/menu/publish"), headers=t.admin.headers))
        for _ in range(3):
            _serve_one_order(client, t, item["id"])

        engine = create_engine(url)
        with engine.connect() as c:
            before = row_counts(c)
        assert before.get("ordering_orders") == 3 and before.get("billing_bills") == 3

        for m in LEAF_READ_MODELS:
            command.downgrade(cfg, f"{m}@base")  # never "<m>@-1": that resolves to global base
        with engine.connect() as c:
            mid = row_counts(c)
        for m in LEAF_READ_MODELS:
            assert not [tb for tb in mid if tb.startswith(f"{m}_")], f"{m} tables still present"
        kept = {
            tb: n
            for tb, n in before.items()
            if tb.split("_", 1)[0] not in LEAF_READ_MODELS and tb != "alembic_version"
        }
        assert {tb: mid[tb] for tb in kept} == kept, "other modules' data changed"

        for m in LEAF_READ_MODELS:
            command.upgrade(cfg, f"{m}@head")
        with engine.connect() as c:
            after = row_counts(c)
        assert {tb: after[tb] for tb in kept} == kept
        # the app keeps working; read models resume from new events (no historical rebuild)
        _serve_one_order(client, t, item["id"])
        with engine.connect() as c:
            final = row_counts(c)
        engine.dispose()
        assert final["ordering_orders"] == 4
        if "analytics" in LEAF_READ_MODELS:
            assert final["analytics_order_facts"] == 1


def test_non_root_revisions_round_trip_with_data(client: TestClient) -> None:
    """Every revision that is not a branch root must downgrade/upgrade without losing rows."""
    script = ScriptDirectory.from_config(alembic_config())
    revs = [r for r in script.walk_revisions() if r.down_revision]
    if not revs:
        pytest.skip("no non-root revisions")
    with scratch_db("smartserve_qa_data") as url, use_database(url):
        cfg = alembic_config(url)
        command.upgrade(cfg, "heads")
        t = onboard_tenant(client)
        ok(client.post(t.url("/menu/categories"), headers=t.admin.headers, json={"name": "Drinks"}))
        engine = create_engine(url)
        with engine.connect() as c:
            before = row_counts(c)
        for rev in revs:
            branch = _branch_of(script, rev)
            # branch-qualified target: a bare revision id would also unwind every other branch
            command.downgrade(cfg, f"{branch}@{rev.down_revision}")
            command.upgrade(cfg, "heads")
            with engine.connect() as c:
                assert row_counts(c) == before, f"{rev.revision} lost data on downgrade/upgrade"
        engine.dispose()
