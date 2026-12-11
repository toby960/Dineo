from __future__ import annotations

import json
import uuid
from datetime import date
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Header, Query, Request
from fastapi.responses import JSONResponse
from sqlalchemy import update

from contracts.permissions import Permission
from modules.identity.public import StaffContext, require_location_staff
from modules.payments.api.dependencies import CustomerSession
from modules.payments.api.schemas import (
    CreatePaymentIn,
    CustomerPaymentOut,
    FakeCheckoutOut,
    FakeCompleteIn,
    FakeCompleteOut,
    ManualPaymentIn,
    PaymentCreatedOut,
    PaymentDetailOut,
    PaymentOut,
    PaymentPage,
    ReconciliationOut,
    ReconciliationRunIn,
    ReconciliationRunOut,
    RefundIn,
    RefundOut,
    WebhookAckOut,
)
from modules.payments.application import services as svc
from modules.payments.domain.model import FailureReason, PaymentMethod, PaymentStatus
from shared_kernel.config import get_settings
from shared_kernel.correlation import get_correlation_id
from shared_kernel.db import DbSession
from shared_kernel.errors import NotFound, error_body
from shared_kernel.events import Actor
from shared_kernel.idempotency import IdempotencyRecord, fingerprint, key_seen, run_idempotent, validate_key

router = APIRouter(prefix="/api/v1", tags=["payments"])

IdempotencyKey = Annotated[str | None, Header(alias="Idempotency-Key")]


async def _raw_body(request: Request) -> bytes:
    return await request.body()


RawBody = Annotated[bytes, Depends(_raw_body)]


def _fp(**parts: Any) -> str:
    return fingerprint(json.dumps(parts, sort_keys=True, default=str))


def _payment_response(body: dict[str, Any], status_code: int) -> JSONResponse:
    """A payment that failed because the provider was unreachable is committed (FAILED) but
    reported as 503 so clients never mistake it for success. Replays behave identically."""
    if body.get("status") == PaymentStatus.FAILED and body.get("failure_reason") in (
        FailureReason.PROVIDER_UNAVAILABLE,
        FailureReason.INITIATION_ABANDONED,
    ):
        return JSONResponse(
            error_body(
                "PROVIDER_UNAVAILABLE",
                "The payment provider is unavailable. No payment was taken; please retry or ask staff.",
                [body],
                get_correlation_id(),
            ),
            status_code=503,
        )
    return JSONResponse(body, status_code=status_code)


def store_idempotent_response(db: DbSession, *, scope: str, key: str, body: dict[str, Any]) -> None:
    """Replace the stored step-1 body with the final one, so later replays of this key return the
    redirect URL / failure instead of resuming again."""
    db.execute(
        update(IdempotencyRecord)
        .where(IdempotencyRecord.scope == scope, IdempotencyRecord.key == key)
        .values(response=body)
    )


def _refund_response(body: dict[str, Any], status_code: int) -> JSONResponse:
    if body.get("status") == "FAILED":
        if body.get("failure_reason") == FailureReason.PROVIDER_UNAVAILABLE:
            code, http, msg = "PROVIDER_UNAVAILABLE", 503, "The payment provider is unavailable; retry later"
        else:
            code, http, msg = "REFUND_FAILED", 409, "The provider rejected the refund"
        return JSONResponse(error_body(code, msg, [body], get_correlation_id()), status_code=http)
    return JSONResponse(body, status_code=status_code)


# ------------------------------------------------------------------ customer
@router.post(
    "/customer/payments",
    status_code=201,
    response_model=PaymentCreatedOut,
    responses={503: {"description": "Provider unavailable; payment recorded as FAILED"}},
)
def create_customer_payment(
    body: CreatePaymentIn,
    ctx: CustomerSession,
    db: DbSession,
    idempotency_key: IdempotencyKey = None,
) -> JSONResponse:
    payer = svc.PayerContext(
        tenant_id=ctx.tenant_id,
        location_id=ctx.location_id,
        actor=Actor(type="customer", id=ctx.actor_id),
        table_session_id=ctx.table_session_id,
    )

    def out(created: svc.CreatedPayment) -> dict[str, Any]:
        p = created.payment
        return PaymentCreatedOut(
            payment_id=p.id,
            status=p.status,
            redirect_url=created.redirect_url,
            amount_minor=p.amount_minor,
            tip_minor=p.tip_minor,
            currency=p.currency,
            failure_reason=p.failure_reason,
        ).model_dump(mode="json")

    def compute() -> dict[str, Any]:
        p = svc.begin_online_payment(
            db, payer, bill_id=body.bill_id, amount_minor=body.amount_minor, tip_minor=body.tip_minor
        )
        return out(svc.CreatedPayment(p, None))

    scope = f"payments.customer:{ctx.tenant_id}:{ctx.table_session_id}"
    key = validate_key(idempotency_key)
    # A fresh request from a phone coming back from an abandoned provider page: resume that
    # checkout or release it first. Replays and reused keys skip this (no side effects).
    if not key_seen(db, scope=scope, key=key):
        resume = svc.release_abandoned_checkouts(
            db, payer, bill_id=body.bill_id, amount_minor=body.amount_minor, tip_minor=body.tip_minor
        )
        if resume is not None:
            return _payment_response(out(svc.complete_online_payment(db, ctx.tenant_id, resume)), 200)

    # Step 1: validate + PENDING payment + idempotency key, committed before any provider call.
    result = run_idempotent(
        db, scope=scope, key=key, request_fingerprint=_fp(**body.model_dump(mode="json")), compute=compute
    )
    if result.replayed and result.body.get("redirect_url"):
        return _payment_response(result.body, result.status_code)
    db.commit()
    # Steps 2-3 (also resumes a replayed key whose earlier attempt never finished).
    final = out(svc.complete_online_payment(db, ctx.tenant_id, uuid.UUID(str(result.body["payment_id"]))))
    store_idempotent_response(db, scope=scope, key=key, body=final)
    return _payment_response(final, result.status_code)


@router.get("/customer/payments/{payment_id}", response_model=CustomerPaymentOut)
def get_customer_payment(payment_id: uuid.UUID, ctx: CustomerSession, db: DbSession) -> CustomerPaymentOut:
    """Read-only. Returning from the provider's page is NOT proof of payment; only a verified
    webhook moves a payment to SUCCEEDED."""
    p = svc.get_payment(db, ctx.tenant_id, payment_id, table_session_id=ctx.table_session_id)
    return CustomerPaymentOut.of(p)


# ------------------------------------------------------------------ provider webhooks
@router.post("/payments/webhooks/{provider}", response_model=WebhookAckOut)
def receive_webhook(provider: str, request: Request, raw: RawBody, db: DbSession) -> WebhookAckOut:
    result = svc.handle_webhook(db, provider, dict(request.headers), raw)
    return WebhookAckOut(received=True, duplicate=result.duplicate, outcome=result.outcome)


# ------------------------------------------------------------------ fake provider (sandbox only)
def _require_fake_enabled() -> None:
    if not get_settings().enable_fake_payments:
        raise NotFound("Not found")


@router.get(
    "/payments/fake-provider/checkouts/{provider_reference}",
    response_model=FakeCheckoutOut,
    dependencies=[Depends(_require_fake_enabled)],
)
def fake_get_checkout(provider_reference: str) -> FakeCheckoutOut:
    from modules.payments.infrastructure.adapters import fake_gateway

    v = fake_gateway.get_checkout(provider_reference)
    return FakeCheckoutOut(
        provider_reference=v.provider_reference,
        amount_minor=v.amount_minor,
        currency=v.currency,
        status=v.status,
        expires_at=v.expires_at,
    )


@router.post(
    "/payments/fake-provider/checkouts/{provider_reference}/complete",
    response_model=FakeCompleteOut,
    dependencies=[Depends(_require_fake_enabled)],
)
def fake_complete_checkout(provider_reference: str, body: FakeCompleteIn, db: DbSession) -> FakeCompleteOut:
    """Simulates the customer finishing the hosted page; the provider then sends a SIGNED
    webhook which goes through exactly the same verification path as a real one."""
    from modules.payments.infrastructure.adapters import fake_gateway

    headers, raw = fake_gateway.complete_checkout(
        provider_reference, body.outcome, simulate_amount_minor=body.simulate_amount_minor
    )
    result = svc.handle_webhook(db, "fake", headers, raw)
    return FakeCompleteOut(
        checkout_status="approved" if body.outcome == "approve" else "declined",
        webhook_outcome=result.outcome,
        duplicate=result.duplicate,
    )


# ------------------------------------------------------------------ staff
@router.get("/locations/{location_id}/payments", response_model=PaymentPage)
def list_payments(
    location_id: uuid.UUID,
    ctx: Annotated[StaffContext, Depends(require_location_staff(Permission.PAYMENTS_READ))],
    db: DbSession,
    status: PaymentStatus | None = None,
    bill_id: uuid.UUID | None = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> PaymentPage:
    rows, total = svc.list_payments(
        db, ctx.tenant_id, ctx.location_id, status=status, bill_id=bill_id, limit=limit, offset=offset
    )
    return PaymentPage(items=[PaymentOut.of(p) for p in rows], total=total, limit=limit, offset=offset)


@router.get("/locations/{location_id}/payments/reconciliation", response_model=ReconciliationOut)
def reconciliation(
    location_id: uuid.UUID,
    ctx: Annotated[StaffContext, Depends(require_location_staff(Permission.PAYMENTS_READ))],
    db: DbSession,
    day: Annotated[date, Query(alias="date")],
) -> ReconciliationOut:
    return ReconciliationOut(**svc.reconcile_day(db, ctx.tenant_id, ctx.location_id, day))


@router.post(
    "/locations/{location_id}/payments/reconciliation/runs",
    status_code=201,
    response_model=ReconciliationRunOut,
)
def reconciliation_run(
    location_id: uuid.UUID,
    body: ReconciliationRunIn,
    ctx: Annotated[StaffContext, Depends(require_location_staff(Permission.PAYMENTS_RECORD_MANUAL))],
    db: DbSession,
) -> ReconciliationRunOut:
    run, report = svc.save_reconciliation_run(db, ctx.tenant_id, ctx.location_id, body.date, ctx.actor)
    return ReconciliationRunOut(run_id=run.id, **report)


@router.get("/locations/{location_id}/payments/{payment_id}", response_model=PaymentDetailOut)
def get_payment(
    location_id: uuid.UUID,
    payment_id: uuid.UUID,
    ctx: Annotated[StaffContext, Depends(require_location_staff(Permission.PAYMENTS_READ))],
    db: DbSession,
) -> PaymentDetailOut:
    p = svc.get_payment(db, ctx.tenant_id, payment_id, location_id=ctx.location_id)
    refunds = [RefundOut.of(r) for r in svc.list_refunds(db, ctx.tenant_id, p.id)]
    return PaymentDetailOut(**PaymentOut.of(p).model_dump(), refunds=refunds)


@router.post(
    "/locations/{location_id}/payments/{payment_id}/refunds",
    status_code=201,
    response_model=RefundOut,
    responses={503: {"description": "Provider unavailable; refund recorded as FAILED"}},
)
def create_refund(
    location_id: uuid.UUID,
    payment_id: uuid.UUID,
    body: RefundIn,
    ctx: Annotated[StaffContext, Depends(require_location_staff(Permission.PAYMENTS_REFUND))],
    db: DbSession,
    idempotency_key: IdempotencyKey = None,
) -> JSONResponse:
    def compute() -> dict[str, Any]:
        r = svc.request_refund(
            db,
            tenant_id=ctx.tenant_id,
            location_id=ctx.location_id,
            payment_id=payment_id,
            amount_minor=body.amount_minor,
            reason=body.reason,
            actor=ctx.actor,
        )
        return RefundOut.of(r).model_dump(mode="json")

    result = run_idempotent(
        db,
        scope=f"payments.refund:{ctx.tenant_id}:{payment_id}",
        key=idempotency_key or "",
        request_fingerprint=_fp(**body.model_dump(mode="json")),
        compute=compute,
    )
    return _refund_response(result.body, result.status_code)


@router.post(
    "/locations/{location_id}/bills/{bill_id}/manual-payments",
    status_code=201,
    response_model=PaymentOut,
)
def record_manual_payment(
    location_id: uuid.UUID,
    bill_id: uuid.UUID,
    body: ManualPaymentIn,
    ctx: Annotated[StaffContext, Depends(require_location_staff(Permission.PAYMENTS_RECORD_MANUAL))],
    db: DbSession,
    idempotency_key: IdempotencyKey = None,
) -> JSONResponse:
    payer = svc.PayerContext(tenant_id=ctx.tenant_id, location_id=ctx.location_id, actor=ctx.actor)

    def compute() -> dict[str, Any]:
        p = svc.record_manual_payment(
            db,
            payer,
            bill_id=bill_id,
            amount_minor=body.amount_minor,
            tip_minor=body.tip_minor,
            method=PaymentMethod(body.method),
        )
        return PaymentOut.of(p).model_dump(mode="json")

    result = run_idempotent(
        db,
        scope=f"payments.manual:{ctx.tenant_id}:{ctx.location_id}",
        key=idempotency_key or "",
        request_fingerprint=_fp(bill_id=str(bill_id), **body.model_dump(mode="json")),
        compute=compute,
    )
    return JSONResponse(result.body, status_code=result.status_code)
