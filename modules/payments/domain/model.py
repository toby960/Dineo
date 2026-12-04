"""Payments domain: statuses, lifecycle and pure policies (no DB, no network)."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from enum import StrEnum

from shared_kernel.errors import Conflict, ValidationFailed
from shared_kernel.state_machine import StateMachine


class PaymentStatus(StrEnum):
    PENDING = "PENDING"
    SUCCEEDED = "SUCCEEDED"
    FAILED = "FAILED"
    EXCEPTION = "EXCEPTION"  # provider data disagrees with ours; needs human review
    PARTIALLY_REFUNDED = "PARTIALLY_REFUNDED"
    REFUNDED = "REFUNDED"


class RefundStatus(StrEnum):
    PENDING = "PENDING"
    SUCCEEDED = "SUCCEEDED"
    FAILED = "FAILED"


class PaymentMethod(StrEnum):
    CARD = "card"
    CASH = "cash"
    EXTERNAL_TERMINAL = "external_terminal"
    OTHER = "other"


class FailureReason(StrEnum):
    PROVIDER_UNAVAILABLE = "PROVIDER_UNAVAILABLE"
    DECLINED = "DECLINED"


MANUAL_PROVIDER = "manual"

S = PaymentStatus
PAYMENT_LIFECYCLE: StateMachine[PaymentStatus] = StateMachine(
    "payment",
    {
        S.PENDING: {S.SUCCEEDED, S.FAILED, S.EXCEPTION},
        # A late, verified success after a decline means money WAS captured: the truth wins.
        S.FAILED: {S.SUCCEEDED, S.EXCEPTION},
        S.SUCCEEDED: {S.PARTIALLY_REFUNDED, S.REFUNDED},
        S.PARTIALLY_REFUNDED: {S.PARTIALLY_REFUNDED, S.REFUNDED},
    },
)

R = RefundStatus
REFUND_LIFECYCLE: StateMachine[RefundStatus] = StateMachine("refund", {R.PENDING: {R.SUCCEEDED, R.FAILED}})

REFUNDABLE_STATUSES = frozenset({S.SUCCEEDED, S.PARTIALLY_REFUNDED})
# Statuses whose money counts as "collected" toward the bill (before billing has applied it).
COLLECTED_STATUSES = frozenset({S.SUCCEEDED, S.PARTIALLY_REFUNDED, S.REFUNDED})
NON_PAYABLE_BILL_STATUSES = frozenset({"SETTLED", "VOID"})


@dataclass(frozen=True)
class BillSnapshot:
    """The parts of billing's PayableBill the payment policy needs."""

    status: str
    currency: str
    total_minor: int
    balance_due_minor: int
    allow_tips: bool


def payable_amount(bill: BillSnapshot, *, in_flight_minor: int, collected_not_applied_minor: int) -> int:
    """Max amount that may be applied to the bill right now.

    `in_flight_minor`: our live PENDING payments (billing does not know them yet).
    `collected_not_applied_minor`: our successful payments for this bill; used for the
    conservative bound total - collected - in_flight so a lagging billing consumer can never
    let the bill be over-collected.
    """
    by_balance = bill.balance_due_minor - in_flight_minor
    by_total = bill.total_minor - collected_not_applied_minor - in_flight_minor
    return max(0, min(by_balance, by_total))


def validate_payment_request(
    bill: BillSnapshot,
    *,
    amount_minor: int,
    tip_minor: int,
    available_minor: int,
) -> None:
    if bill.status in NON_PAYABLE_BILL_STATUSES:
        raise Conflict(f"Bill is {bill.status} and cannot be paid", code="BILL_NOT_PAYABLE")
    if amount_minor <= 0:
        raise ValidationFailed("amount_minor must be positive", code="INVALID_AMOUNT")
    if tip_minor < 0:
        raise ValidationFailed("tip_minor must not be negative", code="INVALID_TIP")
    if tip_minor > 0 and not bill.allow_tips:
        raise ValidationFailed("Tips are not enabled for this bill", code="TIPS_NOT_ALLOWED")
    if tip_minor > amount_minor:
        raise ValidationFailed("tip_minor must not exceed amount_minor", code="INVALID_TIP")
    if amount_minor > available_minor:
        raise Conflict(
            "Amount exceeds the bill balance still payable",
            code="AMOUNT_EXCEEDS_BALANCE",
            details=[{"available_minor": available_minor, "requested_minor": amount_minor}],
        )


def charged_total(amount_minor: int, tip_minor: int) -> int:
    """What the customer is charged at the provider: bill portion + tip."""
    return amount_minor + tip_minor


def provider_amount_matches(
    *, expected_minor: int, expected_currency: str, reported_minor: int | None, reported_currency: str | None
) -> bool:
    return reported_minor == expected_minor and (reported_currency or "").upper() == expected_currency.upper()


def refundable_minor(
    *, amount_minor: int, tip_minor: int, refunds: Iterable[tuple[RefundStatus, int]]
) -> int:
    """Charged total minus succeeded AND pending refunds (pending ones are reserved)."""
    reserved = sum(a for st, a in refunds if st in (RefundStatus.SUCCEEDED, RefundStatus.PENDING))
    return max(0, charged_total(amount_minor, tip_minor) - reserved)


def validate_refund(status: PaymentStatus, *, requested_minor: int, refundable: int) -> None:
    if status not in REFUNDABLE_STATUSES:
        raise Conflict(f"Payment in status {status} cannot be refunded", code="PAYMENT_NOT_REFUNDABLE")
    if requested_minor <= 0:
        raise ValidationFailed("amount_minor must be positive", code="INVALID_AMOUNT")
    if requested_minor > refundable:
        raise Conflict(
            "Refund exceeds the refundable amount",
            code="REFUND_EXCEEDS_REFUNDABLE",
            details=[{"refundable_minor": refundable, "requested_minor": requested_minor}],
        )


def status_after_refunds(*, amount_minor: int, tip_minor: int, refunded_minor: int) -> PaymentStatus:
    if refunded_minor <= 0:
        return PaymentStatus.SUCCEEDED
    if refunded_minor >= charged_total(amount_minor, tip_minor):
        return PaymentStatus.REFUNDED
    return PaymentStatus.PARTIALLY_REFUNDED
