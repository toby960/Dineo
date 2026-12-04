"""Realtime invalidation hints (not state): clients re-fetch authoritative REST snapshots.

`RealtimeBroker` fans hints out to the SSE subscribers of *this* process. With more than one
process (several uvicorn workers, or a separate dispatch worker) the dispatching process is not
the one holding the screens' connections, so `PostgresFanout` publishes each hint with
`pg_notify` and every API process runs a LISTEN thread that feeds its local broker (LT-3).
Hints lost during a listener reconnect are tolerated: clients also refresh periodically.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import threading
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from shared_kernel.events import EventEnvelope

log = logging.getLogger("smartserve.realtime")
CHANNEL = "smartserve_realtime"
_MAX_NOTIFY_BYTES = 7900  # PostgreSQL NOTIFY payload limit is 8000 bytes

# payload keys safe to forward to clients as hints (no PII, no payment details)
_HINT_KEYS = (
    "order_id",
    "table_id",
    "table_session_id",
    "ticket_id",
    "station_id",
    "bill_id",
    "task_id",
    "status",
    "kind",
)


@dataclass(eq=False)
class Subscriber:
    tenant_id: uuid.UUID
    location_id: uuid.UUID
    table_session_id: uuid.UUID | None
    loop: asyncio.AbstractEventLoop
    queue: asyncio.Queue[dict[str, Any]] = field(default_factory=lambda: asyncio.Queue(maxsize=500))


class RealtimeBroker:
    def __init__(self) -> None:
        self._subs: set[Subscriber] = set()
        self._lock = threading.Lock()

    def subscribe(self, sub: Subscriber) -> None:
        with self._lock:
            self._subs.add(sub)

    def unsubscribe(self, sub: Subscriber) -> None:
        with self._lock:
            self._subs.discard(sub)

    def __call__(self, envelope: EventEnvelope) -> None:
        self.publish(envelope)

    def publish(self, envelope: EventEnvelope) -> None:
        self.deliver(hint_message(envelope))

    def deliver(self, message: dict[str, Any]) -> None:
        """Fan one hint message (see `hint_message`) out to matching local subscribers."""
        tenant_id, location_id = message.get("tenant_id"), message.get("location_id")
        session_id, hint = message.get("table_session_id"), message["hint"]
        with self._lock:
            subs = list(self._subs)
        for sub in subs:
            if str(sub.tenant_id) != tenant_id or str(sub.location_id) != location_id:
                continue
            if sub.table_session_id is not None and str(sub.table_session_id) != session_id:
                continue
            try:
                sub.loop.call_soon_threadsafe(_put_nowait, sub.queue, hint)
            except RuntimeError:  # loop closed
                self.unsubscribe(sub)


def hint_message(envelope: EventEnvelope) -> dict[str, Any]:
    hint = {
        "event_type": envelope.event_type,
        "aggregate_id": str(envelope.aggregate_id),
        "occurred_at": envelope.occurred_at.isoformat(),
        **{k: envelope.payload[k] for k in _HINT_KEYS if k in envelope.payload},
    }
    session_id = envelope.payload.get("table_session_id")
    return {
        "tenant_id": str(envelope.tenant_id),
        "location_id": str(envelope.location_id) if envelope.location_id else None,
        "table_session_id": str(session_id) if session_id is not None else None,
        "hint": hint,
    }


def _put_nowait(queue: asyncio.Queue[dict[str, Any]], item: dict[str, Any]) -> None:
    if queue.full():
        with contextlib.suppress(asyncio.QueueEmpty):
            queue.get_nowait()
    queue.put_nowait(item)


broker = RealtimeBroker()


class PostgresFanout:
    """Dispatcher sink that broadcasts hints to every API process via LISTEN/NOTIFY."""

    def __init__(self, notify: Callable[[str, str], None], local: RealtimeBroker) -> None:
        self._notify = notify  # (channel, payload) -> None, e.g. `select pg_notify(...)`
        self._local = local

    def __call__(self, envelope: EventEnvelope) -> None:
        message = hint_message(envelope)
        payload = json.dumps(message, separators=(",", ":"), default=str)
        if len(payload.encode()) > _MAX_NOTIFY_BYTES:  # never expected for hints; keep the essentials
            message["hint"] = {k: message["hint"][k] for k in ("event_type", "aggregate_id", "occurred_at")}
            payload = json.dumps(message, separators=(",", ":"))
        self._notify(CHANNEL, payload)

    def listen_forever(self, conninfo: str, stop: threading.Event) -> None:
        """Run in a daemon thread: LISTEN and feed the local broker; reconnect with backoff."""
        import psycopg

        backoff = 0.5
        while not stop.is_set():
            try:
                with psycopg.connect(conninfo, autocommit=True, connect_timeout=5) as conn:
                    conn.execute(f"LISTEN {CHANNEL}")
                    backoff = 0.5
                    while not stop.is_set():
                        for note in conn.notifies(timeout=1.0):
                            try:
                                self._local.deliver(json.loads(note.payload))
                            except Exception:
                                log.exception("realtime: bad notification payload ignored")
            except Exception:
                if stop.is_set():
                    return
                log.warning("realtime listener disconnected; retrying in %.1fs", backoff)
                stop.wait(backoff)
                backoff = min(backoff * 2, 10.0)


def _pg_notify(channel: str, payload: str) -> None:
    from sqlalchemy import text

    from shared_kernel.db import get_engine

    with get_engine().begin() as conn:
        conn.execute(text("select pg_notify(:c, :p)"), {"c": channel, "p": payload})


def realtime_sinks(fanout: str) -> list[Callable[[EventEnvelope], None]]:
    """Dispatcher sinks for the configured fan-out mode."""
    if fanout == "postgres":
        return [PostgresFanout(_pg_notify, broker)]
    return [broker]


def listener_conninfo(database_url: str) -> str:
    """SQLAlchemy URL -> libpq conninfo for the LISTEN connection."""
    from sqlalchemy.engine import make_url

    return make_url(database_url).set(drivername="postgresql").render_as_string(hide_password=False)


def start_listener(database_url: str, stop: threading.Event) -> threading.Thread:
    fanout = PostgresFanout(_pg_notify, broker)
    thread = threading.Thread(
        target=fanout.listen_forever,
        args=(listener_conninfo(database_url), stop),
        name="realtime-listener",
        daemon=True,
    )
    thread.start()
    return thread
