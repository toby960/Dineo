"""Tables persistence. Tables prefixed `tables_`."""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Index, Integer, String, UniqueConstraint, Uuid, text
from sqlalchemy.orm import Mapped, mapped_column

from shared_kernel.clock import utcnow
from shared_kernel.db import Base, TimestampMixin
from shared_kernel.ids import new_id


class TableModel(TimestampMixin, Base):
    __tablename__ = "tables_tables"
    __table_args__ = (UniqueConstraint("location_id", "label"),)
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=new_id)
    tenant_id: Mapped[uuid.UUID] = mapped_column(Uuid, index=True)
    location_id: Mapped[uuid.UUID] = mapped_column(Uuid, index=True)
    label: Mapped[str] = mapped_column(String(40))
    capacity: Mapped[int] = mapped_column(Integer, default=4)
    status: Mapped[str] = mapped_column(String(40))
    status_changed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    # incremented on every lifecycle transition; used as event aggregate_version
    version: Mapped[int] = mapped_column(Integer, default=1)
    qr_token: Mapped[str] = mapped_column(String(100), unique=True)
    qr_rotated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    assistance_requested_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    assistance_reason: Mapped[str | None] = mapped_column(String(40), nullable=True)
    out_of_service_reason: Mapped[str | None] = mapped_column(String(200), nullable=True)
    # Most recent session (open, or closed but not yet cleared). Reset when the table
    # becomes AVAILABLE / OUT_OF_SERVICE. Use the session's status to know if it's open.
    current_session_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)


class TableSessionModel(Base):
    __tablename__ = "tables_sessions"
    __table_args__ = (
        # at most one OPEN session per table
        Index(
            "uq_tables_sessions_open_per_table",
            "table_id",
            unique=True,
            postgresql_where=text("status = 'OPEN'"),
        ),
    )
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=new_id)
    tenant_id: Mapped[uuid.UUID] = mapped_column(Uuid, index=True)
    location_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    table_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("tables_tables.id"), index=True)
    status: Mapped[str] = mapped_column(String(20))
    opened_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    close_reason: Mapped[str | None] = mapped_column(String(200), nullable=True)
    closed_by: Mapped[str | None] = mapped_column(String(160), nullable=True)


class SessionDeviceModel(Base):
    """Customer devices that joined a session (opaque random ids, no fingerprinting)."""

    __tablename__ = "tables_session_devices"
    __table_args__ = (
        UniqueConstraint("session_id", "device_id"),
        Index("ix_tables_session_devices_session_id_device_key_hash", "session_id", "device_key_hash"),
    )
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=new_id)
    tenant_id: Mapped[uuid.UUID] = mapped_column(Uuid, index=True)
    session_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("tables_sessions.id"), index=True)
    device_id: Mapped[str] = mapped_column(String(64))
    # SHA-256 (hex) of the browser's random device key; None for devices from older clients.
    device_key_hash: Mapped[str | None] = mapped_column(String(64), nullable=True, default=None)
    joined_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class StatusHistoryModel(Base):
    __tablename__ = "tables_status_history"
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=new_id)
    tenant_id: Mapped[uuid.UUID] = mapped_column(Uuid, index=True)
    table_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("tables_tables.id"), index=True)
    session_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    from_status: Mapped[str] = mapped_column(String(40))
    to_status: Mapped[str] = mapped_column(String(40))
    actor_type: Mapped[str] = mapped_column(String(20))
    actor_id: Mapped[str] = mapped_column(String(160))
    reason: Mapped[str | None] = mapped_column(String(200), nullable=True)
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
