from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import DateTime, ForeignKey, Index, String, UniqueConstraint, Uuid, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from shared_kernel.clock import utcnow
from shared_kernel.db import Base, TenantScopedMixin, TimestampMixin
from shared_kernel.ids import new_id


class TaskModel(TenantScopedMixin, TimestampMixin, Base):
    __tablename__ = "tasks_tasks"
    __table_args__ = (
        UniqueConstraint("tenant_id", "dedup_key"),
        Index(
            "ix_tasks_tasks_open",
            "tenant_id",
            "location_id",
            "created_at",
            postgresql_where=text(
                "(status)::text = ANY (ARRAY['OPEN'::text, 'ACKNOWLEDGED'::text, 'IN_PROGRESS'::text])"
            ),
        ),
    )
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=new_id)
    location_id: Mapped[uuid.UUID] = mapped_column(Uuid, index=True)
    kind: Mapped[str] = mapped_column(String(30))
    status: Mapped[str] = mapped_column(String(20))
    title: Mapped[str] = mapped_column(String(200))
    notes: Mapped[str] = mapped_column(String(500), default="")
    table_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    table_label: Mapped[str | None] = mapped_column(String(60), nullable=True)
    table_session_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    order_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    assigned_to: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    dedup_key: Mapped[str] = mapped_column(String(200))
    created_by: Mapped[str] = mapped_column(String(160))
    completed_by: Mapped[str | None] = mapped_column(String(160), nullable=True)
    acknowledged_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class TaskEventModel(TenantScopedMixin, Base):
    """Append-only history: created, assigned, claimed, released, reassigned, started, completed..."""

    __tablename__ = "tasks_task_events"
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=new_id)
    task_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("tasks_tasks.id"), index=True)
    action: Mapped[str] = mapped_column(String(40))
    actor: Mapped[str] = mapped_column(String(160))
    from_status: Mapped[str | None] = mapped_column(String(20), nullable=True)
    to_status: Mapped[str | None] = mapped_column(String(20), nullable=True)
    assigned_to: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    details: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class TaskMarkerModel(Base):
    """Facts that suppress stale task creation under late/out-of-order events.

    e.g. "serve:{order_id}" when order.served arrives before order.ready, or
    "table_available:{table_id}" with the latest availability time.
    """

    __tablename__ = "tasks_markers"
    tenant_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    key: Mapped[str] = mapped_column(String(200), primary_key=True)
    reason: Mapped[str] = mapped_column(String(120))
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
