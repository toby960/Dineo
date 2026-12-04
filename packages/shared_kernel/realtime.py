"""In-process realtime broker. Messages are invalidation hints, not state.

Clients reconnect and re-fetch authoritative REST snapshots. Single API instance only;
multi-instance fan-out (e.g. Postgres LISTEN/NOTIFY) is a documented follow-up.
"""

from __future__ import annotations

import asyncio
import contextlib
import threading
import uuid
from dataclasses import dataclass, field
from typing import Any

from shared_kernel.events import EventEnvelope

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
        hint = {
            "event_type": envelope.event_type,
            "aggregate_id": str(envelope.aggregate_id),
            "occurred_at": envelope.occurred_at.isoformat(),
            **{k: envelope.payload[k] for k in _HINT_KEYS if k in envelope.payload},
        }
        session_id = envelope.payload.get("table_session_id")
        with self._lock:
            subs = list(self._subs)
        for sub in subs:
            if sub.tenant_id != envelope.tenant_id or sub.location_id != envelope.location_id:
                continue
            if sub.table_session_id is not None and str(sub.table_session_id) != str(session_id):
                continue
            try:
                sub.loop.call_soon_threadsafe(_put_nowait, sub.queue, hint)
            except RuntimeError:  # loop closed
                self.unsubscribe(sub)


def _put_nowait(queue: asyncio.Queue[dict[str, Any]], item: dict[str, Any]) -> None:
    if queue.full():
        with contextlib.suppress(asyncio.QueueEmpty):
            queue.get_nowait()
    queue.put_nowait(item)


broker = RealtimeBroker()
