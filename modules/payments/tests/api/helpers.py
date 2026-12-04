"""Shared helpers for payments API tests."""

from __future__ import annotations

import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from shared_kernel.events import OutboxRecord


def outbox_events(
    db: Session, aggregate_id: uuid.UUID | str, event_type: str | None = None
) -> list[OutboxRecord]:
    db.rollback()  # fresh snapshot
    stmt = select(OutboxRecord).where(OutboxRecord.aggregate_id == uuid.UUID(str(aggregate_id)))
    if event_type:
        stmt = stmt.where(OutboxRecord.event_type == event_type)
    return list(db.execute(stmt.order_by(OutboxRecord.seq)).scalars())
