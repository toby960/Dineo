"""Billing persistence. Tables prefixed `billing_`."""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import BigInteger, Boolean, DateTime, ForeignKey, Index, Integer, Numeric, String, Uuid, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from shared_kernel.clock import utcnow
from shared_kernel.db import Base, TimestampMixin
from shared_kernel.ids import new_id


class BillModel(TimestampMixin, Base):
    __tablename__ = "billing_bills"
    __table_args__ = (
        # at most one non-void bill per table session
        Index(
            "uq_billing_bills_active_per_session",
            "table_session_id",
            unique=True,
            postgresql_where=text("status <> 'VOID'"),
        ),
        Index("ix_billing_bills_location_status", "location_id", "status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=new_id)
    tenant_id: Mapped[uuid.UUID] = mapped_column(Uuid, index=True)
    location_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    table_session_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    table_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    table_label: Mapped[str] = mapped_column(String(40))
    currency: Mapped[str] = mapped_column(String(3))
    settings_version: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(20))
    subtotal_minor: Mapped[int] = mapped_column(BigInteger)
    discount_minor: Mapped[int] = mapped_column(BigInteger)
    service_charge_minor: Mapped[int] = mapped_column(BigInteger)
    tax_minor: Mapped[int] = mapped_column(BigInteger)
    tax_included: Mapped[bool] = mapped_column(Boolean)
    total_minor: Mapped[int] = mapped_column(BigInteger)
    paid_minor: Mapped[int] = mapped_column(BigInteger, default=0)
    tip_minor: Mapped[int] = mapped_column(BigInteger, default=0)
    refunded_minor: Mapped[int] = mapped_column(BigInteger, default=0)
    taxes: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list)
    allow_tips: Mapped[bool] = mapped_column(Boolean)
    allow_custom_tip: Mapped[bool] = mapped_column(Boolean)
    tip_options_percent: Mapped[list[int]] = mapped_column(JSONB, default=list)
    version: Mapped[int] = mapped_column(Integer, default=1)
    opened_by_type: Mapped[str] = mapped_column(String(20))
    opened_by_id: Mapped[str] = mapped_column(String(160))
    settled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    lines: Mapped[list[BillLineModel]] = relationship(
        order_by="BillLineModel.position", lazy="selectin", cascade="all, delete-orphan"
    )
    discounts: Mapped[list[BillDiscountModel]] = relationship(
        order_by="BillDiscountModel.created_at", lazy="selectin"
    )


class BillLineModel(Base):
    __tablename__ = "billing_bill_lines"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=new_id)
    tenant_id: Mapped[uuid.UUID] = mapped_column(Uuid, index=True)
    bill_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("billing_bills.id"), index=True)
    position: Mapped[int] = mapped_column(Integer)
    order_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    order_number: Mapped[str] = mapped_column(String(20))
    order_item_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    menu_item_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    name: Mapped[str] = mapped_column(String(200))
    quantity: Mapped[int] = mapped_column(Integer)
    unit_price_minor: Mapped[int] = mapped_column(BigInteger)
    line_total_minor: Mapped[int] = mapped_column(BigInteger)
    discount_minor: Mapped[int] = mapped_column(BigInteger)
    tax_category: Mapped[str] = mapped_column(String(40))
    tax_percent: Mapped[Decimal] = mapped_column(Numeric(7, 4))
    tax_minor: Mapped[int] = mapped_column(BigInteger)
    modifiers: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list)


class BillDiscountModel(Base):
    __tablename__ = "billing_bill_discounts"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=new_id)
    tenant_id: Mapped[uuid.UUID] = mapped_column(Uuid, index=True)
    bill_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("billing_bills.id"), index=True)
    kind: Mapped[str] = mapped_column(String(20))
    percent: Mapped[Decimal | None] = mapped_column(Numeric(7, 4), nullable=True)
    amount_minor: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    reason: Mapped[str] = mapped_column(String(200))
    created_by_type: Mapped[str] = mapped_column(String(20))
    created_by_id: Mapped[str] = mapped_column(String(160))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class BillPaymentModel(Base):
    """A payment.succeeded applied to the bill (once per payment_id)."""

    __tablename__ = "billing_bill_payments"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=new_id)
    tenant_id: Mapped[uuid.UUID] = mapped_column(Uuid, index=True)
    bill_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("billing_bills.id"), index=True)
    payment_id: Mapped[uuid.UUID] = mapped_column(Uuid, unique=True)
    amount_minor: Mapped[int] = mapped_column(BigInteger)
    tip_minor: Mapped[int] = mapped_column(BigInteger)
    currency: Mapped[str] = mapped_column(String(3))
    method: Mapped[str] = mapped_column(String(30))
    provider: Mapped[str] = mapped_column(String(40))
    applied: Mapped[bool] = mapped_column(Boolean)  # False: recorded only (e.g. currency mismatch)
    applied_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class BillRefundModel(Base):
    """A payment.refunded recorded against the bill (once per refund_id). Never reopens it."""

    __tablename__ = "billing_bill_refunds"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=new_id)
    tenant_id: Mapped[uuid.UUID] = mapped_column(Uuid, index=True)
    bill_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("billing_bills.id"), index=True)
    refund_id: Mapped[uuid.UUID] = mapped_column(Uuid, unique=True)
    payment_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    amount_minor: Mapped[int] = mapped_column(BigInteger)
    currency: Mapped[str] = mapped_column(String(3))
    recorded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
