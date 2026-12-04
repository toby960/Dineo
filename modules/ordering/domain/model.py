"""Ordering domain: statuses, lifecycle, pure validation and pricing rules (no I/O)."""

from __future__ import annotations

import re
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime
from enum import StrEnum
from zoneinfo import ZoneInfo

from shared_kernel.state_machine import StateMachine

MAX_QUANTITY = 50
MAX_LINES = 50
MAX_INSTRUCTIONS = 200
MAX_REASON = 200


class OrderStatus(StrEnum):
    DRAFT = "DRAFT"  # reserved (carts live in the browser in R1)
    SUBMITTED = "SUBMITTED"
    ACCEPTED = "ACCEPTED"
    IN_PREPARATION = "IN_PREPARATION"
    READY = "READY"
    SERVED = "SERVED"
    COMPLETED = "COMPLETED"
    REJECTED = "REJECTED"
    CANCEL_REQUESTED = "CANCEL_REQUESTED"  # reserved
    CANCELLED = "CANCELLED"
    PARTIALLY_FULFILLED = "PARTIALLY_FULFILLED"


class ItemStatus(StrEnum):
    QUEUED = "QUEUED"
    PREPARING = "PREPARING"
    READY = "READY"
    CANCELLED = "CANCELLED"


class OrderSource(StrEnum):
    CUSTOMER_QR = "customer_qr"
    STAFF = "staff"


S = OrderStatus

ORDER_LIFECYCLE: StateMachine[OrderStatus] = StateMachine(
    "order",
    {
        S.SUBMITTED: {S.ACCEPTED, S.REJECTED, S.CANCELLED},
        # staff may serve before the KDS marked everything ready (paper/KDS-down fallback)
        S.ACCEPTED: {S.IN_PREPARATION, S.CANCELLED, S.SERVED},
        S.IN_PREPARATION: {S.READY, S.CANCELLED, S.SERVED, S.PARTIALLY_FULFILLED},
        S.READY: {S.SERVED, S.PARTIALLY_FULFILLED, S.CANCELLED},
        S.SERVED: {S.COMPLETED},
        S.PARTIALLY_FULFILLED: {S.COMPLETED},
    },
)

UNFINISHED: frozenset[OrderStatus] = frozenset({S.SUBMITTED, S.ACCEPTED, S.IN_PREPARATION, S.READY})
NOT_BILLABLE: frozenset[OrderStatus] = frozenset({S.DRAFT, S.REJECTED, S.CANCELLED})
CUSTOMER_CANCELLABLE: frozenset[OrderStatus] = frozenset({S.SUBMITTED, S.ACCEPTED})
SERVABLE: frozenset[OrderStatus] = frozenset({S.ACCEPTED, S.IN_PREPARATION, S.READY})
SERVED_STATES: frozenset[OrderStatus] = frozenset({S.SERVED, S.PARTIALLY_FULFILLED, S.COMPLETED})
ITEM_CANCELLABLE_ORDER_STATES: frozenset[OrderStatus] = frozenset(
    {S.SUBMITTED, S.ACCEPTED, S.IN_PREPARATION, S.READY}
)

# C0/C1 control characters and other invisible format chars (NUL breaks Postgres JSONB).
_CONTROL = re.compile("[\x00-\x08\x0b-\x1f\x7f-\x9f\u200b-\u200f\u2028-\u202e\u2060-\u2064\ufeff]")
_WS = re.compile(r"[\t\n]+")


def sanitize_text(value: str | None, max_len: int = MAX_INSTRUCTIONS) -> str | None:
    """Strip control characters (incl. NUL), turn tabs/newlines into spaces, trim, cap length.

    Returns None for empty results. Rendering-side escaping (XSS) is still the UI's job.
    """
    if value is None:
        return None
    cleaned = _CONTROL.sub("", value)
    cleaned = _WS.sub(" ", cleaned).strip()
    cleaned = cleaned[:max_len].strip()
    return cleaned or None


# ------------------------------------------------------------------ modifiers & pricing
@dataclass(frozen=True)
class OptionSpec:
    id: uuid.UUID
    name: str
    price_delta_minor: int
    is_available: bool


@dataclass(frozen=True)
class GroupSpec:
    id: uuid.UUID
    name: str
    min_select: int
    max_select: int
    options: tuple[OptionSpec, ...]


@dataclass(frozen=True)
class ChosenModifier:
    group_id: uuid.UUID
    group_name: str
    option_id: uuid.UUID
    name: str
    price_delta_minor: int


def validate_modifiers(
    groups: Sequence[GroupSpec], selected: Sequence[uuid.UUID]
) -> tuple[list[ChosenModifier], list[dict[str, str]]]:
    """Resolve selected option ids against the item's groups.

    Returns (chosen modifiers in group/option order, problems). Problems are
    dicts with `reason` in: duplicate_option, unknown_option, option_unavailable,
    too_few_selected, too_many_selected.
    """
    problems: list[dict[str, str]] = []
    seen: set[uuid.UUID] = set()
    for oid in selected:
        if oid in seen:
            problems.append({"modifier_option_id": str(oid), "reason": "duplicate_option"})
        seen.add(oid)
    by_option: dict[uuid.UUID, tuple[GroupSpec, OptionSpec]] = {
        o.id: (g, o) for g in groups for o in g.options
    }
    for oid in seen:
        if oid not in by_option:
            problems.append({"modifier_option_id": str(oid), "reason": "unknown_option"})
        elif not by_option[oid][1].is_available:
            problems.append({"modifier_option_id": str(oid), "reason": "option_unavailable"})
    chosen: list[ChosenModifier] = []
    for g in groups:
        picked = [o for o in g.options if o.id in seen]
        if len(picked) < g.min_select:
            problems.append({"modifier_group_id": str(g.id), "reason": "too_few_selected"})
        if len(picked) > g.max_select:
            problems.append({"modifier_group_id": str(g.id), "reason": "too_many_selected"})
        chosen += [ChosenModifier(g.id, g.name, o.id, o.name, o.price_delta_minor) for o in picked]
    return chosen, problems


@dataclass(frozen=True)
class LinePrice:
    unit_price_minor: int
    line_total_minor: int


def price_line(base_price_minor: int, modifiers: Sequence[ChosenModifier], quantity: int) -> LinePrice:
    """unit = base + Σ modifier deltas (never below 0); line = unit * quantity."""
    if not 1 <= quantity <= MAX_QUANTITY:
        raise ValueError("quantity out of range")
    unit = max(0, base_price_minor + sum(m.price_delta_minor for m in modifiers))
    return LinePrice(unit, unit * quantity)


# ------------------------------------------------------------------ numbering & cancel window
def business_date(at: datetime, timezone: str) -> date:
    """Calendar date of `at` in the location's timezone (order numbers reset daily)."""
    return at.astimezone(ZoneInfo(timezone)).date()


def format_order_number(n: int) -> str:
    """1 -> "0001"; widens past 9999."""
    return f"{n:04d}"


def within_cancel_window(submitted_at: datetime, now: datetime, window_seconds: int) -> bool:
    return (now - submitted_at).total_seconds() <= window_seconds


def ready_when_all_items_ready(item_statuses: Sequence[ItemStatus]) -> bool:
    """An order is READY when it has non-cancelled items and all of them are READY."""
    live = [s for s in item_statuses if s is not ItemStatus.CANCELLED]
    return bool(live) and all(s is ItemStatus.READY for s in live)
