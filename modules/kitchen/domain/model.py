"""Kitchen domain rules: ticket/line state machines, routing, sanitising. Pure (no I/O)."""

from __future__ import annotations

import re
import unicodedata
import uuid
from collections.abc import Iterable, Sequence
from enum import StrEnum

from shared_kernel.state_machine import StateMachine

SPECIAL_INSTRUCTIONS_MAX = 200
ITEM_NAME_MAX = 200
DEFAULT_STATION_NAME = "Kitchen"


class TicketStatus(StrEnum):
    PENDING_ACCEPTANCE = "PENDING_ACCEPTANCE"  # hidden until order.accepted
    QUEUED = "QUEUED"
    IN_PROGRESS = "IN_PROGRESS"
    READY = "READY"
    BUMPED = "BUMPED"  # station done with it; recall brings it back to READY
    VOID = "VOID"


class ItemStatus(StrEnum):
    QUEUED = "QUEUED"
    PREPARING = "PREPARING"
    READY = "READY"
    VOID = "VOID"


T = TicketStatus
I = ItemStatus  # noqa: E741

TICKET_MACHINE: StateMachine[TicketStatus] = StateMachine(
    "kitchen.ticket",
    {
        T.PENDING_ACCEPTANCE: {T.QUEUED, T.VOID},
        T.QUEUED: {T.IN_PROGRESS, T.READY, T.VOID},
        T.IN_PROGRESS: {T.READY, T.VOID},
        T.READY: {T.BUMPED, T.VOID},
        T.BUMPED: {T.READY, T.VOID},
        T.VOID: set(),
    },
)

ITEM_MACHINE: StateMachine[ItemStatus] = StateMachine(
    "kitchen.ticket_item",
    {
        I.QUEUED: {I.PREPARING, I.READY, I.VOID},
        I.PREPARING: {I.READY, I.VOID},
        I.READY: {I.VOID},
        I.VOID: set(),
    },
)

ACTIONABLE_TICKET_STATUSES = frozenset({T.QUEUED, T.IN_PROGRESS, T.READY, T.BUMPED})
ACTIVE_VIEW_STATUSES = frozenset({T.QUEUED, T.IN_PROGRESS, T.READY})


def next_ticket_status(current: TicketStatus, item_statuses: Iterable[ItemStatus]) -> TicketStatus:
    """Ticket status implied by its lines.

    - no live (non-VOID) lines => VOID
    - PENDING_ACCEPTANCE / BUMPED are kept (they are explicit gates, not progress)
    - otherwise all live READY => READY; any started => IN_PROGRESS; else QUEUED
    - a started ticket never goes back to QUEUED (e.g. its started line was cancelled)
    """
    if current == T.VOID:
        return T.VOID
    live = [s for s in item_statuses if s != I.VOID]
    if not live:
        return T.VOID
    if current in (T.PENDING_ACCEPTANCE, T.BUMPED):
        return current
    if all(s == I.READY for s in live):
        return T.READY
    if any(s in (I.PREPARING, I.READY) for s in live) or current == T.IN_PROGRESS:
        return T.IN_PROGRESS
    return T.QUEUED


def order_item_fully_ready(statuses_across_tickets: Iterable[ItemStatus]) -> bool:
    """An order item is ready only when it is READY on every ticket it appears on."""
    live = [s for s in statuses_across_tickets if s != I.VOID]
    return bool(live) and all(s == I.READY for s in live)


def route_item(
    station_ids: Sequence[uuid.UUID], valid_station_ids: set[uuid.UUID], default_station_id: uuid.UUID
) -> list[uuid.UUID]:
    """Stations an order item goes to: its known active stations (deduped, ordered) or the default."""
    out: list[uuid.UUID] = []
    for sid in station_ids:
        if sid in valid_station_ids and sid not in out:
            out.append(sid)
    return out or [default_station_id]


_WS = re.compile(r"\s+")


def sanitize_text(value: str | None, max_len: int) -> str | None:
    """Strip control/format characters, collapse whitespace, cap length.

    The KDS renders text as plain text (never HTML); this only removes characters that could
    corrupt displays/printers or spoof layout (e.g. bidi overrides).
    """
    if value is None:
        return None
    cleaned = "".join(
        " " if ch in "\t\r\n" else ch
        for ch in value
        if ch in "\t\r\n" or unicodedata.category(ch) not in ("Cc", "Cf", "Cs", "Co", "Cn")
    )
    cleaned = _WS.sub(" ", cleaned).strip()
    if len(cleaned) > max_len:
        cleaned = cleaned[: max_len - 1].rstrip() + "…"
    return cleaned or None
