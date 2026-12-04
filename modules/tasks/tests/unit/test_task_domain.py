from __future__ import annotations

import uuid

import pytest

from modules.tasks.domain.model import (
    OPEN_STATUSES,
    TASK_MACHINE,
    TaskStatus,
    clean_key,
    clear_key,
    is_terminal,
    serve_key,
)
from shared_kernel.errors import InvalidStateTransition

S = TaskStatus


@pytest.mark.parametrize(
    ("current", "target", "ok"),
    [
        (S.OPEN, S.ACKNOWLEDGED, True),
        (S.OPEN, S.IN_PROGRESS, True),
        (S.ACKNOWLEDGED, S.IN_PROGRESS, True),
        (S.IN_PROGRESS, S.COMPLETED, True),
        (S.ACKNOWLEDGED, S.OPEN, True),  # release
        (S.IN_PROGRESS, S.OPEN, True),  # release / reassign
        (S.OPEN, S.CANCELLED, True),
        (S.COMPLETED, S.OPEN, False),
        (S.COMPLETED, S.CANCELLED, False),
        (S.CANCELLED, S.COMPLETED, False),
        (S.IN_PROGRESS, S.ACKNOWLEDGED, False),
    ],
)
def test_task_machine(current: TaskStatus, target: TaskStatus, ok: bool) -> None:
    assert TASK_MACHINE.can(current, target) is ok


def test_terminal_states() -> None:
    assert is_terminal(S.COMPLETED) and is_terminal(S.CANCELLED)
    assert all(not is_terminal(s) for s in OPEN_STATUSES)
    with pytest.raises(InvalidStateTransition):
        TASK_MACHINE.check(S.COMPLETED, S.IN_PROGRESS)


def test_dedup_keys_are_stable() -> None:
    order, session, table, ev = (uuid.uuid4() for _ in range(4))
    assert serve_key(order) == serve_key(order) == f"serve:{order}"
    assert clear_key(session) == f"clear:{session}"
    assert clean_key(table, session, ev) == f"clean:{session}"
    assert clean_key(table, None, ev) == f"clean:{table}:{ev}"
