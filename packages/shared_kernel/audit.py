"""Append-only audit log for financial and permission-sensitive actions."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import BigInteger, DateTime, String, Uuid
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, Session, mapped_column

from shared_kernel.clock import utcnow
from shared_kernel.correlation import get_correlation_id
from shared_kernel.db import Base
from shared_kernel.events import Actor


class AuditRecord(Base):
    __tablename__ = "platform_audit_log"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    tenant_id: Mapped[uuid.UUID] = mapped_column(Uuid, index=True)
    location_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    actor_type: Mapped[str] = mapped_column(String(20))
    actor_id: Mapped[str] = mapped_column(String(160))  # module actor ids allow 160
    action: Mapped[str] = mapped_column(String(120), index=True)
    resource_type: Mapped[str] = mapped_column(String(60))
    resource_id: Mapped[str] = mapped_column(String(120))
    details: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    correlation_id: Mapped[str] = mapped_column(String(64))
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


def record_audit(
    session: Session,
    *,
    tenant_id: uuid.UUID,
    location_id: uuid.UUID | None,
    actor: Actor,
    action: str,
    resource_type: str,
    resource_id: uuid.UUID | str,
    details: dict[str, Any] | None = None,
) -> None:
    """Write in the caller's transaction. Never put secrets or card data in details."""
    session.add(
        AuditRecord(
            tenant_id=tenant_id,
            location_id=location_id,
            actor_type=actor.type,
            actor_id=actor.id,
            action=action,
            resource_type=resource_type,
            resource_id=str(resource_id),
            details=details or {},
            correlation_id=get_correlation_id(),
            occurred_at=utcnow(),
        )
    )
