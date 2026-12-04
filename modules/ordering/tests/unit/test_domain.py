from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import pytest

from modules.ordering.domain.model import (
    ORDER_LIFECYCLE,
    ChosenModifier,
    GroupSpec,
    ItemStatus,
    OptionSpec,
    OrderStatus,
    business_date,
    format_order_number,
    price_line,
    ready_when_all_items_ready,
    sanitize_text,
    validate_modifiers,
    within_cancel_window,
)
from shared_kernel.errors import InvalidStateTransition

S = OrderStatus


# ------------------------------------------------------------------ lifecycle
@pytest.mark.parametrize(
    ("current", "target"),
    [
        (S.SUBMITTED, S.ACCEPTED),
        (S.SUBMITTED, S.REJECTED),
        (S.SUBMITTED, S.CANCELLED),
        (S.ACCEPTED, S.IN_PREPARATION),
        (S.ACCEPTED, S.CANCELLED),
        (S.ACCEPTED, S.SERVED),
        (S.IN_PREPARATION, S.READY),
        (S.IN_PREPARATION, S.PARTIALLY_FULFILLED),
        (S.READY, S.SERVED),
        (S.READY, S.PARTIALLY_FULFILLED),
        (S.SERVED, S.COMPLETED),
        (S.PARTIALLY_FULFILLED, S.COMPLETED),
    ],
)
def test_valid_transitions(current: OrderStatus, target: OrderStatus) -> None:
    ORDER_LIFECYCLE.check(current, target)


@pytest.mark.parametrize(
    ("current", "target"),
    [
        (S.SUBMITTED, S.READY),
        (S.SUBMITTED, S.SERVED),
        (S.SUBMITTED, S.IN_PREPARATION),
        (S.ACCEPTED, S.REJECTED),
        (S.ACCEPTED, S.READY),
        (S.REJECTED, S.ACCEPTED),
        (S.CANCELLED, S.ACCEPTED),
        (S.CANCELLED, S.SERVED),
        (S.SERVED, S.CANCELLED),
        (S.COMPLETED, S.SERVED),
        (S.READY, S.ACCEPTED),
        (S.DRAFT, S.SUBMITTED),
    ],
)
def test_invalid_transitions(current: OrderStatus, target: OrderStatus) -> None:
    with pytest.raises(InvalidStateTransition):
        ORDER_LIFECYCLE.check(current, target)


def test_terminal_states_have_no_exits() -> None:
    for s in (S.REJECTED, S.CANCELLED, S.COMPLETED):
        assert ORDER_LIFECYCLE.allowed_from(s) == frozenset()


# ------------------------------------------------------------------ modifiers
def _opt(name: str, delta: int = 0, available: bool = True) -> OptionSpec:
    return OptionSpec(uuid.uuid4(), name, delta, available)


SIZE_R, SIZE_L = _opt("Regular"), _opt("Large", 300)
SIZE = GroupSpec(uuid.uuid4(), "Size", 1, 1, (SIZE_R, SIZE_L))
CHEESE, BACON, EGG = _opt("Cheese", 100), _opt("Bacon", 200), _opt("Egg", 150, available=False)
EXTRAS = GroupSpec(uuid.uuid4(), "Extras", 0, 2, (CHEESE, BACON, EGG))


def test_valid_modifier_selection_ordered_by_group() -> None:
    chosen, problems = validate_modifiers([SIZE, EXTRAS], [BACON.id, SIZE_L.id])
    assert problems == []
    assert [c.name for c in chosen] == ["Large", "Bacon"]
    assert chosen[0].group_name == "Size"


def test_required_group_missing() -> None:
    _, problems = validate_modifiers([SIZE, EXTRAS], [CHEESE.id])
    assert {"modifier_group_id": str(SIZE.id), "reason": "too_few_selected"} in problems


def test_too_many_selected() -> None:
    _, problems = validate_modifiers([SIZE], [SIZE_R.id, SIZE_L.id])
    assert [p["reason"] for p in problems] == ["too_many_selected"]
    _, problems = validate_modifiers([SIZE, EXTRAS], [SIZE_R.id, CHEESE.id, BACON.id])
    assert problems == []


def test_unknown_unavailable_and_duplicate_options() -> None:
    stranger = uuid.uuid4()
    _, problems = validate_modifiers([SIZE, EXTRAS], [SIZE_R.id, stranger, EGG.id, CHEESE.id, CHEESE.id])
    reasons = sorted(p["reason"] for p in problems)
    assert reasons == ["duplicate_option", "option_unavailable", "unknown_option"]


def test_option_of_another_items_group_is_unknown() -> None:
    _, problems = validate_modifiers([EXTRAS], [SIZE_L.id])
    assert problems == [{"modifier_option_id": str(SIZE_L.id), "reason": "unknown_option"}]


def test_no_groups_no_options() -> None:
    assert validate_modifiers([], []) == ([], [])


# ------------------------------------------------------------------ pricing
def _mod(delta: int) -> ChosenModifier:
    return ChosenModifier(uuid.uuid4(), "G", uuid.uuid4(), "O", delta)


def test_price_line_includes_modifier_deltas() -> None:
    p = price_line(1250, [_mod(300), _mod(100)], 3)
    assert (p.unit_price_minor, p.line_total_minor) == (1650, 4950)


def test_price_line_never_negative() -> None:
    assert price_line(100, [_mod(-500)], 2).line_total_minor == 0


@pytest.mark.parametrize("qty", [0, -1, 51])
def test_price_line_quantity_bounds(qty: int) -> None:
    with pytest.raises(ValueError):
        price_line(100, [], qty)


# ------------------------------------------------------------------ text
def test_sanitize_strips_nul_and_controls() -> None:
    assert sanitize_text("no\x00 on\x07ions\x1b[31m") == "no onions[31m"
    assert sanitize_text("line1\nline2\tx\r\n") == "line1 line2 x"
    assert sanitize_text("zero​width‮RTL") == "zerowidthRTL"
    assert sanitize_text("   ") is None
    assert sanitize_text("\x00") is None
    assert sanitize_text(None) is None


def test_sanitize_caps_length() -> None:
    out = sanitize_text("a" * 500)
    assert out is not None and len(out) == 200
    assert sanitize_text("é" * 10) == "é" * 10  # non-ASCII text kept


# ------------------------------------------------------------------ numbering / windows / readiness
def test_business_date_uses_location_timezone() -> None:
    at = datetime(2026, 12, 5, 3, 30, tzinfo=UTC)  # 22:30 on the 4th in New York
    assert business_date(at, "America/New_York").isoformat() == "2026-12-04"
    assert business_date(at, "Asia/Tokyo").isoformat() == "2026-12-05"


def test_order_number_format() -> None:
    assert format_order_number(1) == "0001"
    assert format_order_number(42) == "0042"
    assert format_order_number(12345) == "12345"


def test_cancel_window() -> None:
    t0 = datetime(2026, 1, 1, tzinfo=UTC)
    assert within_cancel_window(t0, t0 + timedelta(seconds=60), 60)
    assert not within_cancel_window(t0, t0 + timedelta(seconds=61), 60)
    assert not within_cancel_window(t0, t0 + timedelta(seconds=1), 0)


def test_ready_when_all_live_items_ready() -> None:
    R, P, C = ItemStatus.READY, ItemStatus.PREPARING, ItemStatus.CANCELLED
    assert ready_when_all_items_ready([R, R])
    assert ready_when_all_items_ready([R, C])
    assert not ready_when_all_items_ready([R, P])
    assert not ready_when_all_items_ready([C, C])
    assert not ready_when_all_items_ready([])
