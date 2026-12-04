from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import Boolean, DateTime, ForeignKey, Index, Integer, String, UniqueConstraint, Uuid, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from shared_kernel.db import Base, TenantScopedMixin, TimestampMixin
from shared_kernel.ids import new_id


class StationModel(TenantScopedMixin, TimestampMixin, Base):
    __tablename__ = "kitchen_stations"
    __table_args__ = (
        UniqueConstraint("location_id", "name"),
        Index(
            "ix_kitchen_stations_one_default",
            "location_id",
            unique=True,
            postgresql_where=text("is_default"),
        ),
    )
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=new_id)
    location_id: Mapped[uuid.UUID] = mapped_column(Uuid, index=True)
    name: Mapped[str] = mapped_column(String(100))
    is_default: Mapped[bool] = mapped_column(Boolean, default=False)
    sort: Mapped[int] = mapped_column(Integer, default=0)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)


class KitchenOrderModel(TenantScopedMixin, TimestampMixin, Base):
    """Kitchen's own projection of an order's lifecycle facts.

    One row per order, created by whichever order event arrives first. It makes consumers
    idempotent and order-independent (e.g. order.accepted before order.submitted) and is the
    per-order lock that serialises station actions.
    """

    __tablename__ = "kitchen_orders"
    order_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    location_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    order_number: Mapped[str | None] = mapped_column(String(40), nullable=True)
    table_label: Mapped[str | None] = mapped_column(String(60), nullable=True)
    table_session_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    requires_acceptance: Mapped[bool] = mapped_column(Boolean, default=False)
    submitted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    accepted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    rejected_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    cancelled_item_ids: Mapped[list[Any]] = mapped_column(JSONB, default=list)
    served_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class TicketModel(TenantScopedMixin, TimestampMixin, Base):
    __tablename__ = "kitchen_tickets"
    __table_args__ = (
        UniqueConstraint("order_id", "station_id"),
        # KDS snapshot reads only live tickets; partial indexes stay small however long history gets
        Index(
            "ix_kitchen_tickets_active",
            "tenant_id",
            "location_id",
            "priority",
            "queued_at",
            postgresql_where=text(
                "(status)::text = ANY (ARRAY['QUEUED'::text, 'IN_PROGRESS'::text, 'READY'::text])"
            ),
        ),
        Index(
            "ix_kitchen_tickets_recent",
            "tenant_id",
            "location_id",
            "updated_at",
            postgresql_where=text("(status)::text = ANY (ARRAY['BUMPED'::text, 'VOID'::text])"),
        ),
    )
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=new_id)
    location_id: Mapped[uuid.UUID] = mapped_column(Uuid, index=True)
    order_id: Mapped[uuid.UUID] = mapped_column(Uuid, index=True)
    order_number: Mapped[str] = mapped_column(String(40))
    table_label: Mapped[str | None] = mapped_column(String(60), nullable=True)
    station_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("kitchen_stations.id"), index=True)
    status: Mapped[str] = mapped_column(String(30))
    priority: Mapped[int] = mapped_column(Integer, default=0)
    queued_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    accepted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    ready_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    bumped_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    recalled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    served_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    voided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class TicketItemModel(TenantScopedMixin, TimestampMixin, Base):
    __tablename__ = "kitchen_ticket_items"
    __table_args__ = (UniqueConstraint("ticket_id", "order_item_id"),)
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=new_id)
    ticket_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("kitchen_tickets.id"), index=True)
    order_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    order_item_id: Mapped[uuid.UUID] = mapped_column(Uuid, index=True)
    position: Mapped[int] = mapped_column(Integer, default=0)
    name: Mapped[str] = mapped_column(String(200))
    quantity: Mapped[int] = mapped_column(Integer)
    modifiers: Mapped[list[Any]] = mapped_column(JSONB, default=list)
    special_instructions: Mapped[str | None] = mapped_column(String(200), nullable=True)
    status: Mapped[str] = mapped_column(String(20))
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    ready_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    voided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
