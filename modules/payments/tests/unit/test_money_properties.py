"""Property-style checks of payment money policies (seeded loops, no extra deps)."""

from __future__ import annotations

import random

import pytest

from modules.payments.domain.model import (
    BillSnapshot,
    PaymentStatus,
    RefundStatus,
    charged_total,
    payable_amount,
    refundable_minor,
    status_after_refunds,
    validate_payment_request,
    validate_refund,
    validate_split_policy,
)
from shared_kernel.errors import AppError

SEEDS = range(300)


@pytest.mark.parametrize("seed", SEEDS)
def test_payments_never_collect_more_than_the_total(seed: int) -> None:
    """Random interleavings of payment attempts, approvals and declines against one bill:
    collected money never exceeds the bill total and payable is never negative."""
    rng = random.Random(seed)
    total = rng.randint(1, 100_000)
    applied = 0  # what billing has applied (lags behind)
    collected = 0  # our SUCCEEDED payments
    pending: list[int] = []
    for _ in range(rng.randint(1, 25)):
        bill = BillSnapshot(
            status="SETTLED" if applied >= total else ("PARTIALLY_PAID" if applied else "OPEN"),
            currency="USD",
            total_minor=total,
            balance_due_minor=max(total - applied, 0),
            allow_tips=True,
        )
        available = payable_amount(bill, in_flight_minor=sum(pending), collected_not_applied_minor=collected)
        assert 0 <= available <= bill.balance_due_minor
        action = rng.random()
        if action < 0.5:
            amount = rng.choice([1, available, available + 1, rng.randint(1, total)])
            try:
                validate_payment_request(bill, amount_minor=amount, tip_minor=0, available_minor=available)
            except AppError:
                assert amount > available or amount <= 0 or bill.status == "SETTLED"
            else:
                assert 0 < amount <= available
                pending.append(amount)
        elif pending and action < 0.8:
            collected += pending.pop(rng.randrange(len(pending)))  # approved
        elif pending:
            pending.pop(rng.randrange(len(pending)))  # declined / expired
        if rng.random() < 0.5:
            applied = collected  # billing catches up
        assert collected + sum(pending) <= total


@pytest.mark.parametrize("seed", SEEDS)
def test_refunds_never_exceed_the_charged_total(seed: int) -> None:
    rng = random.Random(seed)
    amount, tip = rng.randint(1, 50_000), rng.randint(0, 5_000)
    charged = charged_total(amount, tip)
    refunds: list[tuple[RefundStatus, int]] = []
    status = PaymentStatus.SUCCEEDED
    for _ in range(rng.randint(1, 20)):
        refundable = refundable_minor(amount_minor=amount, tip_minor=tip, refunds=refunds)
        assert 0 <= refundable <= charged
        req = rng.choice([1, refundable, refundable + 1, rng.randint(1, charged)])
        try:
            validate_refund(status, requested_minor=req, refundable=refundable)
        except AppError:
            assert (
                req <= 0
                or req > refundable
                or status
                not in (
                    PaymentStatus.SUCCEEDED,
                    PaymentStatus.PARTIALLY_REFUNDED,
                )
            )
            continue
        outcome = rng.choice([RefundStatus.SUCCEEDED, RefundStatus.PENDING, RefundStatus.FAILED])
        refunds.append((outcome, req))
        done = sum(a for s, a in refunds if s is RefundStatus.SUCCEEDED)
        status = status_after_refunds(amount_minor=amount, tip_minor=tip, refunded_minor=done)
        reserved = sum(a for s, a in refunds if s is not RefundStatus.FAILED)
        assert reserved <= charged
        assert (status is PaymentStatus.REFUNDED) == (done >= charged)


@pytest.mark.parametrize("seed", range(100))
def test_split_policy(seed: int) -> None:
    rng = random.Random(seed)
    due = rng.randint(1, 10_000)
    amount = rng.randint(1, 10_000)
    validate_split_policy("equal_and_amount", amount_minor=amount, balance_due_minor=due)
    validate_split_policy("disabled", amount_minor=due, balance_due_minor=due)
    if amount != due:
        with pytest.raises(AppError):
            validate_split_policy("disabled", amount_minor=amount, balance_due_minor=due)
