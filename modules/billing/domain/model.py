"""Bill aggregate rules (pure)."""

from __future__ import annotations

from enum import StrEnum

from shared_kernel.state_machine import StateMachine

MAX_SPLIT_PARTS = 20
MIN_SPLIT_PARTS = 2


class BillStatus(StrEnum):
    OPEN = "OPEN"
    PARTIALLY_PAID = "PARTIALLY_PAID"
    SETTLED = "SETTLED"
    VOID = "VOID"  # reserved: no void workflow in R1


B = BillStatus

BILL_LIFECYCLE: StateMachine[BillStatus] = StateMachine(
    "bill",
    {
        B.OPEN: {B.PARTIALLY_PAID, B.SETTLED, B.VOID},
        # a recalculation (item cancelled) can bring paid ≥ total
        B.PARTIALLY_PAID: {B.SETTLED},
    },
)

ACTIVE: frozenset[BillStatus] = frozenset({B.OPEN, B.PARTIALLY_PAID})


def balance_due(total_minor: int, paid_minor: int) -> int:
    """Refunds do NOT increase the balance (they are recorded separately)."""
    return max(total_minor - paid_minor, 0)


def overpaid(total_minor: int, paid_minor: int) -> int:
    return max(paid_minor - total_minor, 0)


def status_for(total_minor: int, paid_minor: int, has_lines: bool) -> BillStatus:
    """Target status of an active bill given its money. A bill with lines whose total is
    fully covered is SETTLED (incl. a 100% discount / zero-priced items)."""
    if has_lines and paid_minor >= total_minor:
        return B.SETTLED
    if paid_minor > 0:
        return B.PARTIALLY_PAID
    return B.OPEN
