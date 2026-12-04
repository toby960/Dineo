"""Seed a realistic dataset through the public API, then EXPLAIN ANALYZE the hot queries.

Not collected by pytest (heavy). Run:

    PYTHONPATH=.:packages:apps/api:apps/worker uv run python -m tests.db.explain_hot_queries \
        --db smartserve_qa_explain --tenants 3 --days 30 --sessions 12 [--reuse] [--keep]

Every request goes through the real app (validation, events, inline dispatch), so all
read models (KDS, tasks, analytics facts) are populated exactly as in production. The SQL
issued by each hot endpoint is captured from the engine and re-run under
EXPLAIN (ANALYZE, BUFFERS) with the same parameters.
"""

from __future__ import annotations

import argparse
import json
import os
import random
import time
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

os.environ.setdefault("SMARTSERVE_ENVIRONMENT", "test")
os.environ["SMARTSERVE_EVENT_DISPATCH"] = "inline"
os.environ["SMARTSERVE_BACKGROUND_DISPATCH"] = "false"
os.environ["SMARTSERVE_BOOTSTRAP_TOKEN"] = "qa-bootstrap-token"
os.environ.setdefault("SMARTSERVE_SECRET_KEY", "qa-secret-key-" + "x" * 40)
os.environ["SMARTSERVE_ENABLE_FAKE_PAYMENTS"] = "true"

from sqlalchemy import create_engine, event, text
from sqlalchemy.engine import make_url

PASSWORD = "correct-horse-battery"
ADMIN_URL = "postgresql+psycopg://smartserve:smartserve@localhost:55432/smartserve"
rnd = random.Random(42)


def ok(r: Any, *codes: int) -> Any:
    if r.status_code not in (codes or (200, 201)):
        raise RuntimeError(f"{r.request.method} {r.request.url}: {r.status_code} {r.text[:500]}")
    return r.json() if r.content else None


class Seeder:
    def __init__(self, client: Any) -> None:
        self.c = client
        self.requests = 0

    def req(self, method: str, url: str, headers: dict[str, str] | None = None, body: Any = None) -> Any:
        from shared_kernel.ratelimit import reset_all

        self.requests += 1
        if self.requests % 50 == 0:
            reset_all()
        r = self.c.request(method, url, headers=headers or {}, json=body)
        self.c.cookies.clear()
        return r

    def tenant(self, i: int) -> dict[str, Any]:
        suffix = uuid.uuid4().hex[:8]
        email = f"qa-admin-{i}-{suffix}@example.com"
        data = ok(
            self.req(
                "POST",
                "/api/v1/onboarding",
                {"X-Bootstrap-Token": "qa-bootstrap-token"},
                {
                    "tenant_name": f"QA Bistro {i}",
                    "location_name": "Main",
                    "admin_email": email,
                    "admin_password": PASSWORD,
                    "admin_name": "Admin",
                    "currency": "USD",
                    "timezone": "America/New_York",
                },
            )
        )
        tok = ok(self.req("POST", "/api/v1/auth/login", body={"email": email, "password": PASSWORD}))
        h = {"Authorization": f"Bearer {tok['access_token']}"}
        base = f"/api/v1/locations/{data['location_id']}"
        t = {
            "h": h,
            "base": base,
            "email": email,
            "tenant_id": data["tenant_id"],
            "location_id": data["location_id"],
        }
        settings = ok(self.req("GET", base + "/settings", h))["settings"]
        settings["tax_rates"] = [{"category": "standard", "name": "Sales tax", "percent": "8.875"}]
        ok(self.req("PUT", base + "/settings", h, settings))
        stations = [
            ok(self.req("POST", base + "/kitchen/stations", h, {"name": n}))["id"]
            for n in ("Grill", "Fry", "Bar")
        ]
        items = []
        for ci, cname in enumerate(["Starters", "Mains", "Desserts", "Drinks"]):
            cat = ok(self.req("POST", base + "/menu/categories", h, {"name": cname}))
            for k in range(6):
                body = {
                    "category_id": cat["id"],
                    "name": f"{cname} {k}",
                    "price_minor": rnd.choice([450, 650, 900, 1250, 1600, 2200]),
                    "station_ids": [stations[(ci + k) % 3]],
                }
                items.append(ok(self.req("POST", base + "/menu/items", h, body))["id"])
        ok(self.req("POST", base + "/menu/publish", h))
        tables = []
        for n in range(25):
            tb = ok(self.req("POST", base + "/tables", h, {"label": f"T{n}", "capacity": 4}))
            qr = ok(self.req("GET", base + f"/tables/{tb['id']}/qr", h))["url"].rsplit("/t/", 1)[1]
            tables.append((tb["id"], qr))
        t.update(items=items, tables=tables)
        return t

    def relogin(self, t: dict[str, Any]) -> None:
        tok = ok(self.req("POST", "/api/v1/auth/login", body={"email": t["email"], "password": PASSWORD}))
        t["h"] = {"Authorization": f"Bearer {tok['access_token']}"}

    def kitchen_done(self, t: dict[str, Any], order_id: str) -> None:
        h, base = t["h"], t["base"]
        tickets = [
            x
            for x in ok(self.req("GET", base + "/kitchen/tickets", h))["tickets"]
            if x["order_id"] == order_id
        ]
        for x in tickets:
            ok(self.req("POST", base + f"/kitchen/tickets/{x['id']}/start", h))
        for x in tickets:
            ok(self.req("POST", base + f"/kitchen/tickets/{x['id']}/ready", h))

    def dining(self, t: dict[str, Any], table: tuple[str, str], clock: Any, finish: bool = True) -> int:
        h, base = t["h"], t["base"]
        table_id, qr = table
        sess = ok(self.req("POST", f"/api/v1/tables/qr/{qr}/sessions"), 201)
        ch = {"X-Table-Session": sess["token"]}
        orders = 0
        for _ in range(rnd.choice([1, 2, 3, 3, 4])):
            clock.advance(minutes=rnd.randint(2, 10))
            items = [
                {"menu_item_id": rnd.choice(t["items"]), "quantity": rnd.randint(1, 3)}
                for _ in range(rnd.randint(1, 3))
            ]
            o = ok(
                self.req(
                    "POST",
                    "/api/v1/customer/orders",
                    {**ch, "Idempotency-Key": f"qa-{uuid.uuid4().hex}"},
                    {"items": items},
                ),
                201,
            )
            orders += 1
            if not finish and rnd.random() < 0.5:
                continue  # leave some work in the kitchen for the live KDS snapshot
            clock.advance(minutes=rnd.randint(5, 15))
            self.kitchen_done(t, o["id"])
            clock.advance(minutes=2)
            ok(self.req("POST", base + f"/orders/{o['id']}/serve", h))
        if not finish:
            return orders
        clock.advance(minutes=rnd.randint(20, 40))
        bill = ok(self.req("POST", "/api/v1/customer/bill", ch), 201)
        pay = ok(
            self.req(
                "POST",
                "/api/v1/customer/payments",
                {**ch, "Idempotency-Key": f"qa-{uuid.uuid4().hex}"},
                {
                    "bill_id": bill["id"],
                    "amount_minor": bill["total_minor"],
                    "tip_minor": min(rnd.choice([0, 200, 500]), bill["total_minor"]),
                },
            ),
            201,
        )
        ref = pay["redirect_url"].rsplit("/", 1)[1]
        ok(
            self.req(
                "POST",
                f"/api/v1/payments/fake-provider/checkouts/{ref}/complete",
                body={"outcome": "approve"},
            )
        )
        clock.advance(minutes=5)
        ok(self.req("POST", base + f"/tables/{table_id}/vacate", h))
        ok(self.req("POST", base + f"/tables/{table_id}/cleaning/start", h))
        tasks = ok(self.req("GET", base + "/tasks?status=open", h))["tasks"]
        clean = next(x for x in tasks if x["kind"] == "CLEAN_TABLE" and x["table_id"] == table_id)
        for step in ("claim", "start", "complete"):
            ok(self.req("POST", base + f"/tasks/{clean['id']}/{step}", h))
        clock.advance(minutes=3)
        return orders


def seed(client: Any, tenants: int, days: int, sessions: int) -> list[dict[str, Any]]:
    from shared_kernel.clock import FixedClock, set_clock

    start = datetime.now(UTC).replace(hour=16, minute=0, second=0, microsecond=0) - timedelta(days=days)
    clock = FixedClock(start)
    set_clock(clock)
    s = Seeder(client)
    ts = [s.tenant(i) for i in range(tenants)]
    total, t0 = 0, time.perf_counter()
    for day in range(days):
        clock._at = start + timedelta(days=day)
        for t in ts:
            s.relogin(t)
            for k in range(sessions):
                clock._at = start + timedelta(days=day, minutes=25 * k)
                total += s.dining(t, t["tables"][k % len(t["tables"])], clock)
        print(
            f"day {day + 1}/{days}: {total} orders, {s.requests} requests, {time.perf_counter() - t0:.0f}s",
            flush=True,
        )
    clock._at = start + timedelta(days=days)
    for t in ts:  # live service: open tables with work in progress
        s.relogin(t)
        for k in range(8):
            total += s.dining(t, t["tables"][k], clock, finish=False)
    print(f"seeded {total} orders via {s.requests} requests in {time.perf_counter() - t0:.0f}s")
    return ts


def hot_endpoints(t: dict[str, Any], days: int, client: Any) -> dict[str, tuple[str, str, dict[str, str]]]:
    from shared_kernel.clock import utcnow

    h, base = t["h"], t["base"]
    today = utcnow().date()
    frm = (today - timedelta(days=days)).isoformat()
    sess = ok(client.post(f"/api/v1/tables/qr/{t['tables'][20][1]}/sessions"), 201)
    client.cookies.clear()
    ch = {"X-Table-Session": sess["token"]}
    return {
        "customer menu": ("GET", "/api/v1/customer/menu", ch),
        "customer bill": ("GET", "/api/v1/customer/bill/preview", ch),
        "customer orders": ("GET", "/api/v1/customer/orders", ch),
        "KDS snapshot (active)": ("GET", base + "/kitchen/tickets", h),
        "KDS recent": ("GET", base + "/kitchen/tickets?view=recent", h),
        "staff tasks open": ("GET", base + "/tasks?status=open", h),
        "orders list": ("GET", base + "/orders?limit=50", h),
        "orders by status": ("GET", base + "/orders?status=ACCEPTED&status=IN_PREPARATION&limit=50", h),
        "bills list": ("GET", base + "/bills?limit=50", h),
        "payments list": ("GET", base + "/payments?limit=50", h),
        "reconciliation": ("GET", base + f"/payments/reconciliation?date={today.isoformat()}", h),
        "tables board": ("GET", base + "/tables", h),
        "notifications feed": ("GET", base + "/notifications", h),
        "report sales 30d": ("GET", base + f"/reports/sales?from={frm}&to={today.isoformat()}", h),
        "report items 30d": ("GET", base + f"/reports/items?from={frm}&to={today.isoformat()}", h),
        "report service-times": (
            "GET",
            base + f"/reports/service-times?from={frm}&to={today.isoformat()}",
            h,
        ),
        "report payments 30d": ("GET", base + f"/reports/payments?from={frm}&to={today.isoformat()}", h),
    }


def summarize(plan: dict[str, Any]) -> dict[str, Any]:
    scans: list[str] = []

    def walk(node: dict[str, Any]) -> None:
        nt = node.get("Node Type", "")
        if "Scan" in nt and "Relation Name" in node:
            removed = node.get("Rows Removed by Filter", 0)
            idx = node.get("Index Name", "")
            scans.append(
                f"{nt}:{node['Relation Name']}{'(' + idx + ')' if idx else ''}"
                f" rows={node.get('Actual Rows')}x{node.get('Actual Loops')}"
                + (f" removed={removed}" if removed else "")
            )
        for child in node.get("Plans", []):
            walk(child)

    walk(plan["Plan"])
    return {"ms": round(plan["Execution Time"], 2), "scans": scans}


def explain(engine: Any, app: Any, client: Any, tenants: list[dict[str, Any]], days: int) -> dict[str, Any]:
    captured: list[tuple[str, Any]] = []

    def capture(_conn: Any, _cursor: Any, statement: str, parameters: Any, _ctx: Any, _many: bool) -> None:
        captured.append((statement, parameters))

    results: dict[str, Any] = {}
    t = tenants[-1]
    endpoints = hot_endpoints(t, days, client)
    with engine.connect() as ex:
        for name, (method, url, headers) in endpoints.items():
            captured.clear()
            event.listen(engine, "before_cursor_execute", capture)
            try:
                started = time.perf_counter()
                r = client.request(method, url, headers=headers)
                wall = (time.perf_counter() - started) * 1000
            finally:
                event.remove(engine, "before_cursor_execute", capture)
            entries = []
            for stmt, params in captured:
                if not stmt.lstrip().upper().startswith("SELECT") or "FOR UPDATE" in stmt.upper():
                    continue
                plan = ex.exec_driver_sql(
                    "EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) " + stmt, params
                ).scalar_one()
                flat = " ".join(stmt.split())
                entries.append({"sql": flat[flat.find(" FROM ") :][:260], **summarize(plan[0])})
            results[name] = {"status": r.status_code, "wall_ms": round(wall, 1), "queries": entries}
        # outbox poll as the dispatcher issues it (empty backlog after inline dispatch)
        captured.clear()
        event.listen(engine, "before_cursor_execute", capture)
        try:
            app.state.dispatcher.dispatch_pending()
        finally:
            event.remove(engine, "before_cursor_execute", capture)
        polls = [(s, p) for s, p in captured if "platform_outbox" in s and "FOR UPDATE" in s.upper()]
        entries = []
        for stmt, params in polls[:1]:
            ex.rollback()
            plan = ex.exec_driver_sql("EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) " + stmt, params).scalar_one()
            ex.rollback()
            entries.append({"sql": " ".join(stmt.split())[:220], **summarize(plan[0])})
        results["outbox poll"] = {"status": 0, "wall_ms": 0, "queries": entries}
    return results


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default="smartserve_qa_explain")
    ap.add_argument("--tenants", type=int, default=3)
    ap.add_argument("--days", type=int, default=30)
    ap.add_argument("--sessions", type=int, default=12)
    ap.add_argument("--reuse", action="store_true", help="skip seeding; DB must exist (tenants re-created)")
    ap.add_argument("--keep", action="store_true", help="keep the database afterwards")
    ap.add_argument("--json", default="")
    args = ap.parse_args()

    url = make_url(ADMIN_URL).set(database=args.db).render_as_string(hide_password=False)
    os.environ["SMARTSERVE_DATABASE_URL"] = url
    admin = create_engine(ADMIN_URL, isolation_level="AUTOCOMMIT")
    if not args.reuse:
        with admin.connect() as c:
            c.execute(text(f'DROP DATABASE IF EXISTS "{args.db}" WITH (FORCE)'))
            c.execute(text(f'CREATE DATABASE "{args.db}"'))
        from alembic import command

        from smartserve_api.migrate import alembic_config

        command.upgrade(alembic_config(url), "heads")
    from fastapi.testclient import TestClient

    from shared_kernel.db import configure_engine

    engine = configure_engine(url)
    from smartserve_api.main import create_app

    app = create_app()
    try:
        with TestClient(app) as client:
            if args.reuse:
                tenants = seed(client, 1, 1, 2)  # fresh credentials for the explain pass
            else:
                tenants = seed(client, args.tenants, args.days, args.sessions)
            with engine.connect() as c:
                c.execute(text("ANALYZE"))
                c.commit()
                counts = {
                    r[0]: r[1]
                    for r in c.execute(
                        text("select relname, n_live_tup from pg_stat_user_tables order by n_live_tup desc")
                    )
                }
            print("row counts:", json.dumps({k: v for k, v in counts.items() if v}, indent=0))
            results = explain(engine, app, client, tenants, args.days)
        for name, res in results.items():
            print(f"\n## {name}  (HTTP {res['status']}, {res['wall_ms']} ms wall)")
            for q in res["queries"]:
                print(f"  {q['ms']:>8} ms  {q['sql']}")
                for s in q["scans"]:
                    print(f"             - {s}")
        if args.json:
            with open(args.json, "w") as f:
                json.dump({"counts": counts, "results": results}, f, indent=1, default=str)
    finally:
        engine.dispose()
        if not args.keep:
            with admin.connect() as c:
                c.execute(text(f'DROP DATABASE IF EXISTS "{args.db}" WITH (FORCE)'))
        admin.dispose()


if __name__ == "__main__":
    main()
