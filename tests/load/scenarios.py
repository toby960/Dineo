"""The seven load scenarios plus a step-up (knee) search.

Each scenario gets a fresh Recorder so its latency table covers only its own window; the
resource sampler runs for the whole profile and is sliced by scenario window.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import random
import time
import uuid
from dataclasses import dataclass, field
from typing import Any

from modules.payments.infrastructure.adapters.fake_gateway import build_event_body, sign_webhook
from tests.load import verify
from tests.load.actors import (
    JourneyStats,
    OrderTracker,
    ScreenStats,
    customer_sse,
    kds_screen,
    kitchen_bot,
    manager_dashboard,
    server_bot,
    sleep_or_stop,
    table_party,
)
from tests.load.client import Api, Guest, UnexpectedStatus
from tests.load.metrics import Recorder, Sampler
from tests.load.world import Location, Table, World, new_ip, random_cart


@dataclass
class Profile:
    name: str
    locations: int
    tables: int  # per location
    sessions: int  # concurrent guest devices across all locations
    browse_s: float = 60
    burst_window_s: float = 30
    kds_s: float = 60
    kds_screens: int = 4  # per location (stations + expo)
    dashboard_s: float = 60
    managers: int = 2  # per location
    soak_s: float = 360
    think_s: float = 4.0  # base think time for the soak journey
    prep_s: tuple[float, float] = (2.0, 6.0)
    kds_fallback_s: float = 10.0
    poll_s: float = 3.0  # guest/harness polling interval in the journey


PROFILES = {
    "quick": Profile("quick", 1, 6, 12, 3, 3, 4, 2, 4, 1, 5, 0.5, (0.2, 0.5), 1.5, 1.0),
    "pilot": Profile("pilot", 1, 30, 100),
    "small": Profile("small", 3, 60, 250, kds_screens=6),
}


@dataclass
class Ctx:
    api: Api
    world: World
    sampler: Sampler
    dsn: str
    webhook_secret: str
    rng: random.Random
    devices: list[tuple[Guest, Location, Table]] = field(default_factory=list)
    results: dict[str, Any] = field(default_factory=dict)

    def fresh(self) -> Recorder:
        self.api.rec = Recorder()
        return self.api.rec


def _window(
    ctx: Ctx, name: str, rec: Recorder, t0: float, extra: dict[str, Any] | None = None
) -> dict[str, Any]:
    t1 = time.monotonic()
    res = {
        "http": rec.summary(t0, t1),
        "latency": rec.custom_summary(),
        "resources": ctx.sampler.summary(t0, t1),
        "sample_errors": rec.errors[:15],
        **(extra or {}),
    }
    ctx.results[name] = res
    h = res["http"]
    print(
        f"  {name}: {h['requests']} req, {h['rps']} rps, p50 {h['p50']} p95 {h['p95']} p99 {h['p99']} ms, "
        f"errors {h['errors']} (5xx {h['http_5xx']}), conns max {res['resources'].get('db_conns_max')}, "
        f"outbox max {res['resources'].get('outbox_pending_max')}"
    )
    return res


class Bots:
    """Kitchen + floor staff bots for every location."""

    poll_s: float = 3.0  # set from the profile; bots poll at 0.5x (kitchen) / 0.67x (floor)

    def __init__(self, ctx: Ctx, prep: tuple[float, float]) -> None:
        self.stop = asyncio.Event()
        self.tasks = []
        kp, sp = Bots.poll_s * 0.5, Bots.poll_s * 0.67
        for loc in ctx.world.locations:
            self.tasks.append(asyncio.create_task(kitchen_bot(loc.staff, self.stop, ctx.rng, prep, kp)))
            self.tasks.append(asyncio.create_task(server_bot(loc.staff, self.stop, ctx.rng, sp)))

    async def close(self) -> None:
        self.stop.set()
        await asyncio.gather(*self.tasks, return_exceptions=True)


async def all_tables_available(ctx: Ctx) -> bool:
    for loc in ctx.world.locations:
        tabs = await loc.staff.req("GET", "/tables", "GET /tables", raise_unexpected=False)
        if not tabs or any(t["status"] != "AVAILABLE" for t in tabs):
            return False
    return True


# ---------------------------------------------------------------- S1 menu browsing
async def s1_browse(ctx: Ctx, p: Profile) -> dict[str, Any]:
    print("S1 menu browsing")
    rec = ctx.fresh()
    t0 = time.monotonic()
    tables = ctx.world.tables
    ctx.devices = []
    for i in range(p.sessions):
        loc, table = tables[i % len(tables)]
        ctx.devices.append((Guest(ctx.api, new_ip(ctx.rng)), loc, table))

    # stagger the QR scans over ~5 s like guests sitting down
    async def scan(g: Guest, table: Table) -> None:
        await asyncio.sleep(ctx.rng.uniform(0, min(5, p.browse_s / 3)))
        await g.scan(table.qr_token)

    await asyncio.gather(*[scan(g, t) for g, _, t in ctx.devices], return_exceptions=True)
    stop = asyncio.Event()

    async def browse(g: Guest) -> None:
        while not stop.is_set():
            r = ctx.rng.random()
            with contextlib.suppress(UnexpectedStatus):
                if r < 0.7:
                    await g.req("GET", "/menu", "GET /customer/menu")
                elif r < 0.85:
                    await g.req("GET", "/session", "GET /customer/session")
                elif r < 0.95:
                    await g.req("GET", "/orders", "GET /customer/orders")
                else:
                    await g.req("GET", "/bill/preview", "GET /customer/bill/preview", ok_also=(409,))
            if await sleep_or_stop(stop, ctx.rng.uniform(1, 4)):
                break

    tasks = [asyncio.create_task(browse(g)) for g, _, _ in ctx.devices if g.token]
    await asyncio.sleep(p.browse_s)
    stop.set()
    await asyncio.gather(*tasks, return_exceptions=True)
    return _window(ctx, "S1_menu_browsing", rec, t0, {"devices": len(tasks)})


# ---------------------------------------------------------------- S2 concurrent carts
async def s2_concurrent_carts(ctx: Ctx, p: Profile, rounds: int = 2) -> dict[str, Any]:
    """Every device submits a cart at the same instant; 10% also fire a same-key duplicate."""
    print("S2 concurrent cart submissions")
    rec = ctx.fresh()
    t0 = time.monotonic()
    menus = {loc.id: await loc_menu(ctx, loc) for loc in ctx.world.locations}
    dup_mismatch = 0
    created: set[str] = set()
    for _ in range(rounds):
        gate = asyncio.Event()

        async def submit(g: Guest, loc: Location, gate: asyncio.Event = gate) -> list[str]:
            key = f"load-{uuid.uuid4().hex}"
            cart = random_cart(menus[loc.id], ctx.rng)
            await gate.wait()
            calls = [g.submit_order(cart, key)]
            if ctx.rng.random() < 0.10:
                calls.append(g.submit_order(cart, key))
            res = await asyncio.gather(*calls, return_exceptions=True)
            return [r["id"] for r in res if isinstance(r, dict)]

        tasks = [asyncio.create_task(submit(g, loc)) for g, loc, _ in ctx.devices if g.token]
        await asyncio.sleep(0.5)
        gate.set()
        for ids in await asyncio.gather(*tasks, return_exceptions=True):
            if isinstance(ids, list):
                if len(set(ids)) > 1:
                    dup_mismatch += 1
                created.update(ids)
        await asyncio.sleep(p.poll_s)
    drain = await asyncio.to_thread(verify.wait_outbox_drained, ctx.dsn, 120)
    missing = await asyncio.to_thread(verify.orders_without_tickets, ctx.dsn, ctx.world.tenant_id)
    return _window(
        ctx,
        "S2_concurrent_carts",
        rec,
        t0,
        {
            "orders_created": len(created),
            "duplicate_key_produced_two_orders": dup_mismatch,
            "outbox_drain_s": round(drain, 2),
            "orders_without_tickets": missing,
        },
    )


async def loc_menu(ctx: Ctx, loc: Location) -> dict[str, Any]:
    if not loc.menu:
        g = next(g for g, gl, _ in ctx.devices if gl.id == loc.id and g.token)
        loc.menu = await g.req("GET", "/menu", "GET /customer/menu")
    return loc.menu


# ---------------------------------------------------------------- S3 peak burst
async def s3_burst(ctx: Ctx, p: Profile) -> dict[str, Any]:
    """Every table orders within `burst_window_s` (1-2 orders per table, random start times)."""
    print(f"S3 order burst: all tables within {p.burst_window_s}s")
    rec = ctx.fresh()
    t0 = time.monotonic()
    leads: dict[str, tuple[Guest, Location]] = {}
    for g, loc, table in ctx.devices:
        if g.token:
            leads.setdefault(table.id, (g, loc))
    n = 0

    async def table_orders(g: Guest, loc: Location) -> int:
        menu = await loc_menu(ctx, loc)
        k = ctx.rng.choice((1, 1, 2))
        done = 0
        for _ in range(k):
            await asyncio.sleep(ctx.rng.uniform(0, p.burst_window_s / k))
            with contextlib.suppress(UnexpectedStatus):
                await g.submit_order(random_cart(menu, ctx.rng))
                done += 1
        return done

    counts = await asyncio.gather(*[table_orders(g, loc) for g, loc in leads.values()])
    n = sum(counts)
    burst_end = time.monotonic()
    drain = await asyncio.to_thread(verify.wait_outbox_drained, ctx.dsn, 180)
    missing = await asyncio.to_thread(verify.orders_without_tickets, ctx.dsn, ctx.world.tenant_id)
    return _window(
        ctx,
        "S3_peak_burst",
        rec,
        t0,
        {
            "tables": len(leads),
            "orders": n,
            "burst_s": round(burst_end - t0, 1),
            "outbox_drain_after_burst_s": round(drain, 2),
            "orders_without_tickets": missing,
        },
    )


# ---------------------------------------------------------------- S4 KDS under flow
async def s4_kds(ctx: Ctx, p: Profile) -> dict[str, Any]:
    print(f"S4 KDS: {p.kds_screens}/location SSE screens + customer SSE while orders flow")
    rec = ctx.fresh()
    t0 = time.monotonic()
    stop = asyncio.Event()
    tracker = OrderTracker()
    screens: list[ScreenStats] = []
    tasks = []
    for loc in ctx.world.locations:
        for _ in range(p.kds_screens):
            st = ScreenStats()
            screens.append(st)
            tasks.append(
                asyncio.create_task(kds_screen(ctx.api, loc.staff, stop, tracker, st, p.kds_fallback_s))
            )
    for g, _, _ in ctx.devices:
        if g.token:
            tasks.append(asyncio.create_task(customer_sse(ctx.api, g, stop)))
    bots = Bots(ctx, p.prep_s)
    await asyncio.sleep(3)  # let screens connect
    leads: dict[str, tuple[Guest, Location]] = {}
    for g, loc, table in ctx.devices:
        if g.token:
            leads.setdefault(table.id, (g, loc))
    # each table orders every ~[kds_s/2 .. kds_s] seconds => steady flow
    flow_stop = asyncio.Event()

    async def flow(g: Guest, loc: Location) -> None:
        menu = await loc_menu(ctx, loc)
        while not flow_stop.is_set():
            if await sleep_or_stop(flow_stop, ctx.rng.uniform(p.kds_s / 4, p.kds_s / 1.5)):
                break
            with contextlib.suppress(UnexpectedStatus):
                o = await g.submit_order(random_cart(menu, ctx.rng))
                if o:
                    tracker.mark(o["id"])

    flows = [asyncio.create_task(flow(g, loc)) for g, loc in leads.values()]
    await asyncio.sleep(p.kds_s)
    flow_stop.set()
    await asyncio.gather(*flows, return_exceptions=True)
    await asyncio.sleep(p.kds_fallback_s + 2)  # > fallback refresh so every screen catches up
    stop.set()
    await asyncio.gather(*tasks, return_exceptions=True)
    await bots.close()
    n = len(tracker.submitted)
    per_screen_missing = [n - len(s.seen & set(tracker.submitted)) for s in screens]
    return _window(
        ctx,
        "S4_kds_sse",
        rec,
        t0,
        {
            "orders_tracked": n,
            "kds_screens": len(screens),
            "customer_sse_connections": sum(1 for g, _, _ in ctx.devices if g.token),
            "screens_connected_at_end": sum(1 for s in screens if s.connected),
            "screen_disconnects": sum(s.disconnects for s in screens),
            "hints_per_screen_avg": round(sum(s.hints for s in screens) / max(len(screens), 1), 1),
            "orders_never_seen_by_some_screen": max(per_screen_missing or [0]),
            "orders_never_seen_by_any_screen": n - len(tracker.first_seen),
        },
    )


# ---------------------------------------------------------------- S5 webhook burst
async def s5_webhooks(ctx: Ctx, p: Profile, replays: int = 3) -> dict[str, Any]:
    """Serve everything, create every bill + payment at once, then a burst of signed webhooks:
    per payment the hosted-page completion (event A) racing `replays` copies of event B and one
    more copy of event B later. Exactly one settlement per bill is expected."""
    print("S5 payment webhook burst with duplicates")
    rec = ctx.fresh()
    t0 = time.monotonic()
    bots = Bots(ctx, (0.2, 0.6))
    leads: dict[str, tuple[Guest, Location, Table]] = {}
    for g, loc, table in ctx.devices:
        if g.token:
            leads.setdefault(table.id, (g, loc, table))

    async def all_served(g: Guest) -> bool:
        data = await g.req("GET", "/orders", "GET /customer/orders")
        return all(o["status"] in ("SERVED", "COMPLETED") for o in data["items"])

    deadline = time.monotonic() + 300
    pending = list(leads.values())
    while pending and time.monotonic() < deadline:
        flags = await asyncio.gather(*[all_served(g) for g, _, _ in pending], return_exceptions=True)
        pending = [x for x, f in zip(pending, flags, strict=True) if f is not True]
        if pending:
            await asyncio.sleep(p.poll_s)
    serve_s = time.monotonic() - t0
    # pause the floor bots while we pay so clearing doesn't race the verification snapshot
    await bots.close()

    async def bill_and_pay(g: Guest) -> dict[str, Any] | None:
        try:
            bill = await g.req("POST", "/bill", "POST /customer/bill", ok_also=(409,))
            if bill is None:
                bill = await g.req("GET", "/bill", "GET /customer/bill")
            due = bill["balance_due_minor"]
            tip = round(due * 0.15)
            pay = await g.req(
                "POST",
                "/payments",
                "POST /customer/payments",
                {"bill_id": bill["id"], "amount_minor": due, "tip_minor": tip},
                headers={"Idempotency-Key": f"pay-{bill['id']}"},
            )
            return {"g": g, "bill": bill, "pay": pay, "due": due, "tip": tip}
        except UnexpectedStatus:
            return None

    t_pay = time.monotonic()
    paid = [x for x in await asyncio.gather(*[bill_and_pay(g) for g, _, _ in leads.values()]) if x]
    pay_create_s = time.monotonic() - t_pay
    expected_amount = sum(x["due"] for x in paid)
    expected_tips = sum(x["tip"] for x in paid)

    async def burst(x: dict[str, Any]) -> None:
        ref = x["pay"]["redirect_url"].rsplit("/", 1)[1]
        body = build_event_body(
            "checkout.approved", checkout_ref=ref, amount_minor=x["due"] + x["tip"], currency="USD"
        )
        hdr = {
            "X-Fake-Signature": sign_webhook(body, secret=ctx.webhook_secret),
            "Content-Type": "application/json",
        }
        calls = [
            ctx.api.call(
                "POST",
                f"/api/v1/payments/fake-provider/checkouts/{ref}/complete",
                "POST /fake-provider/checkouts/{ref}/complete",
                json={"outcome": "approve"},
                raise_unexpected=False,
            )
        ]
        calls += [
            ctx.api.call(
                "POST",
                "/api/v1/payments/webhooks/fake",
                "POST /payments/webhooks/fake",
                content=body,
                headers=hdr,
                raise_unexpected=False,
            )
            for _ in range(replays)
        ]
        await asyncio.gather(*calls)
        await asyncio.sleep(ctx.rng.uniform(0.5, 2))  # provider retry of the same event
        await ctx.api.call(
            "POST",
            "/api/v1/payments/webhooks/fake",
            "POST /payments/webhooks/fake [late replay]",
            content=body,
            headers=hdr,
            raise_unexpected=False,
        )

    t_burst = time.monotonic()
    await asyncio.gather(*[burst(x) for x in paid])
    burst_s = time.monotonic() - t_burst
    drain = await asyncio.to_thread(verify.wait_outbox_drained, ctx.dsn, 120)
    # every table should now be PAID_AWAITING_CLEARANCE
    states: dict[str, int] = {}
    for _, loc, table in leads.values():
        t = await loc.staff.req("GET", f"/tables/{table.id}", "GET /tables/{id}")
        states[t["status"]] = states.get(t["status"], 0) + 1
    bills_settled = 0
    for x in paid:
        b = await x["g"].req("GET", "/bill", "GET /customer/bill", raise_unexpected=False)
        bills_settled += 1 if b and b["status"] == "SETTLED" and b["balance_due_minor"] == 0 else 0
    reports = {}
    for loc in ctx.world.locations:
        reports[loc.id] = {
            "payments": await loc.staff.req("GET", "/reports/payments", "GET /reports/payments")
        }
    rep_amount = sum(r["payments"]["amount_minor"] for r in reports.values())
    rep_tips = sum(r["payments"]["tips_minor"] for r in reports.values())
    # clear + clean every table for the next scenario
    t_clear = time.monotonic()
    bots = Bots(ctx, (0.2, 0.6))
    for _ in range(100):
        if await all_tables_available(ctx):
            break
        await asyncio.sleep(p.poll_s)
    await bots.close()
    clear_s = time.monotonic() - t_clear
    ctx.devices = []
    return _window(
        ctx,
        "S5_webhook_burst",
        rec,
        t0,
        {
            "tables": len(leads),
            "payments": len(paid),
            "webhooks_sent": len(paid) * (replays + 2),
            "serve_all_s": round(serve_s, 1),
            "bill_and_payment_creation_s": round(pay_create_s, 1),
            "webhook_burst_s": round(burst_s, 1),
            "outbox_drain_s": round(drain, 2),
            "bills_settled_via_api": bills_settled,
            "table_states_after_payment": states,
            "expected_amount_minor_this_scenario": expected_amount,
            "expected_tips_minor_this_scenario": expected_tips,
            "report_amount_minor_cumulative": rep_amount,
            "report_tips_minor_cumulative": rep_tips,
            "clear_and_clean_all_s": round(clear_s, 1),
        },
    )


# ---------------------------------------------------------------- S6 dashboards
async def s6_dashboard(ctx: Ctx, p: Profile) -> dict[str, Any]:
    """Managers hammer reports/lists (think 1-3 s) while a background journey load runs."""
    print("S6 manager dashboard and reports under load")
    rec = ctx.fresh()
    t0 = time.monotonic()
    stop = asyncio.Event()
    tasks = []
    for loc in ctx.world.locations:
        for _ in range(p.managers):
            tasks.append(asyncio.create_task(manager_dashboard(loc.staff, stop, ctx.rng, (1, 3))))
    bots = Bots(ctx, p.prep_s)
    js = JourneyStats()
    parties = [
        asyncio.create_task(table_party(ctx.api, loc, t, stop, ctx.rng, js, None, p.think_s, p.poll_s))
        for loc, t in ctx.world.tables[: max(1, len(ctx.world.tables) // 3)]
    ]
    await asyncio.sleep(p.dashboard_s)
    stop.set()
    await asyncio.gather(*tasks, return_exceptions=True)
    # let in-flight parties pay and leave (cancelling mid-payment strands tables)
    _, still = await asyncio.wait(parties, timeout=300)
    for t in still:
        t.cancel()
    for _ in range(60):
        if await all_tables_available(ctx):
            break
        await asyncio.sleep(p.poll_s)
    await bots.close()
    return _window(ctx, "S6_dashboard", rec, t0, {"managers": len(tasks), "background_tables": len(parties)})


# ---------------------------------------------------------------- S7 soak
async def s7_soak(ctx: Ctx, p: Profile) -> dict[str, Any]:
    print(f"S7 full-journey soak for {p.soak_s}s on every table")
    rec = ctx.fresh()
    t0 = time.monotonic()
    stop = asyncio.Event()
    tracker = OrderTracker()
    screens = []
    side = []
    for loc in ctx.world.locations:
        for _ in range(max(1, p.kds_screens // 2)):
            st = ScreenStats()
            screens.append(st)
            side.append(
                asyncio.create_task(kds_screen(ctx.api, loc.staff, stop, tracker, st, p.kds_fallback_s))
            )
        side.append(asyncio.create_task(manager_dashboard(loc.staff, stop, ctx.rng, (5, 15))))
    bots = Bots(ctx, p.prep_s)
    js = JourneyStats()
    parties = [
        asyncio.create_task(table_party(ctx.api, loc, t, stop, ctx.rng, js, tracker, p.think_s, p.poll_s))
        for loc, t in ctx.world.tables
    ]
    await asyncio.sleep(p.soak_s)
    stop.set()
    print("  soak: stop issued, letting in-flight parties finish")
    _, still = await asyncio.wait(parties, timeout=300)
    for t in still:
        t.cancel()
    await asyncio.gather(*side, return_exceptions=True)
    # floor staff keep clearing until every table is AVAILABLE
    for _ in range(60):
        if await all_tables_available(ctx):
            break
        await asyncio.sleep(p.poll_s)
    await bots.close()
    return _window(
        ctx,
        "S7_soak",
        rec,
        t0,
        {
            "tables": len(parties),
            "parties_completed": js.cycles,
            "orders": js.orders,
            "collected_minor": js.paid_minor,
            "party_failures": len(js.failures),
            "party_failure_samples": js.failures[:10],
            "parties_unfinished_after_grace": len(still),
            "orders_per_min": round(js.orders / (p.soak_s / 60), 1),
        },
    )


# ---------------------------------------------------------------- step-up / knee
async def step_up(
    ctx: Ctx, steps: list[int], step_s: float, p95_limit_ms: float = 1000, err_limit: float = 0.01
) -> dict[str, Any]:
    """Closed-loop devices with short think time (0.5-1.5 s): 70% menu, 10% session, 10% orders
    list, 10% order submit. Increase device count until p95 or error rate breaks the limit."""
    print(f"Step-up: {steps} devices x {step_s}s")
    out = []
    # interleave locations so every step spreads devices over all of them
    per_loc = [[(loc, t) for t in loc.tables] for loc in ctx.world.locations]
    tables = [x for group in zip(*per_loc, strict=False) for x in group]
    pool: list[tuple[Guest, Location]] = []
    for n in steps:
        rec = ctx.fresh()
        while len(pool) < n:
            loc, table = tables[len(pool) % len(tables)]
            g = Guest(ctx.api, new_ip(ctx.rng))
            try:
                await g.scan(table.qr_token)
            except UnexpectedStatus:
                await asyncio.sleep(0.2)
                continue
            pool.append((g, loc))
        rec = ctx.fresh()  # exclude the scans
        menus = {loc.id: loc.menu or await loc_menu_any(ctx, loc, pool) for loc in ctx.world.locations}
        stop = asyncio.Event()

        async def device(
            g: Guest, loc: Location, stop: asyncio.Event = stop, menus: dict[str, Any] = menus
        ) -> None:
            while not stop.is_set():
                r = ctx.rng.random()
                with contextlib.suppress(UnexpectedStatus):
                    if r < 0.7:
                        await g.req("GET", "/menu", "GET /customer/menu")
                    elif r < 0.8:
                        await g.req("GET", "/session", "GET /customer/session")
                    elif r < 0.9:
                        await g.req("GET", "/orders", "GET /customer/orders")
                    else:
                        await g.submit_order(random_cart(menus[loc.id], ctx.rng, 2), ok_also=(409,))
                if await sleep_or_stop(stop, ctx.rng.uniform(0.5, 1.5)):
                    break

        t0 = time.monotonic()
        tasks = [asyncio.create_task(device(g, loc)) for g, loc in pool[:n]]
        await asyncio.sleep(step_s)
        stop.set()
        await asyncio.gather(*tasks, return_exceptions=True)
        res = {
            "devices": n,
            "http": rec.summary(t0, time.monotonic()),
            "resources": ctx.sampler.summary(t0, time.monotonic()),
            "sample_errors": rec.errors[:8],
        }
        h = res["http"]
        print(
            f"  {n} devices: {h['rps']} rps, p50 {h['p50']} p95 {h['p95']} p99 {h['p99']} ms, "
            f"err {h['error_rate']:.2%} (5xx {h['http_5xx']}), conns {res['resources'].get('db_conns_max')}, "
            f"cpu {res['resources'].get('api_cpu_pct_avg')}%"
        )
        out.append(res)
        await asyncio.to_thread(verify.wait_outbox_drained, ctx.dsn, 120)
        if h["p95"] > p95_limit_ms or h["error_rate"] > err_limit:
            print("  knee reached")
            break
    ctx.results["step_up"] = out
    return {"steps": out}


async def loc_menu_any(ctx: Ctx, loc: Location, pool: list[tuple[Guest, Location]]) -> dict[str, Any]:
    g = next(g for g, gl in pool if gl.id == loc.id)
    loc.menu = await g.req("GET", "/menu", "GET /customer/menu")
    return loc.menu


def dump(results: dict[str, Any], path: str) -> None:
    with open(path, "w") as f:
        json.dump(results, f, indent=2, default=str)
