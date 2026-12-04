"""Task domain: kinds, lifecycle, dedup keys. Pure (no I/O)."""

from __future__ import annotations

import uuid
from enum import StrEnum

from shared_kernel.state_machine import StateMachine


class TaskKind(StrEnum):
    SERVE_ORDER = "SERVE_ORDER"
    ASSIST_TABLE = "ASSIST_TABLE"
    CLEAR_TABLE = "CLEAR_TABLE"
    CLEAN_TABLE = "CLEAN_TABLE"
    OTHER = "OTHER"


class TaskStatus(StrEnum):
    OPEN = "OPEN"  # may already be assigned (reassign) but nobody acknowledged it yet
    ACKNOWLEDGED = "ACKNOWLEDGED"  # claimed by its assignee
    IN_PROGRESS = "IN_PROGRESS"
    COMPLETED = "COMPLETED"
    CANCELLED = "CANCELLED"


S = TaskStatus

# Completion is always an explicit act (a person pressing "complete", or a system fact such as
# order.served). Assignment/claim never implies completion.
TASK_MACHINE: StateMachine[TaskStatus] = StateMachine(
    "tasks.task",
    {
        S.OPEN: {S.OPEN, S.ACKNOWLEDGED, S.IN_PROGRESS, S.COMPLETED, S.CANCELLED},
        S.ACKNOWLEDGED: {S.OPEN, S.IN_PROGRESS, S.COMPLETED, S.CANCELLED},
        S.IN_PROGRESS: {S.OPEN, S.COMPLETED, S.CANCELLED},
        S.COMPLETED: set(),
        S.CANCELLED: set(),
    },
)

OPEN_STATUSES = frozenset({S.OPEN, S.ACKNOWLEDGED, S.IN_PROGRESS})


def is_terminal(status: TaskStatus) -> bool:
    return status in (S.COMPLETED, S.CANCELLED)


# ---- dedup keys (unique per tenant): one task per real-world fact
def serve_key(order_id: uuid.UUID) -> str:
    return f"serve:{order_id}"


def clear_key(table_session_id: uuid.UUID) -> str:
    return f"clear:{table_session_id}"


def clean_key(table_id: uuid.UUID, table_session_id: uuid.UUID | None, event_id: uuid.UUID) -> str:
    return f"clean:{table_session_id}" if table_session_id else f"clean:{table_id}:{event_id}"


def assist_key(event_id: uuid.UUID) -> str:
    return f"assist:{event_id}"


def table_available_marker(table_id: uuid.UUID) -> str:
    return f"table_available:{table_id}"
