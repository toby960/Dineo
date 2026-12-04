"""Analytics read models. Built ONLY from events; keyed by (tenant_id, source aggregate id) so
every consumer is an idempotent upsert. Nullable columns are filled as events arrive in any order.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime

from sqlalchemy import BigInteger, Boolean, Date, DateTime, Index, Integer, String, Uuid
from sqlalchemy.orm import Mapped, mapped_column

from shared_kernel.clock import utcnow
from shared_kernel.db import Base


class OrderFact(Base):
    __tablename__ = "analytics_order_facts"
    __table_args__ = (Index("ix_analytics_order_facts_report", "tenant_id", "location_id", "business_date"),)

    tenant_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    order_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    location_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    order_number: Mapped[str | None] = mapped_column(String(40), nullable=True)
    table_session_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    source: Mapped[str | None] = mapped_column(String(20), nullable=True)
    currency: Mapped[str | None] = mapped_column(String(3), nullable=True)
    subtotal_minor: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    business_date: Mapped[date | None] = mapped_column(Date, nullable=True)  # of submitted_at
    submitted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    ready_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    served_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    rejected_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    whole_order_cancelled: Mapped[bool] = mapped_column(Boolean, default=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class OrderItemFact(Base):
    __tablename__ = "analytics_order_item_facts"
    __table_args__ = (
        Index("ix_analytics_order_item_facts_order", "tenant_id", "order_id"),
        Index("ix_analytics_order_item_facts_location", "tenant_id", "location_id", "order_id"),
    )

    tenant_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    order_item_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    order_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    location_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    menu_item_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    name: Mapped[str | None] = mapped_column(String(200), nullable=True)
    quantity: Mapped[int | None] = mapped_column(Integer, nullable=True)
    line_total_minor: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    cancelled: Mapped[bool] = mapped_column(Boolean, default=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class PaymentFact(Base):
    __tablename__ = "analytics_payment_facts"
    __table_args__ = (
        Index("ix_analytics_payment_facts_report", "tenant_id", "location_id", "business_date"),
    )

    tenant_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    payment_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    location_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    bill_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    table_session_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    status: Mapped[str] = mapped_column(String(20))  # INITIATED | SUCCEEDED | FAILED
    amount_minor: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    tip_minor: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    currency: Mapped[str | None] = mapped_column(String(3), nullable=True)
    method: Mapped[str | None] = mapped_column(String(30), nullable=True)
    provider: Mapped[str | None] = mapped_column(String(60), nullable=True)
    # business date of the terminal outcome (success, else failure)
    business_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    initiated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    succeeded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    failed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class RefundFact(Base):
    __tablename__ = "analytics_refund_facts"
    __table_args__ = (Index("ix_analytics_refund_facts_report", "tenant_id", "location_id", "business_date"),)

    tenant_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    refund_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    location_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    payment_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    bill_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    amount_minor: Mapped[int] = mapped_column(BigInteger)
    currency: Mapped[str] = mapped_column(String(3))
    refunded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    business_date: Mapped[date] = mapped_column(Date)


class BillFact(Base):
    __tablename__ = "analytics_bill_facts"
    __table_args__ = (Index("ix_analytics_bill_facts_report", "tenant_id", "location_id", "business_date"),)

    tenant_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    bill_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    location_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    table_session_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    currency: Mapped[str] = mapped_column(String(3))
    total_minor: Mapped[int] = mapped_column(BigInteger)
    paid_minor: Mapped[int] = mapped_column(BigInteger)
    tip_minor: Mapped[int] = mapped_column(BigInteger)
    settled_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    business_date: Mapped[date] = mapped_column(Date)


class TableSessionFact(Base):
    __tablename__ = "analytics_table_session_facts"
    __table_args__ = (
        Index("ix_analytics_table_session_facts_report", "tenant_id", "location_id", "business_date"),
    )

    tenant_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    table_session_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    location_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    table_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    table_label: Mapped[str | None] = mapped_column(String(60), nullable=True)
    business_date: Mapped[date | None] = mapped_column(Date, nullable=True)  # of opened_at
    opened_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    close_reason: Mapped[str | None] = mapped_column(String(60), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
