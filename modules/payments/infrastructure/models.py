"""Persistence for the payments module. No card data is ever stored here.

`payments_fake_*` tables are the *provider-side* state of the FakePaymentGateway (they stand
in for an external system) and are never read by the domain except through the adapter.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    Date,
    DateTime,
    ForeignKey,
    Integer,
    String,
    UniqueConstraint,
    Uuid,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from shared_kernel.clock import utcnow
from shared_kernel.db import Base, TenantScopedMixin, TimestampMixin
from shared_kernel.ids import new_id


class PaymentModel(TimestampMixin, TenantScopedMixin, Base):
    __tablename__ = "payments_payments"
    __table_args__ = (UniqueConstraint("provider", "provider_reference"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=new_id)
    location_id: Mapped[uuid.UUID] = mapped_column(Uuid, index=True)
    bill_id: Mapped[uuid.UUID] = mapped_column(Uuid, index=True)
    table_session_id: Mapped[uuid.UUID] = mapped_column(Uuid, index=True)
    amount_minor: Mapped[int] = mapped_column(BigInteger)  # applied to bill balance
    tip_minor: Mapped[int] = mapped_column(BigInteger, default=0)
    refunded_minor: Mapped[int] = mapped_column(BigInteger, default=0)
    currency: Mapped[str] = mapped_column(String(3))
    provider: Mapped[str] = mapped_column(String(40))
    provider_reference: Mapped[str | None] = mapped_column(String(200), nullable=True)
    method: Mapped[str] = mapped_column(String(30))
    status: Mapped[str] = mapped_column(String(30), index=True)
    failure_reason: Mapped[str | None] = mapped_column(String(80), nullable=True)
    initiated_by_type: Mapped[str] = mapped_column(String(20))
    initiated_by_id: Mapped[str] = mapped_column(String(160))
    succeeded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    failed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    version: Mapped[int] = mapped_column(Integer, default=1)  # bumped on every state change


class RefundModel(TimestampMixin, TenantScopedMixin, Base):
    __tablename__ = "payments_refunds"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=new_id)
    location_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    payment_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("payments_payments.id"), index=True)
    amount_minor: Mapped[int] = mapped_column(BigInteger)
    reason: Mapped[str] = mapped_column(String(500))
    status: Mapped[str] = mapped_column(String(20))
    provider_refund_reference: Mapped[str | None] = mapped_column(String(200), nullable=True, unique=True)
    failure_reason: Mapped[str | None] = mapped_column(String(80), nullable=True)
    requested_by_type: Mapped[str] = mapped_column(String(20))
    requested_by_id: Mapped[str] = mapped_column(String(160))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class WebhookEventModel(Base):
    """Dedupe + processing record of verified provider events. Raw bodies are NOT stored."""

    __tablename__ = "payments_webhook_events"
    __table_args__ = (UniqueConstraint("provider", "provider_event_id"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    provider: Mapped[str] = mapped_column(String(40))
    provider_event_id: Mapped[str] = mapped_column(String(200))
    event_type: Mapped[str] = mapped_column(String(40))
    tenant_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True, index=True)
    payment_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True, index=True)
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    processed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    outcome: Mapped[str] = mapped_column(String(40))


class ReconciliationRunModel(TenantScopedMixin, Base):
    __tablename__ = "payments_reconciliation_runs"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=new_id)
    location_id: Mapped[uuid.UUID] = mapped_column(Uuid, index=True)
    business_date: Mapped[date] = mapped_column(Date)
    provider: Mapped[str] = mapped_column(String(40))
    run_by: Mapped[str] = mapped_column(String(160))
    summary: Mapped[dict[str, Any]] = mapped_column(JSONB)
    mismatches: Mapped[list[dict[str, Any]]] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


# ------------------------------------------------------------------ fake provider-side state
class FakeCheckoutModel(Base):
    __tablename__ = "payments_fake_checkouts"

    provider_reference: Mapped[str] = mapped_column(String(100), primary_key=True)
    tenant_id: Mapped[uuid.UUID] = mapped_column(Uuid, index=True)  # "merchant account"
    location_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    merchant_reference: Mapped[str] = mapped_column(String(100))
    amount_minor: Mapped[int] = mapped_column(BigInteger)
    currency: Mapped[str] = mapped_column(String(3))
    status: Mapped[str] = mapped_column(String(20))  # open/approved/declined/expired
    refunded_minor: Mapped[int] = mapped_column(BigInteger, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class FakeRefundModel(Base):
    __tablename__ = "payments_fake_refunds"

    provider_refund_reference: Mapped[str] = mapped_column(String(100), primary_key=True)
    provider_reference: Mapped[str] = mapped_column(String(100), index=True)
    idempotency_key: Mapped[str] = mapped_column(String(200), unique=True)
    amount_minor: Mapped[int] = mapped_column(BigInteger)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
