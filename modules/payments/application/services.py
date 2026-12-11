"""Payments application services. Callers own the transaction (one per request)."""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from contracts.events import (
    PaymentFailedV1,
    PaymentInitiatedV1,
    PaymentRefundedV1,
    PaymentSucceededV1,
)
from modules.billing import public as billing_public
from modules.payments.application.ports import (
    CheckoutRequest,
    ProviderError,
    ProviderEvent,
    WebhookVerificationError,
)
from modules.payments.domain import reconciliation as recon
from modules.payments.domain.model import (
    COLLECTED_STATUSES,
    MANUAL_PROVIDER,
    PAYMENT_LIFECYCLE,
    REFUND_LIFECYCLE,
    BillSnapshot,
    FailureReason,
    PaymentMethod,
    PaymentStatus,
    RefundStatus,
    charged_total,
    payable_amount,
    provider_amount_matches,
    refundable_minor,
    status_after_refunds,
    validate_payment_request,
    validate_refund,
    validate_split_policy,
)
from modules.payments.infrastructure.adapters.registry import (
    available_providers,
    default_online_provider,
    get_gateway,
)
from modules.payments.infrastructure.models import (
    PaymentModel,
    ReconciliationRunModel,
    RefundModel,
    WebhookEventModel,
)
from modules.restaurants import public as restaurants_public
from shared_kernel.audit import record_audit
from shared_kernel.clock import utcnow
from shared_kernel.errors import AppError, NotFound, ProviderUnavailable
from shared_kernel.events import Actor, emit
from shared_kernel.logging import get_logger

log = get_logger("smartserve.payments")

# A PENDING online payment reserves its amount against the bill for this long, so two devices
# cannot both start paying the full balance. After that it no longer blocks new attempts.
# The effective hold is never shorter than any provider's checkout lifetime (+ clock skew):
# a checkout that can still be approved must keep its reservation, or the bill is paid twice.
PENDING_HOLD = timedelta(minutes=15)
CHECKOUT_SKEW = timedelta(minutes=5)
# A PENDING payment with no provider reference is an initiation in progress (step 2 of
# create_online_payment). Longer than any gateway timeout; after it the initiation is abandoned.
INITIATION_GRACE = timedelta(minutes=2)


def pending_hold() -> timedelta:
    hold = PENDING_HOLD
    for name in available_providers():
        gateway = get_gateway(name)
        if gateway is not None:
            hold = max(hold, gateway.checkout_ttl + CHECKOUT_SKEW)
    return hold


class WebhookRejected(AppError):
    status_code = 400
    code = "WEBHOOK_SIGNATURE_INVALID"


@dataclass(frozen=True)
class PayerContext:
    tenant_id: uuid.UUID
    location_id: uuid.UUID
    actor: Actor
    table_session_id: uuid.UUID | None = None  # set for customers: bill must be theirs


@dataclass(frozen=True)
class CreatedPayment:
    payment: PaymentModel
    redirect_url: str | None


@dataclass(frozen=True)
class WebhookResult:
    outcome: str
    duplicate: bool
    payment_id: uuid.UUID | None


# ------------------------------------------------------------------ helpers
def _bill_snapshot(bill: billing_public.PayableBill) -> BillSnapshot:
    return BillSnapshot(
        status=bill.status,
        currency=bill.currency,
        total_minor=bill.total_minor,
        balance_due_minor=bill.balance_due_minor,
        allow_tips=bill.allow_tips,
    )


def _lock_bill(db: Session, bill_id: uuid.UUID) -> None:
    """Serialize payment creation per bill (transaction-scoped advisory lock)."""
    db.execute(select(func.pg_advisory_xact_lock(func.hashtextextended(f"payments.bill:{bill_id}", 0))))


def _expire_stale_initiations(db: Session, tenant_id: uuid.UUID, bill_id: uuid.UUID) -> None:
    """A PENDING payment that never got a provider reference (crash/timeout between the commit
    of step 1 and step 3 of initiation) is FAILED once INITIATION_GRACE has passed. The guest
    never received a checkout URL. If the provider did create a checkout and it is approved
    anyway, its webhook still matches (merchant reference) and FAILED -> SUCCEEDED credits it."""
    stale = db.execute(
        select(PaymentModel)
        .where(
            PaymentModel.tenant_id == tenant_id,
            PaymentModel.bill_id == bill_id,
            PaymentModel.status == PaymentStatus.PENDING,
            PaymentModel.provider_reference.is_(None),
            PaymentModel.created_at <= utcnow() - INITIATION_GRACE,
        )
        .with_for_update(skip_locked=True)
    ).scalars()
    for p in stale:
        log.warning("payment initiation abandoned", extra={"ctx": {"payment_id": str(p.id)}})
        _mark_failed(db, p, FailureReason.INITIATION_ABANDONED, Actor.system("payments.expiry"))


def _available_for_bill(db: Session, tenant_id: uuid.UUID, bill: billing_public.PayableBill) -> int:
    _expire_stale_initiations(db, tenant_id, bill.bill_id)
    now = utcnow()
    in_flight = db.execute(
        select(func.coalesce(func.sum(PaymentModel.amount_minor), 0)).where(
            PaymentModel.tenant_id == tenant_id,
            PaymentModel.bill_id == bill.bill_id,
            PaymentModel.status == PaymentStatus.PENDING,
            PaymentModel.created_at > now - pending_hold(),
        )
    ).scalar_one()
    collected = db.execute(
        select(func.coalesce(func.sum(PaymentModel.amount_minor), 0)).where(
            PaymentModel.tenant_id == tenant_id,
            PaymentModel.bill_id == bill.bill_id,
            PaymentModel.status.in_([s.value for s in COLLECTED_STATUSES]),
        )
    ).scalar_one()
    return payable_amount(
        _bill_snapshot(bill), in_flight_minor=int(in_flight), collected_not_applied_minor=int(collected)
    )


def _load_bill_for(db: Session, payer: PayerContext, bill_id: uuid.UUID) -> billing_public.PayableBill:
    bill = billing_public.get_payable_bill(db, payer.tenant_id, bill_id)
    if bill.tenant_id != payer.tenant_id or bill.location_id != payer.location_id:
        raise NotFound("Bill not found")
    if payer.table_session_id is not None and bill.table_session_id != payer.table_session_id:
        raise NotFound("Bill not found")
    return bill


def _transition(p: PaymentModel, target: PaymentStatus) -> None:
    PAYMENT_LIFECYCLE.check(PaymentStatus(p.status), target)
    p.status = target
    p.version += 1


def _emit_initiated(db: Session, p: PaymentModel, actor: Actor) -> None:
    emit(
        db,
        "payment.initiated.v1",
        tenant_id=p.tenant_id,
        location_id=p.location_id,
        aggregate_id=p.id,
        aggregate_version=p.version,
        actor=actor,
        payload=PaymentInitiatedV1(
            payment_id=p.id,
            bill_id=p.bill_id,
            table_session_id=p.table_session_id,
            amount_minor=p.amount_minor,
            tip_minor=p.tip_minor,
            currency=p.currency,
            provider=p.provider,
        ),
    )


def _emit_succeeded(db: Session, p: PaymentModel, actor: Actor) -> None:
    emit(
        db,
        "payment.succeeded.v1",
        tenant_id=p.tenant_id,
        location_id=p.location_id,
        aggregate_id=p.id,
        aggregate_version=p.version,
        actor=actor,
        payload=PaymentSucceededV1(
            payment_id=p.id,
            bill_id=p.bill_id,
            table_session_id=p.table_session_id,
            amount_minor=p.amount_minor,
            tip_minor=p.tip_minor,
            currency=p.currency,
            provider=p.provider,
            provider_reference=p.provider_reference or "",
            method=PaymentMethod(p.method).value,
        ),
    )


def _emit_failed(db: Session, p: PaymentModel, actor: Actor) -> None:
    emit(
        db,
        "payment.failed.v1",
        tenant_id=p.tenant_id,
        location_id=p.location_id,
        aggregate_id=p.id,
        aggregate_version=p.version,
        actor=actor,
        payload=PaymentFailedV1(
            payment_id=p.id,
            bill_id=p.bill_id,
            table_session_id=p.table_session_id,
            reason=p.failure_reason or "UNKNOWN",
        ),
    )


def _emit_refunded(db: Session, p: PaymentModel, r: RefundModel, actor: Actor) -> None:
    emit(
        db,
        "payment.refunded.v1",
        tenant_id=p.tenant_id,
        location_id=p.location_id,
        aggregate_id=p.id,
        aggregate_version=p.version,
        actor=actor,
        payload=PaymentRefundedV1(
            payment_id=p.id,
            refund_id=r.id,
            bill_id=p.bill_id,
            table_session_id=p.table_session_id,
            amount_minor=r.amount_minor,
            currency=p.currency,
        ),
    )


def _mark_succeeded(db: Session, p: PaymentModel, actor: Actor) -> None:
    _transition(p, PaymentStatus.SUCCEEDED)
    p.failure_reason = None
    p.succeeded_at = utcnow()
    _emit_succeeded(db, p, actor)


def _mark_failed(db: Session, p: PaymentModel, reason: FailureReason, actor: Actor) -> None:
    _transition(p, PaymentStatus.FAILED)
    p.failure_reason = reason
    p.failed_at = utcnow()
    _emit_failed(db, p, actor)


# ------------------------------------------------------------------ create (online)
def release_abandoned_checkouts(
    db: Session, payer: PayerContext, *, bill_id: uuid.UUID, amount_minor: int, tip_minor: int
) -> uuid.UUID | None:
    """Before a guest device starts a new online payment, deal with that SAME device's earlier
    checkout that is still PENDING (typically: it opened the provider page, then pressed Back).

    * Same amount and tip: return its id; the caller resumes it (same provider page), so no
      second reservation is needed.
    * Otherwise ask the provider to cancel it. Only when the provider confirms the checkout can
      never be paid is the payment marked FAILED (SUPERSEDED), which releases its reservation.
      If the provider can't confirm (approved meanwhile, outage), nothing changes and the normal
      balance check applies, so a guest can never pay the same balance twice.

    Other phones at a shared table are never affected: only payments this device initiated.
    May commit (the provider is called outside any transaction)."""
    if payer.table_session_id is None:
        return None
    since = utcnow() - pending_hold()
    rows = db.execute(
        select(
            PaymentModel.id,
            PaymentModel.provider,
            PaymentModel.provider_reference,
            PaymentModel.amount_minor,
            PaymentModel.tip_minor,
        )
        .where(
            PaymentModel.tenant_id == payer.tenant_id,
            PaymentModel.bill_id == bill_id,
            PaymentModel.table_session_id == payer.table_session_id,
            PaymentModel.initiated_by_type == payer.actor.type,
            PaymentModel.initiated_by_id == payer.actor.id,
            PaymentModel.status == PaymentStatus.PENDING,
            PaymentModel.provider_reference.is_not(None),
            PaymentModel.created_at > since,
        )
        .order_by(PaymentModel.created_at.desc())
    ).all()
    if not rows:
        return None
    for r in rows:
        if r.amount_minor == amount_minor and r.tip_minor == tip_minor:
            return r.id
    db.commit()  # no transaction or lock while talking to the provider
    for r in rows:
        gateway = get_gateway(r.provider)
        if gateway is None:
            continue
        try:
            cancelled = gateway.cancel_checkout(r.provider_reference)
        except ProviderError as exc:
            log.warning(
                "could not cancel abandoned checkout",
                extra={"ctx": {"payment_id": str(r.id), "error": str(exc)}},
            )
            continue
        if not cancelled:
            continue
        p = get_payment(db, payer.tenant_id, r.id, for_update=True)
        if PaymentStatus(p.status) == PaymentStatus.PENDING:
            _mark_failed(db, p, FailureReason.SUPERSEDED, payer.actor)
        db.commit()
    return None


def begin_online_payment(
    db: Session, payer: PayerContext, *, bill_id: uuid.UUID, amount_minor: int, tip_minor: int
) -> PaymentModel:
    """Initiation step 1 (caller commits right after): validate under the bill lock and create
    the PENDING payment (it reserves its amount) + payment.initiated. No provider call here, so
    neither the bill lock nor the transaction waits on the network (load test LT-5)."""
    bill = _load_bill_for(db, payer, bill_id)
    _lock_bill(db, bill.bill_id)
    available = _available_for_bill(db, payer.tenant_id, bill)
    validate_payment_request(
        _bill_snapshot(bill), amount_minor=amount_minor, tip_minor=tip_minor, available_minor=available
    )
    if payer.table_session_id is not None:
        policy = restaurants_public.get_location_settings(db, payer.tenant_id, bill.location_id).data
        validate_split_policy(
            policy.split_bill_policy, amount_minor=amount_minor, balance_due_minor=bill.balance_due_minor
        )
    provider = default_online_provider()
    if provider is None or get_gateway(provider) is None:
        raise ProviderUnavailable(
            "No online payment provider is configured; please ask staff",
            code="PAYMENT_PROVIDER_NOT_CONFIGURED",
        )
    p = PaymentModel(
        id=uuid.uuid4(),
        tenant_id=payer.tenant_id,
        location_id=bill.location_id,
        bill_id=bill.bill_id,
        table_session_id=bill.table_session_id,
        amount_minor=amount_minor,
        tip_minor=tip_minor,
        refunded_minor=0,
        currency=bill.currency,
        provider=provider,
        provider_reference=None,
        method=PaymentMethod.CARD,
        status=PaymentStatus.PENDING,
        initiated_by_type=payer.actor.type,
        initiated_by_id=payer.actor.id,
        version=1,
        created_at=utcnow(),
    )
    db.add(p)
    db.flush()
    _emit_initiated(db, p, payer.actor)
    return p


def complete_online_payment(db: Session, tenant_id: uuid.UUID, payment_id: uuid.UUID) -> CreatedPayment:
    """Initiation steps 2 and 3. Safe to repeat (idempotent replays and concurrent duplicates
    resume here): the provider call is idempotent per payment_id.

    2. ends any open transaction, then calls the provider with no transaction or lock held;
    3. in a new transaction, under the payment row lock, records the provider reference or marks
       the payment FAILED (PROVIDER_UNAVAILABLE). Never marks anything as paid: only a verified
       webhook does, and one arriving before step 3 is matched by its merchant reference."""
    p = get_payment(db, tenant_id, payment_id)
    if PaymentStatus(p.status) != PaymentStatus.PENDING:
        return CreatedPayment(p, None)
    gateway = get_gateway(p.provider)
    request = CheckoutRequest(
        payment_id=p.id,
        tenant_id=p.tenant_id,
        location_id=p.location_id,
        amount_minor=charged_total(p.amount_minor, p.tip_minor),
        currency=p.currency,
    )
    db.commit()  # step 2 runs outside any transaction: no row/advisory lock, connection released
    checkout = None
    error: str | None = None
    try:
        if gateway is None:
            raise ProviderError(f"provider {p.provider} not available")
        checkout = gateway.create_checkout(request)
    except ProviderError as exc:
        error = str(exc)
    p = get_payment(db, tenant_id, payment_id, for_update=True)
    status = PaymentStatus(p.status)
    if checkout is not None:
        if p.provider_reference is None:
            p.provider_reference = checkout.provider_reference
        elif p.provider_reference != checkout.provider_reference:
            log.error(
                "provider returned a different checkout for the same payment",
                extra={"ctx": {"payment_id": str(p.id)}},
            )
        return CreatedPayment(p, checkout.redirect_url if status == PaymentStatus.PENDING else None)
    log.warning(
        "payment provider unavailable",
        extra={"ctx": {"payment_id": str(p.id), "provider": p.provider, "error": error}},
    )
    if status == PaymentStatus.PENDING and p.provider_reference is None:
        _mark_failed(db, p, FailureReason.PROVIDER_UNAVAILABLE, Actor.system(f"payments.{p.provider}"))
    return CreatedPayment(p, None)


# ------------------------------------------------------------------ manual (human fallback)
def record_manual_payment(
    db: Session,
    payer: PayerContext,
    *,
    bill_id: uuid.UUID,
    amount_minor: int,
    tip_minor: int,
    method: PaymentMethod,
) -> PaymentModel:
    bill = _load_bill_for(db, payer, bill_id)
    _lock_bill(db, bill.bill_id)
    available = _available_for_bill(db, payer.tenant_id, bill)
    validate_payment_request(
        _bill_snapshot(bill), amount_minor=amount_minor, tip_minor=tip_minor, available_minor=available
    )
    pid = uuid.uuid4()
    p = PaymentModel(
        id=pid,
        tenant_id=payer.tenant_id,
        location_id=bill.location_id,
        bill_id=bill.bill_id,
        table_session_id=bill.table_session_id,
        amount_minor=amount_minor,
        tip_minor=tip_minor,
        refunded_minor=0,
        currency=bill.currency,
        provider=MANUAL_PROVIDER,
        provider_reference=f"manual_{pid.hex}",
        method=method,
        status=PaymentStatus.PENDING,
        initiated_by_type=payer.actor.type,
        initiated_by_id=payer.actor.id,
        version=1,
    )
    db.add(p)
    db.flush()
    _emit_initiated(db, p, payer.actor)
    _mark_succeeded(db, p, payer.actor)
    record_audit(
        db,
        tenant_id=p.tenant_id,
        location_id=p.location_id,
        actor=payer.actor,
        action="payment.manual_recorded",
        resource_type="payment",
        resource_id=p.id,
        details={
            "bill_id": str(p.bill_id),
            "amount_minor": amount_minor,
            "tip_minor": tip_minor,
            "currency": p.currency,
            "method": str(method),
        },
    )
    return p


# ------------------------------------------------------------------ reads
def get_payment(
    db: Session,
    tenant_id: uuid.UUID,
    payment_id: uuid.UUID,
    *,
    location_id: uuid.UUID | None = None,
    table_session_id: uuid.UUID | None = None,
    for_update: bool = False,
) -> PaymentModel:
    stmt = select(PaymentModel).where(PaymentModel.tenant_id == tenant_id, PaymentModel.id == payment_id)
    if location_id is not None:
        stmt = stmt.where(PaymentModel.location_id == location_id)
    if table_session_id is not None:
        stmt = stmt.where(PaymentModel.table_session_id == table_session_id)
    if for_update:
        stmt = stmt.with_for_update().execution_options(populate_existing=True)
    p = db.execute(stmt).scalar_one_or_none()
    if p is None:
        raise NotFound("Payment not found", code="PAYMENT_NOT_FOUND")
    return p


def list_payments(
    db: Session,
    tenant_id: uuid.UUID,
    location_id: uuid.UUID,
    *,
    status: PaymentStatus | None,
    bill_id: uuid.UUID | None,
    limit: int,
    offset: int,
) -> tuple[list[PaymentModel], int]:
    conds = [PaymentModel.tenant_id == tenant_id, PaymentModel.location_id == location_id]
    if status is not None:
        conds.append(PaymentModel.status == status)
    if bill_id is not None:
        conds.append(PaymentModel.bill_id == bill_id)
    total = db.execute(select(func.count()).select_from(PaymentModel).where(*conds)).scalar_one()
    rows = (
        db.execute(
            select(PaymentModel)
            .where(*conds)
            .order_by(PaymentModel.created_at.desc(), PaymentModel.id)
            .limit(limit)
            .offset(offset)
        )
        .scalars()
        .all()
    )
    return list(rows), int(total)


def list_refunds(db: Session, tenant_id: uuid.UUID, payment_id: uuid.UUID) -> list[RefundModel]:
    return list(
        db.execute(
            select(RefundModel)
            .where(RefundModel.tenant_id == tenant_id, RefundModel.payment_id == payment_id)
            .order_by(RefundModel.created_at, RefundModel.id)
        )
        .scalars()
        .all()
    )


# ------------------------------------------------------------------ refunds
def _apply_refund_success(db: Session, p: PaymentModel, r: RefundModel, actor: Actor) -> None:
    REFUND_LIFECYCLE.check(RefundStatus(r.status), RefundStatus.SUCCEEDED)
    r.status = RefundStatus.SUCCEEDED
    r.completed_at = utcnow()
    p.refunded_minor += r.amount_minor
    _transition(
        p,
        status_after_refunds(
            amount_minor=p.amount_minor, tip_minor=p.tip_minor, refunded_minor=p.refunded_minor
        ),
    )
    _emit_refunded(db, p, r, actor)


def request_refund(
    db: Session,
    *,
    tenant_id: uuid.UUID,
    location_id: uuid.UUID,
    payment_id: uuid.UUID,
    amount_minor: int,
    reason: str,
    actor: Actor,
) -> RefundModel:
    p = get_payment(db, tenant_id, payment_id, location_id=location_id, for_update=True)
    existing = list_refunds(db, tenant_id, p.id)
    refundable = refundable_minor(
        amount_minor=p.amount_minor,
        tip_minor=p.tip_minor,
        refunds=[(RefundStatus(r.status), r.amount_minor) for r in existing],
    )
    validate_refund(PaymentStatus(p.status), requested_minor=amount_minor, refundable=refundable)
    r = RefundModel(
        id=uuid.uuid4(),
        tenant_id=tenant_id,
        location_id=p.location_id,
        payment_id=p.id,
        amount_minor=amount_minor,
        reason=reason,
        status=RefundStatus.PENDING,
        requested_by_type=actor.type,
        requested_by_id=actor.id,
    )
    db.add(r)
    db.flush()
    audit_details: dict[str, Any] = {
        "payment_id": str(p.id),
        "bill_id": str(p.bill_id),
        "amount_minor": amount_minor,
        "currency": p.currency,
        "reason": reason,
        "provider": p.provider,
    }
    if p.provider == MANUAL_PROVIDER:
        # Cash/terminal refunds are handed back by staff; the audit entry is the evidence.
        r.provider_refund_reference = f"manual_{r.id.hex}"
        _apply_refund_success(db, p, r, actor)
    else:
        gateway = get_gateway(p.provider)
        try:
            if gateway is None or p.provider_reference is None:
                raise ProviderError(f"provider {p.provider} not available")
            result = gateway.refund(p.provider_reference, amount_minor, idempotency_key=f"refund:{r.id}")
        except ProviderError as exc:
            log.warning(
                "refund provider unavailable",
                extra={"ctx": {"refund_id": str(r.id), "payment_id": str(p.id), "error": str(exc)}},
            )
            r.status = RefundStatus.FAILED
            r.failure_reason = FailureReason.PROVIDER_UNAVAILABLE
            r.completed_at = utcnow()
        else:
            r.provider_refund_reference = result.provider_refund_reference
            if result.status == "succeeded":
                _apply_refund_success(db, p, r, actor)
            elif result.status == "failed":
                r.status = RefundStatus.FAILED
                r.failure_reason = (result.failure_reason or "REFUND_FAILED")[:80]
                r.completed_at = utcnow()
            # "pending": completed later by a refund.* webhook
    audit_details["outcome"] = str(r.status)
    if r.failure_reason:
        audit_details["failure_reason"] = r.failure_reason
    record_audit(
        db,
        tenant_id=tenant_id,
        location_id=p.location_id,
        actor=actor,
        action="payment.refund_requested",
        resource_type="payment_refund",
        resource_id=r.id,
        details=audit_details,
    )
    return r


# ------------------------------------------------------------------ webhooks
def handle_webhook(db: Session, provider: str, headers: Mapping[str, str], raw_body: bytes) -> WebhookResult:
    """Verify, dedupe and apply one provider event. Safe to call repeatedly with the same
    event. Unknown payments roll back (no dedupe row) so the provider retries later."""
    gateway = get_gateway(provider)
    if gateway is None:
        raise NotFound("Unknown payment provider")
    try:
        event = gateway.verify_webhook(headers, raw_body)
    except WebhookVerificationError as exc:
        log.warning("webhook rejected", extra={"ctx": {"provider": provider, "reason": exc.code}})
        raise WebhookRejected(str(exc), code=exc.code) from exc

    inserted = db.execute(
        pg_insert(WebhookEventModel)
        .values(
            provider=provider,
            provider_event_id=event.provider_event_id,
            event_type=event.type,
            received_at=utcnow(),
            outcome="processing",
        )
        .on_conflict_do_nothing(index_elements=["provider", "provider_event_id"])
        .returning(WebhookEventModel.id)
    ).first()
    if inserted is None:
        log.info("duplicate webhook ignored", extra={"ctx": {"provider_event_id": event.provider_event_id}})
        return WebhookResult("duplicate", True, None)
    record = db.get(WebhookEventModel, inserted[0])
    if record is None:  # explicit: asserts are stripped under python -O
        raise RuntimeError("webhook dedupe row vanished inside its own transaction")

    if event.type == "other" or not event.provider_reference:
        record.outcome = "ignored"
        record.processed_at = utcnow()
        return WebhookResult("ignored", False, None)

    p = db.execute(
        select(PaymentModel)
        .where(PaymentModel.provider == provider, PaymentModel.provider_reference == event.provider_reference)
        .with_for_update()
    ).scalar_one_or_none()
    if p is None:
        p = _match_by_merchant_reference(db, provider, event)
    if p is None:
        log.warning(
            "webhook for unknown payment", extra={"ctx": {"provider_event_id": event.provider_event_id}}
        )
        raise NotFound("No payment matches this provider reference", code="WEBHOOK_PAYMENT_UNKNOWN")

    actor = Actor.system(f"payments.webhook.{provider}")
    record.tenant_id = p.tenant_id
    record.payment_id = p.id
    if event.type == "payment.succeeded":
        outcome = _on_payment_succeeded(db, p, event, actor)
    elif event.type == "payment.failed":
        outcome = _on_payment_failed(db, p, actor)
    elif event.type == "refund.succeeded":
        outcome = _on_refund_succeeded(db, p, event, actor)
    else:
        outcome = _on_refund_failed(db, p, event)
    record.outcome = outcome
    record.processed_at = utcnow()
    log.info(
        "webhook processed",
        extra={"ctx": {"payment_id": str(p.id), "event_type": event.type, "outcome": outcome}},
    )
    return WebhookResult(outcome, False, p.id)


def _match_by_merchant_reference(db: Session, provider: str, event: ProviderEvent) -> PaymentModel | None:
    """A webhook can arrive before initiation step 3 stored the provider reference. The
    provider echoes our payment id as merchant reference: adopt the reference then, but only
    for a payment of this provider that has none yet (never re-point an existing one)."""
    try:
        pid = uuid.UUID(event.merchant_reference or "")
    except ValueError:
        return None
    p = db.execute(
        select(PaymentModel)
        .where(PaymentModel.id == pid, PaymentModel.provider == provider)
        .with_for_update()
        .execution_options(populate_existing=True)
    ).scalar_one_or_none()
    if p is None or p.provider_reference is not None:
        return None
    p.provider_reference = event.provider_reference
    return p


def _on_payment_succeeded(db: Session, p: PaymentModel, event: ProviderEvent, actor: Actor) -> str:
    status = PaymentStatus(p.status)
    if status in COLLECTED_STATUSES:
        return "already_succeeded"
    if status == PaymentStatus.EXCEPTION:
        return "ignored_exception"
    expected = charged_total(p.amount_minor, p.tip_minor)
    if not provider_amount_matches(
        expected_minor=expected,
        expected_currency=p.currency,
        reported_minor=event.amount_minor,
        reported_currency=event.currency,
    ):
        _transition(p, PaymentStatus.EXCEPTION)
        p.failure_reason = "AMOUNT_MISMATCH"
        record_audit(
            db,
            tenant_id=p.tenant_id,
            location_id=p.location_id,
            actor=actor,
            action="payment.exception",
            resource_type="payment",
            resource_id=p.id,
            details={
                "reason": "AMOUNT_MISMATCH",
                "expected_minor": expected,
                "expected_currency": p.currency,
                "reported_minor": event.amount_minor,
                "reported_currency": event.currency,
                "provider_event_id": event.provider_event_id,
            },
        )
        log.error("payment amount mismatch", extra={"ctx": {"payment_id": str(p.id)}})
        return "exception_amount_mismatch"
    _mark_succeeded(db, p, actor)
    return "succeeded"


def _on_payment_failed(db: Session, p: PaymentModel, actor: Actor) -> str:
    if PaymentStatus(p.status) != PaymentStatus.PENDING:
        return "ignored_stale"  # e.g. a late decline after a verified success
    _mark_failed(db, p, FailureReason.DECLINED, actor)
    return "failed"


def _on_refund_succeeded(db: Session, p: PaymentModel, event: ProviderEvent, actor: Actor) -> str:
    refunds = list_refunds(db, p.tenant_id, p.id)
    r = next(
        (
            x
            for x in refunds
            if event.provider_refund_reference
            and x.provider_refund_reference == event.provider_refund_reference
        ),
        None,
    )
    if r is not None:
        if r.status == RefundStatus.SUCCEEDED:
            return "already_refunded"
        if r.status == RefundStatus.FAILED or (
            event.amount_minor is not None and event.amount_minor != r.amount_minor
        ):
            _refund_exception(db, p, event, actor, "REFUND_STATE_CONFLICT")
            return "exception_refund"
        _apply_refund_success(db, p, r, actor)
        return "refunded"
    # Refund initiated at the provider (e.g. from its dashboard): record it.
    amount = event.amount_minor or 0
    refundable = refundable_minor(
        amount_minor=p.amount_minor,
        tip_minor=p.tip_minor,
        refunds=[(RefundStatus(x.status), x.amount_minor) for x in refunds],
    )
    if (
        PaymentStatus(p.status) not in (PaymentStatus.SUCCEEDED, PaymentStatus.PARTIALLY_REFUNDED)
        or amount <= 0
        or amount > refundable
    ):
        _refund_exception(db, p, event, actor, "REFUND_NOT_APPLICABLE")
        return "exception_refund"
    r = RefundModel(
        id=uuid.uuid4(),
        tenant_id=p.tenant_id,
        location_id=p.location_id,
        payment_id=p.id,
        amount_minor=amount,
        reason="Refunded at provider",
        status=RefundStatus.PENDING,
        provider_refund_reference=event.provider_refund_reference,
        requested_by_type=actor.type,
        requested_by_id=actor.id,
    )
    db.add(r)
    db.flush()
    _apply_refund_success(db, p, r, actor)
    record_audit(
        db,
        tenant_id=p.tenant_id,
        location_id=p.location_id,
        actor=actor,
        action="payment.refund_recorded_from_provider",
        resource_type="payment_refund",
        resource_id=r.id,
        details={"payment_id": str(p.id), "amount_minor": amount, "currency": p.currency},
    )
    return "refunded"


def _on_refund_failed(db: Session, p: PaymentModel, event: ProviderEvent) -> str:
    for r in list_refunds(db, p.tenant_id, p.id):
        if r.provider_refund_reference and r.provider_refund_reference == event.provider_refund_reference:
            if r.status != RefundStatus.PENDING:
                return "ignored_stale"
            r.status = RefundStatus.FAILED
            r.failure_reason = (event.failure_reason or "REFUND_FAILED")[:80]
            r.completed_at = utcnow()
            return "refund_failed"
    return "ignored_unknown_refund"


def _refund_exception(db: Session, p: PaymentModel, event: ProviderEvent, actor: Actor, reason: str) -> None:
    record_audit(
        db,
        tenant_id=p.tenant_id,
        location_id=p.location_id,
        actor=actor,
        action="payment.refund_exception",
        resource_type="payment",
        resource_id=p.id,
        details={
            "reason": reason,
            "provider_event_id": event.provider_event_id,
            "reported_minor": event.amount_minor,
        },
    )
    log.error("refund webhook exception", extra={"ctx": {"payment_id": str(p.id), "reason": reason}})


# ------------------------------------------------------------------ reconciliation
def _day_window(
    db: Session, tenant_id: uuid.UUID, location_id: uuid.UUID, day: date
) -> tuple[datetime, datetime]:
    tz = ZoneInfo(restaurants_public.get_location_settings(db, tenant_id, location_id).data.timezone)
    start = datetime.combine(day, time.min, tzinfo=tz)
    end = datetime.combine(day + timedelta(days=1), time.min, tzinfo=tz)
    return start.astimezone(UTC), end.astimezone(UTC)


def reconcile_day(db: Session, tenant_id: uuid.UUID, location_id: uuid.UUID, day: date) -> dict[str, Any]:
    start, end = _day_window(db, tenant_id, location_id, day)
    internal = (
        db.execute(
            select(PaymentModel).where(
                PaymentModel.tenant_id == tenant_id,
                PaymentModel.location_id == location_id,
                PaymentModel.created_at >= start,
                PaymentModel.created_at < end,
            )
        )
        .scalars()
        .all()
    )
    mismatches: list[recon.Mismatch] = []
    providers: list[dict[str, Any]] = []
    for name in available_providers():
        gateway = get_gateway(name)
        if gateway is None:
            continue
        try:
            txs = gateway.list_transactions(tenant_id, location_id, start, end)
        except ProviderError as exc:
            raise ProviderUnavailable(
                f"Provider {name} unavailable for reconciliation", code="PROVIDER_UNAVAILABLE"
            ) from exc
        prov = [
            recon.ProviderRecord(t.provider_reference, t.status, t.amount_minor, t.currency, t.refunded_minor)
            for t in txs
        ]
        ours = [
            recon.InternalRecord(
                p.id,
                p.provider_reference,
                PaymentStatus(p.status),
                charged_total(p.amount_minor, p.tip_minor),
                p.currency,
                p.refunded_minor,
            )
            for p in internal
            if p.provider == name
        ]
        mismatches += recon.reconcile(prov, ours)
        approved = [t for t in txs if t.status == "approved"]
        providers.append(
            {
                "provider": name,
                "provider_approved_count": len(approved),
                "provider_approved_minor": sum(t.amount_minor for t in approved),
                "provider_refunded_minor": sum(t.refunded_minor for t in txs),
                "internal_collected_count": sum(1 for o in ours if o.status in COLLECTED_STATUSES),
                "internal_collected_minor": sum(
                    o.charged_minor for o in ours if o.status in COLLECTED_STATUSES
                ),
                "internal_refunded_minor": sum(o.refunded_minor for o in ours),
            }
        )
    manual: dict[str, int] = {}
    for p in internal:
        if p.provider == MANUAL_PROVIDER and PaymentStatus(p.status) in COLLECTED_STATUSES:
            manual[p.method] = manual.get(p.method, 0) + charged_total(p.amount_minor, p.tip_minor)
    # Exceptions not tied to a provider in the loop above (e.g. provider disabled since).
    listed = {m.payment_id for m in mismatches}
    for p in internal:
        if p.status == PaymentStatus.EXCEPTION and p.id not in listed:
            mismatches.append(
                recon.Mismatch("UNRESOLVED_EXCEPTION", p.provider_reference, p.id, "needs review")
            )
    return {
        "date": day.isoformat(),
        "window_start": start.isoformat(),
        "window_end": end.isoformat(),
        "providers": providers,
        "manual_collected_minor_by_method": manual,
        "mismatch_count": len(mismatches),
        "mismatches": [m.as_dict() for m in mismatches],
    }


def save_reconciliation_run(
    db: Session, tenant_id: uuid.UUID, location_id: uuid.UUID, day: date, actor: Actor
) -> tuple[ReconciliationRunModel, dict[str, Any]]:
    report = reconcile_day(db, tenant_id, location_id, day)
    run = ReconciliationRunModel(
        id=uuid.uuid4(),
        tenant_id=tenant_id,
        location_id=location_id,
        business_date=day,
        provider=",".join(p["provider"] for p in report["providers"]) or "none",
        run_by=f"{actor.type}:{actor.id}",
        summary={k: v for k, v in report.items() if k != "mismatches"},
        mismatches=report["mismatches"],
        created_at=utcnow(),
    )
    db.add(run)
    record_audit(
        db,
        tenant_id=tenant_id,
        location_id=location_id,
        actor=actor,
        action="payment.reconciliation_run",
        resource_type="payment_reconciliation",
        resource_id=run.id,
        details={"date": day.isoformat(), "mismatch_count": report["mismatch_count"]},
    )
    return run, report
