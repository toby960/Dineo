from __future__ import annotations

import uuid

import pytest

from modules.kitchen.domain.model import (
    ITEM_MACHINE,
    TICKET_MACHINE,
    ItemStatus,
    TicketStatus,
    next_ticket_status,
    order_item_fully_ready,
    route_item,
    sanitize_text,
)
from shared_kernel.errors import InvalidStateTransition

I = ItemStatus  # noqa: E741
T = TicketStatus


@pytest.mark.parametrize(
    ("current", "target", "ok"),
    [
        (T.PENDING_ACCEPTANCE, T.QUEUED, True),
        (T.PENDING_ACCEPTANCE, T.IN_PROGRESS, False),
        (T.QUEUED, T.IN_PROGRESS, True),
        (T.IN_PROGRESS, T.READY, True),
        (T.READY, T.BUMPED, True),
        (T.BUMPED, T.READY, True),
        (T.READY, T.IN_PROGRESS, False),
        (T.VOID, T.QUEUED, False),
        (T.IN_PROGRESS, T.QUEUED, False),
    ],
)
def test_ticket_machine(current: TicketStatus, target: TicketStatus, ok: bool) -> None:
    assert TICKET_MACHINE.can(current, target) is ok


def test_item_machine() -> None:
    assert ITEM_MACHINE.can(I.QUEUED, I.PREPARING)
    assert ITEM_MACHINE.can(I.QUEUED, I.READY)
    assert ITEM_MACHINE.can(I.READY, I.VOID)
    assert not ITEM_MACHINE.can(I.READY, I.PREPARING)
    with pytest.raises(InvalidStateTransition):
        ITEM_MACHINE.check(I.VOID, I.READY)


@pytest.mark.parametrize(
    ("current", "items", "expected"),
    [
        (T.QUEUED, [I.QUEUED, I.QUEUED], T.QUEUED),
        (T.QUEUED, [I.PREPARING, I.QUEUED], T.IN_PROGRESS),
        (T.QUEUED, [I.READY, I.QUEUED], T.IN_PROGRESS),
        (T.IN_PROGRESS, [I.READY, I.READY], T.READY),
        (T.IN_PROGRESS, [I.READY, I.VOID], T.READY),
        (T.IN_PROGRESS, [I.VOID, I.QUEUED], T.IN_PROGRESS),  # never back to QUEUED
        (T.QUEUED, [I.VOID, I.VOID], T.VOID),
        (T.QUEUED, [], T.VOID),
        (T.PENDING_ACCEPTANCE, [I.QUEUED], T.PENDING_ACCEPTANCE),
        (T.PENDING_ACCEPTANCE, [I.VOID], T.VOID),
        (T.BUMPED, [I.READY], T.BUMPED),
        (T.VOID, [I.READY], T.VOID),
    ],
)
def test_next_ticket_status(current: TicketStatus, items: list[ItemStatus], expected: TicketStatus) -> None:
    assert next_ticket_status(current, items) == expected


def test_order_item_ready_requires_every_station() -> None:
    assert not order_item_fully_ready([I.READY, I.PREPARING])
    assert not order_item_fully_ready([I.READY, I.QUEUED])
    assert order_item_fully_ready([I.READY, I.READY])
    assert order_item_fully_ready([I.READY, I.VOID])
    assert not order_item_fully_ready([I.VOID])
    assert not order_item_fully_ready([])


def test_routing() -> None:
    a, b, d, unknown = (uuid.uuid4() for _ in range(4))
    valid = {a, b, d}
    assert route_item([a, b], valid, d) == [a, b]
    assert route_item([a, a, b], valid, d) == [a, b]
    assert route_item([], valid, d) == [d]
    assert route_item([unknown], valid, d) == [d]
    assert route_item([unknown, b], valid, d) == [b]


def test_sanitize_text() -> None:
    assert sanitize_text(None, 200) is None
    assert sanitize_text("   ", 200) is None
    assert sanitize_text("no\x00 onions\x1b[31m\nplease", 200) == "no onions[31m please"
    assert sanitize_text("abc‮def", 200) == "abcdef"  # bidi override stripped
    assert sanitize_text("<b>extra</b> spicy", 200) == "<b>extra</b> spicy"  # rendered as text by KDS
    capped = sanitize_text("x" * 500, 200)
    assert capped is not None and len(capped) == 200 and capped.endswith("…")
