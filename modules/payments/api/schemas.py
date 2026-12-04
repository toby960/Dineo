from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Any, Literal

from pydantic import Field, field_validator

from modules.payments.domain.model import clean_reason
from modules.payments.infrastructure.models import PaymentModel, RefundModel
from shared_kernel.schemas import ApiModel, ApiResponse

MAX_MINOR = 10**12


class CreatePaymentIn(ApiModel):
    bill_id: uuid.UUID
    amount_minor: int = Field(gt=0, le=MAX_MINOR)
    tip_minor: int = Field(0, ge=0, le=MAX_MINOR)


class ManualPaymentIn(ApiModel):
    amount_minor: int = Field(gt=0, le=MAX_MINOR)
    tip_minor: int = Field(0, ge=0, le=MAX_MINOR)
    method: Literal["cash", "external_terminal"]


class RefundIn(ApiModel):
    amount_minor: int = Field(gt=0, le=MAX_MINOR)
    reason: str = Field(min_length=1, max_length=500)

    @field_validator("reason")
    @classmethod
    def _clean_reason(cls, v: str) -> str:
        return clean_reason(v)


class FakeCompleteIn(ApiModel):
    outcome: Literal["approve", "decline"]
    simulate_amount_minor: int | None = Field(None, ge=0, description="Test hook: report a different amount")


class ReconciliationRunIn(ApiModel):
    date: date


class PaymentCreatedOut(ApiResponse):
    payment_id: uuid.UUID
    status: str
    redirect_url: str | None
    amount_minor: int
    tip_minor: int
    currency: str
    failure_reason: str | None


class CustomerPaymentOut(ApiResponse):
    payment_id: uuid.UUID
    bill_id: uuid.UUID
    status: str
    amount_minor: int
    tip_minor: int
    currency: str
    method: str
    failure_reason: str | None
    created_at: datetime
    succeeded_at: datetime | None

    @classmethod
    def of(cls, p: PaymentModel) -> CustomerPaymentOut:
        return cls(
            payment_id=p.id,
            bill_id=p.bill_id,
            status=p.status,
            amount_minor=p.amount_minor,
            tip_minor=p.tip_minor,
            currency=p.currency,
            method=p.method,
            failure_reason=p.failure_reason,
            created_at=p.created_at,
            succeeded_at=p.succeeded_at,
        )


class RefundOut(ApiResponse):
    refund_id: uuid.UUID
    payment_id: uuid.UUID
    amount_minor: int
    reason: str
    status: str
    failure_reason: str | None
    requested_by_type: str
    requested_by_id: str
    created_at: datetime
    completed_at: datetime | None

    @classmethod
    def of(cls, r: RefundModel) -> RefundOut:
        return cls(
            refund_id=r.id,
            payment_id=r.payment_id,
            amount_minor=r.amount_minor,
            reason=r.reason,
            status=r.status,
            failure_reason=r.failure_reason,
            requested_by_type=r.requested_by_type,
            requested_by_id=r.requested_by_id,
            created_at=r.created_at,
            completed_at=r.completed_at,
        )


class PaymentOut(ApiResponse):
    payment_id: uuid.UUID
    bill_id: uuid.UUID
    table_session_id: uuid.UUID
    status: str
    amount_minor: int
    tip_minor: int
    refunded_minor: int
    currency: str
    provider: str
    provider_reference: str | None
    method: str
    failure_reason: str | None
    initiated_by_type: str
    initiated_by_id: str
    created_at: datetime
    succeeded_at: datetime | None
    failed_at: datetime | None

    @classmethod
    def of(cls, p: PaymentModel) -> PaymentOut:
        return cls(
            payment_id=p.id,
            bill_id=p.bill_id,
            table_session_id=p.table_session_id,
            status=p.status,
            amount_minor=p.amount_minor,
            tip_minor=p.tip_minor,
            refunded_minor=p.refunded_minor,
            currency=p.currency,
            provider=p.provider,
            provider_reference=p.provider_reference,
            method=p.method,
            failure_reason=p.failure_reason,
            initiated_by_type=p.initiated_by_type,
            initiated_by_id=p.initiated_by_id,
            created_at=p.created_at,
            succeeded_at=p.succeeded_at,
            failed_at=p.failed_at,
        )


class PaymentDetailOut(PaymentOut):
    refunds: list[RefundOut]


class PaymentPage(ApiResponse):
    items: list[PaymentOut]
    total: int
    limit: int
    offset: int


class WebhookAckOut(ApiResponse):
    received: bool
    duplicate: bool
    outcome: str


class FakeCheckoutOut(ApiResponse):
    provider_reference: str
    amount_minor: int
    currency: str
    status: str
    expires_at: datetime


class FakeCompleteOut(ApiResponse):
    checkout_status: str
    webhook_outcome: str
    duplicate: bool


class ReconciliationOut(ApiResponse):
    date: str
    window_start: str
    window_end: str
    providers: list[dict[str, Any]]
    manual_collected_minor_by_method: dict[str, int]
    mismatch_count: int
    mismatches: list[dict[str, Any]]


class ReconciliationRunOut(ReconciliationOut):
    run_id: uuid.UUID
