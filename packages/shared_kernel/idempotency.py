"""Idempotency keys for retryable writes (order submit, payment initiation, ...).

The key row is inserted in the SAME transaction as the business change. A concurrent
request with the same key blocks on the unique index until the first commits, then
replays the stored response. If the first transaction rolls back, the key is freed.
"""

from __future__ import annotations

import hashlib
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import BigInteger, DateTime, Integer, String, UniqueConstraint, select
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Mapped, Session, mapped_column

from shared_kernel.clock import utcnow
from shared_kernel.db import Base
from shared_kernel.errors import Conflict, ValidationFailed


class IdempotencyRecord(Base):
    __tablename__ = "platform_idempotency_keys"
    __table_args__ = (UniqueConstraint("scope", "key"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    scope: Mapped[str] = mapped_column(String(200))
    key: Mapped[str] = mapped_column(String(200))
    fingerprint: Mapped[str] = mapped_column(String(64))
    status_code: Mapped[int | None] = mapped_column(Integer, nullable=True)
    response: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


@dataclass(frozen=True)
class IdempotentResult:
    body: dict[str, Any]
    status_code: int
    replayed: bool


def fingerprint(data: str | bytes) -> str:
    raw = data.encode() if isinstance(data, str) else data
    return hashlib.sha256(raw).hexdigest()


def validate_key(key: str | None) -> str:
    if not key or not (8 <= len(key) <= 200):
        raise ValidationFailed(
            "Idempotency-Key header is required (8-200 chars)", code="IDEMPOTENCY_KEY_REQUIRED"
        )
    return key


def key_seen(session: Session, *, scope: str, key: str) -> bool:
    """True if this (scope, key) was already used. Lets a caller skip side effects that must
    only happen for a fresh request; run_idempotent still decides replay/reuse/in-progress."""
    return (
        session.execute(
            select(IdempotencyRecord.id).where(IdempotencyRecord.scope == scope, IdempotencyRecord.key == key)
        ).first()
        is not None
    )


def run_idempotent(
    session: Session,
    *,
    scope: str,
    key: str,
    request_fingerprint: str,
    compute: Callable[[], dict[str, Any]],
    status_code: int = 201,
) -> IdempotentResult:
    key = validate_key(key)
    inserted = session.execute(
        pg_insert(IdempotencyRecord)
        .values(scope=scope, key=key, fingerprint=request_fingerprint, created_at=utcnow())
        .on_conflict_do_nothing(index_elements=["scope", "key"])
        .returning(IdempotencyRecord.id)
    ).first()
    if inserted is None:
        existing = session.execute(
            select(IdempotencyRecord).where(IdempotencyRecord.scope == scope, IdempotencyRecord.key == key)
        ).scalar_one()
        if existing.fingerprint != request_fingerprint:
            raise ValidationFailed(
                "Idempotency-Key was already used with a different request",
                code="IDEMPOTENCY_KEY_REUSED",
            )
        if existing.response is None or existing.status_code is None:
            raise Conflict("Request with this Idempotency-Key is in progress", code="IDEMPOTENCY_IN_PROGRESS")
        return IdempotentResult(existing.response, existing.status_code, replayed=True)
    body = compute()
    record = session.get(IdempotencyRecord, inserted[0])
    if record is None:  # inserted in this transaction; absence means the session was tampered with
        raise RuntimeError("idempotency record vanished inside its own transaction")
    record.response = body
    record.status_code = status_code
    return IdempotentResult(body, status_code, replayed=False)
