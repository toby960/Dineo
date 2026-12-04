"""Ordering persistence. Tables prefixed `ordering_`. Snapshots are immutable after submit."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    UniqueConstraint,
    Uuid,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from shared_kernel.clock import utcnow
from shared_kernel.db import Base, TimestampMixin
from shared_kernel.ids import new_id


class OrderModel(TimestampMixin, Base):
    __tablename__ = "ordering_orders"
    __table_args__ = (
        UniqueConstraint("location_id", "business_date", "number"),
        Index("ix_ordering_orders_location_status", "location_id", "status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=new_id)
    tenant_id: Mapped[uuid.UUID] = mapped_column(Uuid, index=True)
    location_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    number: Mapped[str] = mapped_column(String(20))
    business_date: Mapped[date] = mapped_column(Date)
    table_session_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True, index=True)
    table_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    table_label: Mapped[str | None] = mapped_column(String(40), nullable=True)
    source: Mapped[str] = mapped_column(String(20))
    status: Mapped[str] = mapped_column(String(30))
    menu_version_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    currency: Mapped[str] = mapped_column(String(3))
    subtotal_minor: Mapped[int] = mapped_column(BigInteger)
    requires_acceptance: Mapped[bool] = mapped_column(Boolean)
    placed_by_type: Mapped[str] = mapped_column(String(20))
    placed_by_id: Mapped[str] = mapped_column(String(160))
    status_reason: Mapped[str | None] = mapped_column(String(200), nullable=True)
    version: Mapped[int] = mapped_column(Integer, default=1)
    submitted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    accepted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    rejected_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    preparation_started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    ready_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    served_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    items: Mapped[list[OrderItemModel]] = relationship(
        back_populates="order", order_by="OrderItemModel.position", lazy="selectin"
    )


class OrderItemModel(Base):
    __tablename__ = "ordering_order_items"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=new_id)
    tenant_id: Mapped[uuid.UUID] = mapped_column(Uuid, index=True)
    order_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("ordering_orders.id"), index=True)
    position: Mapped[int] = mapped_column(Integer)
    menu_item_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    name: Mapped[str] = mapped_column(String(200))
    quantity: Mapped[int] = mapped_column(Integer)
    base_price_minor: Mapped[int] = mapped_column(BigInteger)
    unit_price_minor: Mapped[int] = mapped_column(BigInteger)
    line_total_minor: Mapped[int] = mapped_column(BigInteger)
    tax_category: Mapped[str] = mapped_column(String(40))
    station_ids: Mapped[list[str]] = mapped_column(JSONB, default=list)
    special_instructions: Mapped[str | None] = mapped_column(String(200), nullable=True)
    status: Mapped[str] = mapped_column(String(20))
    preparing_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    ready_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    order: Mapped[OrderModel] = relationship(back_populates="items")
    modifiers: Mapped[list[OrderItemModifierModel]] = relationship(
        order_by="OrderItemModifierModel.position", lazy="selectin"
    )


class OrderItemModifierModel(Base):
    __tablename__ = "ordering_item_modifiers"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=new_id)
    tenant_id: Mapped[uuid.UUID] = mapped_column(Uuid, index=True)
    order_item_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("ordering_order_items.id"), index=True)
    position: Mapped[int] = mapped_column(Integer)
    modifier_group_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    group_name: Mapped[str] = mapped_column(String(200))
    modifier_option_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    name: Mapped[str] = mapped_column(String(200))
    price_delta_minor: Mapped[int] = mapped_column(BigInteger)


class OrderStatusHistoryModel(Base):
    __tablename__ = "ordering_status_history"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=new_id)
    tenant_id: Mapped[uuid.UUID] = mapped_column(Uuid, index=True)
    order_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("ordering_orders.id"), index=True)
    from_status: Mapped[str | None] = mapped_column(String(30), nullable=True)
    to_status: Mapped[str] = mapped_column(String(30))
    actor_type: Mapped[str] = mapped_column(String(20))
    actor_id: Mapped[str] = mapped_column(String(160))
    reason: Mapped[str | None] = mapped_column(String(200), nullable=True)
    details: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class OrderCounterModel(Base):
    """Per location per business day order-number counter (row-locked upsert)."""

    __tablename__ = "ordering_counters"

    location_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    business_date: Mapped[date] = mapped_column(Date, primary_key=True)
    tenant_id: Mapped[uuid.UUID] = mapped_column(Uuid, index=True)
    last_value: Mapped[int] = mapped_column(Integer)
