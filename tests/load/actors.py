"""Virtual staff and screens: kitchen bot, server bot, KDS screen (SSE), manager dashboard,
and a full-journey table party. Each is a long-running coroutine stopped by an asyncio.Event.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import random
import time
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

from tests.load.client import Api, Guest, Staff, UnexpectedStatus
from tests.load.world import Location, Table, new_ip, random_cart

# Statuses we provoke on purpose by racing staff bots / guests; not errors.
RACE_OK = (409,)


@dataclass
class OrderTracker:
    """order_id -> monotonic submit-completed time, for submit -> KDS visibility latency."""

    submitted: dict[str, float] = field(default_factory=dict)
    first_seen: dict[str, float] = field(default_factory=dict)  # order -> earliest screen sighting

    def mark(self, order_id: str) -> None:
        self.submitted.setdefault(order_id, time.monotonic())


async def sleep_or_stop(stop: asyncio.Event, seconds: float) -> bool:
    """Sleep; returns True if stop was set meanwhile."""
    try:
        await asyncio.wait_for(stop.wait(), timeout=max(seconds, 0))
        return True
    except TimeoutError:
        return False


_background: set[asyncio.Task[None]] = set()


def _spawn(coro: Any) -> None:
    task = asyncio.create_task(coro)
    _background.add(task)
    task.add_done_callback(_background.discard)


# ---------------------------------------------------------------- kitchen
async def kitchen_bot(
    staff: Staff,
    stop: asyncio.Event,
    rng: random.Random,
    prep: tuple[float, float],
    poll: float = 1.5,
    cooks: int = 6,
) -> None:
    """Polls the KDS snapshot, starts QUEUED tickets, marks them READY after `prep` seconds.
    At most `cooks` taps are in flight per location, like a real line of cooks at the screens."""
    busy: set[str] = set()
    hands = asyncio.Semaphore(cooks)

    async def cook(ticket_id: str) -> None:
        try:
            async with hands:
                await asyncio.sleep(rng.uniform(0.2, 1.0))
                await staff.req(
                    "POST",
                    f"/kitchen/tickets/{ticket_id}/start",
                    "POST /kitchen/tickets/{id}/start",
                    ok_also=RACE_OK,
                )
            await asyncio.sleep(rng.uniform(*prep))
            async with hands:
                await staff.req(
                    "POST",
                    f"/kitchen/tickets/{ticket_id}/ready",
                    "POST /kitchen/tickets/{id}/ready",
                    ok_also=RACE_OK,
                )
        except UnexpectedStatus:
            busy.discard(ticket_id)  # retry on next poll

    while not stop.is_set():
        try:
            snap = await staff.req("GET", "/kitchen/tickets", "GET /kitchen/tickets [bot]")
            for t in snap["tickets"]:
                if t["status"] in ("QUEUED", "IN_PROGRESS") and t["id"] not in busy:
                    busy.add(t["id"])
                    _spawn(cook(t["id"]))
        except UnexpectedStatus:
            pass
        if await sleep_or_stop(stop, poll):
            break


# ---------------------------------------------------------------- server / floor staff
async def server_bot(
    staff: Staff, stop: asyncio.Event, rng: random.Random, poll: float = 2.0, servers: int = 6
) -> None:
    """Works the open task queue: serve ready orders, vacate paid tables, clean tables.
    At most `servers` tasks are worked at once per location."""
    handled: set[str] = set()
    people = asyncio.Semaphore(servers)

    async def work(task: dict[str, Any]) -> None:
        async with people:
            await _work(task)
        await asyncio.sleep(3)
        handled.discard(task["id"])  # if still open on a later poll, try again

    async def _work(task: dict[str, Any]) -> None:
        tid, kind = task["id"], task["kind"]
        try:
            await asyncio.sleep(rng.uniform(0.1, 0.5) * poll)  # walking to the table
            if kind == "SERVE_ORDER" and task.get("order_id"):
                await staff.req(
                    "POST", f"/orders/{task['order_id']}/serve", "POST /orders/{id}/serve", ok_also=RACE_OK
                )
            elif kind == "CLEAR_TABLE" and task.get("table_id"):
                await staff.req(
                    "POST", f"/tables/{task['table_id']}/vacate", "POST /tables/{id}/vacate", ok_also=RACE_OK
                )
            elif kind == "CLEAN_TABLE" and task.get("table_id"):
                await staff.req(
                    "POST",
                    f"/tables/{task['table_id']}/cleaning/start",
                    "POST /tables/{id}/cleaning/start",
                    ok_also=RACE_OK,
                )
                for step in ("claim", "start", "complete"):
                    await staff.req(
                        "POST", f"/tasks/{tid}/{step}", f"POST /tasks/{{id}}/{step}", ok_also=RACE_OK
                    )
            elif kind == "ASSIST_TABLE" and task.get("table_id"):
                await staff.req(
                    "POST",
                    f"/tables/{task['table_id']}/assistance/clear",
                    "POST /tables/{id}/assistance/clear",
                    ok_also=RACE_OK,
                )
        except UnexpectedStatus:
            pass

    while not stop.is_set():
        try:
            data = await staff.req("GET", "/tasks?status=open", "GET /tasks [bot]")
            for task in data["tasks"]:
                if task["id"] not in handled and task["status"] in ("OPEN", "ACKNOWLEDGED", "IN_PROGRESS"):
                    handled.add(task["id"])
                    _spawn(work(task))
        except UnexpectedStatus:
            pass
        if await sleep_or_stop(stop, poll):
            break


# ---------------------------------------------------------------- KDS screen over SSE
@dataclass
class ScreenStats:
    connected: bool = False
    hints: int = 0
    refreshes: int = 0
    seen: set[str] = field(default_factory=set)
    disconnects: int = 0
    last_error: str = ""


async def kds_screen(
    api: Api,
    staff: Staff,
    stop: asyncio.Event,
    tracker: OrderTracker,
    stats: ScreenStats,
    fallback_s: float = 10.0,
) -> None:
    """Mirrors apps/web/src/lib/live.ts: SSE hints -> 150 ms debounce -> GET snapshot; periodic
    fallback refresh every `fallback_s`; resync after (re)connect."""
    rec = api.rec
    wake = asyncio.Event()

    async def refresher() -> None:
        last = 0.0
        while not stop.is_set():
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(wake.wait(), timeout=max(0.0, fallback_s - (time.monotonic() - last)))
            if stop.is_set():
                break
            if wake.is_set():
                await asyncio.sleep(0.15)  # coalesce bursts of hints
                wake.clear()
            last = time.monotonic()
            try:
                snap = await staff.req("GET", "/kitchen/tickets", "GET /kitchen/tickets [kds]")
            except UnexpectedStatus:
                continue
            stats.refreshes += 1
            now = time.monotonic()
            for t in snap["tickets"]:
                oid = t["order_id"]
                if oid in stats.seen or oid not in tracker.submitted:
                    continue
                stats.seen.add(oid)
                lat = (now - tracker.submitted[oid]) * 1000
                rec.observe("kds.submit_to_screen_ms", lat)
                if oid not in tracker.first_seen:
                    tracker.first_seen[oid] = now
                    rec.observe("kds.submit_to_first_screen_ms", lat)

    async def listen() -> None:
        url = f"/api/v1/locations/{staff.location_id}/realtime"
        while not stop.is_set():
            try:
                async with api.sse.stream("GET", url, headers=staff.h) as r:
                    if r.status_code != 200:
                        rec.add("GET /realtime [sse connect]", r.status_code, 0, False)
                        await asyncio.sleep(2)
                        continue
                    stats.connected = True
                    event = ""
                    async for line in r.aiter_lines():
                        if stop.is_set():
                            break
                        if line.startswith("event:"):
                            event = line[6:].strip()
                        elif line.startswith("data:"):
                            if event == "hello":
                                wake.set()
                            elif event == "change":
                                stats.hints += 1
                                try:
                                    hint = json.loads(line[5:])
                                except ValueError:
                                    hint = {}
                                oid = hint.get("order_id")
                                if (
                                    hint.get("event_type") == "order.submitted.v1"
                                    and oid in tracker.submitted
                                ):
                                    rec.observe(
                                        "sse.submit_to_hint_ms",
                                        (time.monotonic() - tracker.submitted[oid]) * 1000,
                                    )
                                wake.set()
            except Exception as exc:  # network error -> reconnect like EventSource
                stats.last_error = repr(exc)
            stats.connected = False
            if not stop.is_set():
                stats.disconnects += 1
                await asyncio.sleep(1)

    tasks = [asyncio.create_task(refresher()), asyncio.create_task(listen())]
    await stop.wait()
    wake.set()
    for t in tasks:
        t.cancel()
    for t in tasks:
        with contextlib.suppress(asyncio.CancelledError, Exception):
            await t


async def customer_sse(api: Api, guest: Guest, stop: asyncio.Event) -> None:
    """A customer's order-status page holding an SSE connection (connection-count load only)."""
    while not stop.is_set():
        try:
            async with api.sse.stream("GET", "/api/v1/customer/realtime", headers=guest.h) as r:
                if r.status_code != 200:
                    api.rec.add(
                        "GET /customer/realtime [sse connect]", r.status_code, 0, r.status_code == 401
                    )
                    return  # session closed -> page would leave
                async for _ in r.aiter_lines():
                    if stop.is_set():
                        break
        except Exception as exc:  # dropped stream -> reconnect like EventSource
            api.rec.errors.append(f"customer sse dropped: {exc!r}"[:200])
        if not stop.is_set():
            await asyncio.sleep(1)


# ---------------------------------------------------------------- manager dashboard
DASHBOARD = [
    ("GET", "/reports/sales", "GET /reports/sales"),
    ("GET", "/reports/items", "GET /reports/items"),
    ("GET", "/reports/service-times", "GET /reports/service-times"),
    ("GET", "/reports/payments", "GET /reports/payments"),
    ("GET", "/orders?limit=50", "GET /orders"),
    ("GET", "/bills", "GET /bills"),
    ("GET", "/tables", "GET /tables"),
    ("GET", "/payments", "GET /payments"),
    ("GET", "/payments/reconciliation?date={today}", "GET /payments/reconciliation"),
]


async def manager_dashboard(
    staff: Staff, stop: asyncio.Event, rng: random.Random, think: tuple[float, float]
) -> None:
    while not stop.is_set():
        method, path, label = rng.choice(DASHBOARD)
        path = path.format(today=datetime.now(ZoneInfo("America/New_York")).date().isoformat())
        with contextlib.suppress(UnexpectedStatus):
            await staff.req(method, path, label)
        if await sleep_or_stop(stop, rng.uniform(*think)):
            break


# ---------------------------------------------------------------- a table party (full journey)
@dataclass
class JourneyStats:
    cycles: int = 0
    orders: int = 0
    paid_minor: int = 0
    failures: list[str] = field(default_factory=list)


async def table_party(
    api: Api,
    loc: Location,
    table: Table,
    stop: asyncio.Event,
    rng: random.Random,
    stats: JourneyStats,
    tracker: OrderTracker | None,
    think: float,
    poll: float = 3.0,
) -> None:
    """Loops the whole guest journey on one table until `stop`: scan, browse, order (1-2
    rounds, 1-3 devices), wait for service, bill, pay (fake provider), leave; then waits for
    staff to clear and clean the table before the next party sits down."""
    staff = loc.staff
    while not stop.is_set():
        try:
            await _one_party(api, loc, table, rng, stats, tracker, think, staff, poll)
            stats.cycles += 1
        except UnexpectedStatus as exc:
            stats.failures.append(str(exc))
            await asyncio.sleep(5)
        except TimeoutError as exc:
            stats.failures.append(f"timeout: {exc}")
        # wait until the floor staff have cleared/cleaned the table
        deadline = time.monotonic() + 180
        while time.monotonic() < deadline:
            t = await staff.req(
                "GET", f"/tables/{table.id}", "GET /tables/{id} [poll]", raise_unexpected=False
            )
            if t and t["status"] == "AVAILABLE":
                break
            await asyncio.sleep(poll)
        if await sleep_or_stop(stop, rng.uniform(think, think * 3)):
            break


async def _wait(cond_coro: Any, timeout: float, what: str, every: float = 3.0) -> Any:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        v = await cond_coro()
        if v:
            return v
        await asyncio.sleep(every)
    raise TimeoutError(what)


async def _one_party(
    api: Api,
    loc: Location,
    table: Table,
    rng: random.Random,
    stats: JourneyStats,
    tracker: OrderTracker | None,
    think: float,
    staff: Staff,
    poll: float,
) -> None:
    guests = [Guest(api, new_ip(rng)) for _ in range(rng.choice((1, 2, 2, 3)))]
    for g in guests:
        await g.scan(table.qr_token)
    menu = await guests[0].req("GET", "/menu", "GET /customer/menu")
    for g in guests[1:]:
        await g.req("GET", "/menu", "GET /customer/menu")
    await asyncio.sleep(rng.uniform(think, think * 2))  # reading the menu
    rounds = rng.choice((1, 1, 2))
    for _ in range(rounds):
        for g in rng.sample(guests, k=rng.randint(1, len(guests))):
            o = await g.submit_order(random_cart(menu, rng))
            stats.orders += 1
            if tracker is not None and o:
                tracker.mark(o["id"])
        # guests watch their order page (fallback polling)

        async def all_served() -> bool:
            data = await guests[0].req("GET", "/orders", "GET /customer/orders")
            return all(o["status"] in ("SERVED", "COMPLETED") for o in data["items"])

        await _wait(all_served, 240, f"orders served at {loc.name}/{table.label}", every=poll * 1.3)
        await asyncio.sleep(rng.uniform(think, think * 2))  # eating
    payer = guests[0]
    await payer.req("GET", "/bill/preview", "GET /customer/bill/preview")
    bill = await payer.req("POST", "/bill", "POST /customer/bill", ok_also=(409,))
    if bill is None:
        bill = await payer.req("GET", "/bill", "GET /customer/bill")
    due = bill["balance_due_minor"]
    tip = rng.choice((0, round(due * 0.15), round(due * 0.2)))
    pay = await payer.req(
        "POST",
        "/payments",
        "POST /customer/payments",
        {"bill_id": bill["id"], "amount_minor": due, "tip_minor": tip},
        headers={"Idempotency-Key": f"pay-{bill['id']}"},
    )
    ref = pay["redirect_url"].rsplit("/", 1)[1]
    await api.call(
        "GET", f"/api/v1/payments/fake-provider/checkouts/{ref}", "GET /fake-provider/checkouts/{ref}"
    )
    await api.call(
        "POST",
        f"/api/v1/payments/fake-provider/checkouts/{ref}/complete",
        "POST /fake-provider/checkouts/{ref}/complete",
        json={"outcome": "approve"},
    )

    async def paid() -> bool:
        p = await payer.req("GET", f"/payments/{pay['payment_id']}", "GET /customer/payments/{id}")
        return bool(p["status"] == "SUCCEEDED")

    await _wait(paid, 60, "payment succeeded", every=min(1.0, poll))
    stats.paid_minor += due + tip
