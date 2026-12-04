from __future__ import annotations

import uuid

import pytest

from modules.payments.domain.model import (
    PAYMENT_LIFECYCLE,
    REFUND_LIFECYCLE,
    BillSnapshot,
    PaymentStatus,
    RefundStatus,
    payable_amount,
    provider_amount_matches,
    refundable_minor,
    status_after_refunds,
    validate_payment_request,
    validate_refund,
)
from modules.payments.domain.reconciliation import InternalRecord, ProviderRecord, reconcile
from shared_kernel.errors import Conflict, InvalidStateTransition, ValidationFailed

S = PaymentStatus


def bill(**kw: object) -> BillSnapshot:
    base: dict[str, object] = {
        "status": "OPEN",
        "currency": "USD",
        "total_minor": 5000,
        "balance_due_minor": 5000,
        "allow_tips": True,
    }
    base.update(kw)
    return BillSnapshot(**base)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("src", "dst", "ok"),
    [
        (S.PENDING, S.SUCCEEDED, True),
        (S.PENDING, S.FAILED, True),
        (S.PENDING, S.EXCEPTION, True),
        (S.FAILED, S.SUCCEEDED, True),
        (S.SUCCEEDED, S.PARTIALLY_REFUNDED, True),
        (S.SUCCEEDED, S.REFUNDED, True),
        (S.PARTIALLY_REFUNDED, S.PARTIALLY_REFUNDED, True),
        (S.PARTIALLY_REFUNDED, S.REFUNDED, True),
        (S.SUCCEEDED, S.FAILED, False),
        (S.SUCCEEDED, S.PENDING, False),
        (S.REFUNDED, S.SUCCEEDED, False),
        (S.EXCEPTION, S.SUCCEEDED, False),
        (S.PENDING, S.REFUNDED, False),
    ],
)
def test_payment_lifecycle(src: S, dst: S, ok: bool) -> None:
    assert PAYMENT_LIFECYCLE.can(src, dst) is ok
    if not ok:
        with pytest.raises(InvalidStateTransition):
            PAYMENT_LIFECYCLE.check(src, dst)


def test_refund_lifecycle_is_terminal() -> None:
    assert REFUND_LIFECYCLE.can(RefundStatus.PENDING, RefundStatus.SUCCEEDED)
    assert not REFUND_LIFECYCLE.can(RefundStatus.FAILED, RefundStatus.SUCCEEDED)
    assert not REFUND_LIFECYCLE.can(RefundStatus.SUCCEEDED, RefundStatus.FAILED)


def test_payable_amount_takes_the_conservative_bound() -> None:
    b = bill(total_minor=5000, balance_due_minor=5000)
    assert payable_amount(b, in_flight_minor=0, collected_not_applied_minor=0) == 5000
    assert payable_amount(b, in_flight_minor=2000, collected_not_applied_minor=0) == 3000
    # billing has not applied a 1000 success yet: total bound protects against over-collection
    assert payable_amount(b, in_flight_minor=0, collected_not_applied_minor=1000) == 4000
    # billing already applied it (balance 4000) - no double subtraction beyond the min
    applied = bill(total_minor=5000, balance_due_minor=4000)
    assert payable_amount(applied, in_flight_minor=0, collected_not_applied_minor=1000) == 4000
    assert payable_amount(b, in_flight_minor=9000, collected_not_applied_minor=0) == 0


@pytest.mark.parametrize(
    ("kw", "amount", "tip", "available", "error", "code"),
    [
        ({}, 5001, 0, 5000, Conflict, "AMOUNT_EXCEEDS_BALANCE"),
        ({}, 0, 0, 5000, ValidationFailed, "INVALID_AMOUNT"),
        ({}, -1, 0, 5000, ValidationFailed, "INVALID_AMOUNT"),
        ({}, 100, -1, 5000, ValidationFailed, "INVALID_TIP"),
        ({}, 100, 101, 5000, ValidationFailed, "INVALID_TIP"),
        ({"allow_tips": False}, 100, 1, 5000, ValidationFailed, "TIPS_NOT_ALLOWED"),
        ({"status": "SETTLED"}, 100, 0, 5000, Conflict, "BILL_NOT_PAYABLE"),
        ({"status": "VOID"}, 100, 0, 5000, Conflict, "BILL_NOT_PAYABLE"),
    ],
)
def test_validate_payment_request_rejects(
    kw: dict[str, object], amount: int, tip: int, available: int, error: type[Exception], code: str
) -> None:
    with pytest.raises(error) as exc:
        validate_payment_request(bill(**kw), amount_minor=amount, tip_minor=tip, available_minor=available)
    assert exc.value.code == code  # type: ignore[attr-defined]


def test_validate_payment_request_accepts_boundaries() -> None:
    validate_payment_request(bill(), amount_minor=5000, tip_minor=5000, available_minor=5000)
    validate_payment_request(bill(status="PARTIALLY_PAID"), amount_minor=1, tip_minor=0, available_minor=1)


def test_provider_amount_matching() -> None:
    assert provider_amount_matches(
        expected_minor=100, expected_currency="USD", reported_minor=100, reported_currency="usd"
    )
    assert not provider_amount_matches(
        expected_minor=100, expected_currency="USD", reported_minor=99, reported_currency="USD"
    )
    assert not provider_amount_matches(
        expected_minor=100, expected_currency="USD", reported_minor=100, reported_currency="EUR"
    )
    assert not provider_amount_matches(
        expected_minor=100, expected_currency="USD", reported_minor=None, reported_currency=None
    )


def test_refund_limits() -> None:
    R = RefundStatus
    refunds = [(R.SUCCEEDED, 1000), (R.PENDING, 500), (R.FAILED, 9999)]
    assert refundable_minor(amount_minor=4000, tip_minor=400, refunds=refunds) == 2900
    validate_refund(S.SUCCEEDED, requested_minor=2900, refundable=2900)
    with pytest.raises(Conflict) as exc:
        validate_refund(S.SUCCEEDED, requested_minor=2901, refundable=2900)
    assert exc.value.code == "REFUND_EXCEEDS_REFUNDABLE"
    for status in (S.PENDING, S.FAILED, S.EXCEPTION, S.REFUNDED):
        with pytest.raises(Conflict):
            validate_refund(status, requested_minor=1, refundable=100)
    with pytest.raises(ValidationFailed):
        validate_refund(S.SUCCEEDED, requested_minor=0, refundable=100)


def test_status_after_refunds() -> None:
    assert status_after_refunds(amount_minor=1000, tip_minor=100, refunded_minor=0) == S.SUCCEEDED
    assert status_after_refunds(amount_minor=1000, tip_minor=100, refunded_minor=1099) == S.PARTIALLY_REFUNDED
    assert status_after_refunds(amount_minor=1000, tip_minor=100, refunded_minor=1100) == S.REFUNDED


def test_reconcile_classifies_mismatches() -> None:
    ids = [uuid.uuid4() for _ in range(6)]
    provider = [
        ProviderRecord("ok", "approved", 1000, "USD", 0),
        ProviderRecord("lost_webhook", "approved", 1000, "USD", 0),
        ProviderRecord("amount", "approved", 999, "USD", 0),
        ProviderRecord("refund", "approved", 1000, "USD", 500),
        ProviderRecord("orphan", "approved", 42, "USD", 0),
        ProviderRecord("orphan_open", "open", 42, "USD", 0),
        ProviderRecord("stale", "expired", 1000, "USD", 0),
    ]
    internal = [
        InternalRecord(ids[0], "ok", S.SUCCEEDED, 1000, "USD", 0),
        InternalRecord(ids[1], "lost_webhook", S.PENDING, 1000, "USD", 0),
        InternalRecord(ids[2], "amount", S.SUCCEEDED, 1000, "USD", 0),
        InternalRecord(ids[3], "refund", S.SUCCEEDED, 1000, "USD", 0),
        InternalRecord(ids[4], "ghost", S.SUCCEEDED, 1000, "USD", 0),
        InternalRecord(ids[5], "stale", S.PENDING, 1000, "USD", 0),
        InternalRecord(uuid.uuid4(), None, S.FAILED, 1000, "USD", 0),
    ]
    got = {(m.kind, m.provider_reference) for m in reconcile(provider, internal)}
    assert got == {
        ("STATUS_MISMATCH", "lost_webhook"),
        ("AMOUNT_MISMATCH", "amount"),
        ("REFUND_MISMATCH", "refund"),
        ("MISSING_AT_PROVIDER", "ghost"),
        ("MISSING_INTERNALLY", "orphan"),
        ("STALE_PENDING", "stale"),
    }


def test_reconcile_flags_exceptions() -> None:
    pid = uuid.uuid4()
    out = reconcile(
        [ProviderRecord("x", "approved", 1, "USD", 0)], [InternalRecord(pid, "x", S.EXCEPTION, 1, "USD", 0)]
    )
    assert [(m.kind, m.payment_id) for m in out] == [("UNRESOLVED_EXCEPTION", pid)]
