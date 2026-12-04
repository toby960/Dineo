"""Event envelope (CLAUDE.md §8) and transactional outbox."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import BigInteger, Boolean, DateTime, Index, Integer, String, Uuid
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, Session, mapped_column

from shared_kernel.clock import utcnow
from shared_kernel.correlation import get_causation_id, get_correlation_id
from shared_kernel.db import Base
from shared_kernel.ids import new_id

ActorType = Literal["customer", "staff", "system"]


class Actor(BaseModel):
    model_config = ConfigDict(frozen=True)
    type: ActorType
    id: str

    @classmethod
    def system(cls, name: str = "system") -> Actor:
        return cls(type="system", id=name)


class EventEnvelope(BaseModel):
    """Consumers must ignore unknown payload fields (forward compatibility)."""

    model_config = ConfigDict(frozen=True, extra="ignore")

    event_id: uuid.UUID
    event_type: str
    occurred_at: datetime
    tenant_id: uuid.UUID
    location_id: uuid.UUID | None
    aggregate_id: uuid.UUID
    aggregate_version: int = 1
    correlation_id: uuid.UUID | str
    causation_id: uuid.UUID | str | None = None
    actor: Actor
    payload: dict[str, Any] = Field(default_factory=dict)


class OutboxRecord(Base):
    __tablename__ = "platform_outbox"

    seq: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    event_id: Mapped[uuid.UUID] = mapped_column(Uuid, unique=True)
    event_type: Mapped[str] = mapped_column(String(120), index=True)
    tenant_id: Mapped[uuid.UUID] = mapped_column(Uuid, index=True)
    location_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)
    aggregate_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    envelope: Mapped[dict[str, Any]] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    dispatched_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    has_dead_letters: Mapped[bool] = mapped_column(Boolean, default=False)

    __table_args__ = (
        Index(
            "ix_platform_outbox_pending",
            "seq",
            postgresql_where=dispatched_at.is_(None),
        ),
    )


def build_event(
    event_type: str,
    *,
    tenant_id: uuid.UUID,
    location_id: uuid.UUID | None,
    aggregate_id: uuid.UUID,
    payload: BaseModel | dict[str, Any],
    actor: Actor,
    aggregate_version: int = 1,
) -> EventEnvelope:
    data = payload.model_dump(mode="json") if isinstance(payload, BaseModel) else payload
    return EventEnvelope(
        event_id=new_id(),
        event_type=event_type,
        occurred_at=utcnow(),
        tenant_id=tenant_id,
        location_id=location_id,
        aggregate_id=aggregate_id,
        aggregate_version=aggregate_version,
        correlation_id=get_correlation_id(),
        causation_id=get_causation_id(),
        actor=actor,
        payload=data,
    )


def publish(session: Session, envelope: EventEnvelope) -> EventEnvelope:
    """Write the event to the outbox in the caller's transaction.

    It is delivered only if the transaction commits (no phantom events on rollback).
    """
    session.add(
        OutboxRecord(
            event_id=envelope.event_id,
            event_type=envelope.event_type,
            tenant_id=envelope.tenant_id,
            location_id=envelope.location_id,
            aggregate_id=envelope.aggregate_id,
            envelope=envelope.model_dump(mode="json"),
        )
    )
    return envelope


def emit(
    session: Session,
    event_type: str,
    *,
    tenant_id: uuid.UUID,
    location_id: uuid.UUID | None,
    aggregate_id: uuid.UUID,
    payload: BaseModel | dict[str, Any],
    actor: Actor,
    aggregate_version: int = 1,
) -> EventEnvelope:
    """Convenience: build_event + publish."""
    return publish(
        session,
        build_event(
            event_type,
            tenant_id=tenant_id,
            location_id=location_id,
            aggregate_id=aggregate_id,
            payload=payload,
            actor=actor,
            aggregate_version=aggregate_version,
        ),
    )
