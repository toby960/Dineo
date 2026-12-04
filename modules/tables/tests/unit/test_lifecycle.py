from __future__ import annotations

import itertools

import pytest

from modules.tables.domain.lifecycle import (
    JOINABLE,
    OCCUPIED,
    ORDERABLE,
    TABLE_LIFECYCLE,
    TableStatus,
    is_self_transition,
)
from shared_kernel.errors import InvalidStateTransition

S = TableStatus

HAPPY_PATH = [
    S.AVAILABLE,
    S.SESSION_OPEN,
    S.ORDERING,
    S.ACTIVE_DINING,
    S.PAYMENT_PENDING,
    S.PAID_AWAITING_CLEARANCE,
    S.VACATED,
    S.CLEANING,
    S.AVAILABLE,
]


def test_happy_path_is_allowed() -> None:
    for current, target in itertools.pairwise(HAPPY_PATH):
        TABLE_LIFECYCLE.check(current, target)


@pytest.mark.parametrize(
    ("current", "target"),
    [
        (S.PAYMENT_PENDING, S.AVAILABLE),
        (S.PAID_AWAITING_CLEARANCE, S.AVAILABLE),  # payment never frees a table
        (S.PAID_AWAITING_CLEARANCE, S.CLEANING),
        (S.AVAILABLE, S.ORDERING),
        (S.AVAILABLE, S.VACATED),
        (S.ACTIVE_DINING, S.ORDERING),
        (S.CLEANING, S.SESSION_OPEN),
        (S.OUT_OF_SERVICE, S.SESSION_OPEN),
        (S.OUT_OF_SERVICE, S.OUT_OF_SERVICE),
        (S.SESSION_OPEN, S.SESSION_OPEN),
    ],
)
def test_invalid_transitions_raise(current: TableStatus, target: TableStatus) -> None:
    assert not TABLE_LIFECYCLE.can(current, target)
    with pytest.raises(InvalidStateTransition):
        TABLE_LIFECYCLE.check(current, target)


def test_payment_completed_only_leads_to_vacated_or_out_of_service() -> None:
    assert TABLE_LIFECYCLE.allowed_from(S.PAID_AWAITING_CLEARANCE) == {S.VACATED, S.OUT_OF_SERVICE}


def test_vacate_from_every_occupied_state() -> None:
    for state in OCCUPIED:
        assert TABLE_LIFECYCLE.can(state, S.VACATED), state


def test_out_of_service_from_any_other_state_and_back() -> None:
    for state in TableStatus:
        assert TABLE_LIFECYCLE.can(state, S.OUT_OF_SERVICE) == (state is not S.OUT_OF_SERVICE)
    assert TABLE_LIFECYCLE.allowed_from(S.OUT_OF_SERVICE) == {S.AVAILABLE}


def test_self_transitions_only_for_ordering_and_dining() -> None:
    selfs = {s for s in TableStatus if is_self_transition(s, s)}
    assert selfs == {S.ORDERING, S.ACTIVE_DINING}


def test_cleaning_task_may_skip_start() -> None:
    assert TABLE_LIFECYCLE.can(S.VACATED, S.AVAILABLE)


def test_payment_exception_is_reserved() -> None:
    inbound = {s for s in TableStatus if TABLE_LIFECYCLE.can(s, S.PAYMENT_EXCEPTION)}
    assert inbound == set()


def test_state_sets() -> None:
    assert {S.SESSION_OPEN, S.ORDERING, S.ACTIVE_DINING} == ORDERABLE
    assert ORDERABLE < JOINABLE
    assert S.PAID_AWAITING_CLEARANCE not in JOINABLE
