"""Table lifecycle (CLAUDE.md §7.4). Pure domain rules, no I/O.

AVAILABLE -> SESSION_OPEN -> ORDERING -> ACTIVE_DINING -> PAYMENT_PENDING
  -> PAID_AWAITING_CLEARANCE -> VACATED -> CLEANING -> AVAILABLE

* Any non-OUT_OF_SERVICE state may go OUT_OF_SERVICE (the service additionally requires
  that the table has no open session) and OUT_OF_SERVICE returns to AVAILABLE.
* Staff may vacate from any occupied state (this closes the session).
* ORDERING / ACTIVE_DINING may re-enter themselves (further orders / servings).
* VACATED -> AVAILABLE is allowed for a completed cleaning task that skipped "start".
* PAYMENT_EXCEPTION is reserved (no inbound transition in R1).
* Payment success NEVER makes a table AVAILABLE: PAID_AWAITING_CLEARANCE only leads to VACATED.
"""

from __future__ import annotations

from enum import StrEnum

from shared_kernel.state_machine import StateMachine


class TableStatus(StrEnum):
    AVAILABLE = "AVAILABLE"
    SESSION_OPEN = "SESSION_OPEN"
    ORDERING = "ORDERING"
    ACTIVE_DINING = "ACTIVE_DINING"
    PAYMENT_PENDING = "PAYMENT_PENDING"
    PAID_AWAITING_CLEARANCE = "PAID_AWAITING_CLEARANCE"
    VACATED = "VACATED"
    CLEANING = "CLEANING"
    OUT_OF_SERVICE = "OUT_OF_SERVICE"
    PAYMENT_EXCEPTION = "PAYMENT_EXCEPTION"


class SessionStatus(StrEnum):
    OPEN = "OPEN"
    CLOSED = "CLOSED"


S = TableStatus

OCCUPIED: frozenset[TableStatus] = frozenset(
    {
        S.SESSION_OPEN,
        S.ORDERING,
        S.ACTIVE_DINING,
        S.PAYMENT_PENDING,
        S.PAID_AWAITING_CLEARANCE,
        S.PAYMENT_EXCEPTION,
    }
)
# A customer can submit orders only in these states.
ORDERABLE: frozenset[TableStatus] = frozenset({S.SESSION_OPEN, S.ORDERING, S.ACTIVE_DINING})
# A new device may join the open session in these states (e.g. a second diner paying).
JOINABLE: frozenset[TableStatus] = frozenset({*ORDERABLE, S.PAYMENT_PENDING})

_base: dict[TableStatus, set[TableStatus]] = {
    S.AVAILABLE: {S.SESSION_OPEN},
    S.SESSION_OPEN: {S.ORDERING, S.PAYMENT_PENDING},
    S.ORDERING: {S.ORDERING, S.ACTIVE_DINING, S.PAYMENT_PENDING},
    S.ACTIVE_DINING: {S.ACTIVE_DINING, S.PAYMENT_PENDING},
    S.PAYMENT_PENDING: {S.PAID_AWAITING_CLEARANCE},
    S.PAID_AWAITING_CLEARANCE: set(),
    S.VACATED: {S.CLEANING, S.AVAILABLE},
    S.CLEANING: {S.AVAILABLE},
    S.OUT_OF_SERVICE: {S.AVAILABLE},
    S.PAYMENT_EXCEPTION: {S.PAID_AWAITING_CLEARANCE},
}
for _occupied in OCCUPIED:
    _base[_occupied].add(S.VACATED)
for _state in TableStatus:
    if _state is not S.OUT_OF_SERVICE:
        _base[_state].add(S.OUT_OF_SERVICE)

TABLE_LIFECYCLE: StateMachine[TableStatus] = StateMachine("table", _base)


def is_self_transition(current: TableStatus, target: TableStatus) -> bool:
    return current == target and TABLE_LIFECYCLE.can(current, target)
