"""Outbox dispatcher with idempotent inbox, retry with backoff, and dead-lettering."""

from __future__ import annotations

import random
import traceback
import uuid
from collections.abc import Callable
from datetime import datetime, timedelta

from sqlalchemy import DateTime, Integer, String, Text, Uuid, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Mapped, Session, mapped_column, sessionmaker

from shared_kernel.clock import utcnow
from shared_kernel.correlation import set_causation_id, set_correlation_id
from shared_kernel.db import Base
from shared_kernel.events import EventEnvelope, OutboxRecord
from shared_kernel.logging import get_logger
from shared_kernel.registry import ModuleRegistry

log = get_logger("smartserve.dispatcher")


class InboxRecord(Base):
    """A consumer has processed an event. PK makes re-delivery a no-op."""

    __tablename__ = "platform_inbox"
    consumer: Mapped[str] = mapped_column(String(160), primary_key=True)
    event_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    processed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class DeliveryFailure(Base):
    __tablename__ = "platform_delivery_failures"
    consumer: Mapped[str] = mapped_column(String(160), primary_key=True)
    event_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    event_type: Mapped[str] = mapped_column(String(120))
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    last_error: Mapped[str] = mapped_column(Text, default="")
    next_attempt_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    dead_lettered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


EventSink = Callable[[EventEnvelope], None]


def _backoff(attempt: int) -> timedelta:
    base = min(2**attempt, 300)
    return timedelta(seconds=base + random.uniform(0, base / 2))  # noqa: S311 - jitter only


class Dispatcher:
    def __init__(
        self,
        registry: ModuleRegistry,
        factory: Callable[[], sessionmaker[Session]],
        *,
        max_attempts: int = 5,
        sinks: list[EventSink] | None = None,
    ) -> None:
        self.registry = registry
        self._factory = factory
        self.max_attempts = max_attempts
        self.sinks = sinks or []

    def dispatch_pending(self, batch_size: int = 100, max_rounds: int = 50) -> int:
        """Deliver undispatched outbox events. Returns number of events completed."""
        total = 0
        for _ in range(max_rounds):
            done = self._dispatch_batch(batch_size)
            total += done
            if done == 0:
                break
        return total

    def _dispatch_batch(self, batch_size: int) -> int:
        completed = 0
        with self._factory()() as outer:
            rows = (
                outer.execute(
                    select(OutboxRecord)
                    .where(OutboxRecord.dispatched_at.is_(None))
                    .order_by(OutboxRecord.seq)
                    .limit(batch_size)
                    .with_for_update(skip_locked=True)
                )
                .scalars()
                .all()
            )
            for row in rows:
                envelope = EventEnvelope.model_validate(row.envelope)
                settled, dead = self._deliver(envelope)
                if dead:
                    row.has_dead_letters = True
                if settled:
                    row.dispatched_at = utcnow()
                    completed += 1
                    for sink in self.sinks:
                        try:
                            sink(envelope)
                        except Exception:  # sinks are best-effort (realtime hints)
                            log.exception("event sink failed")
                row.attempts += 1
            outer.commit()
        return completed

    def _deliver(self, envelope: EventEnvelope) -> tuple[bool, bool]:
        """Run every consumer once. Returns (all settled, any dead-lettered)."""
        all_settled = True
        any_dead = False
        set_correlation_id(str(envelope.correlation_id))
        set_causation_id(str(envelope.event_id))
        try:
            for sub in self.registry.consumers_for(envelope.event_type):
                outcome = self._deliver_one(sub.consumer, sub.handler, envelope)
                if outcome == "pending":
                    all_settled = False
                elif outcome == "dead":
                    any_dead = True
        finally:
            set_causation_id(None)
            set_correlation_id(None)
        return all_settled, any_dead

    def _deliver_one(
        self,
        consumer: str,
        handler: Callable[[Session, EventEnvelope], None],
        envelope: EventEnvelope,
    ) -> str:
        """Returns "done", "pending" (will retry) or "dead" (dead-lettered)."""
        factory = self._factory()
        with factory() as s:
            failure = s.get(DeliveryFailure, (consumer, envelope.event_id))
            if failure is not None:
                if failure.dead_lettered_at is not None:
                    return "dead"
                if failure.next_attempt_at > utcnow():
                    return "pending"
        with factory() as s:
            try:
                inserted = s.execute(
                    pg_insert(InboxRecord)
                    .values(consumer=consumer, event_id=envelope.event_id, processed_at=utcnow())
                    .on_conflict_do_nothing()
                    .returning(InboxRecord.event_id)
                ).first()
                if inserted is None:
                    s.rollback()
                    return "done"  # duplicate delivery: already processed
                handler(s, envelope)
                s.commit()
                return "done"
            except Exception as exc:
                s.rollback()
                return "dead" if self._record_failure(consumer, envelope, exc) else "pending"

    def _record_failure(self, consumer: str, envelope: EventEnvelope, exc: Exception) -> bool:
        """Persist the failure. Returns True if the delivery is now dead-lettered."""
        with self._factory()() as s:
            failure = s.get(DeliveryFailure, (consumer, envelope.event_id))
            if failure is None:
                failure = DeliveryFailure(
                    consumer=consumer,
                    event_id=envelope.event_id,
                    event_type=envelope.event_type,
                    attempts=0,
                )
                s.add(failure)
            failure.attempts += 1
            failure.last_error = "".join(traceback.format_exception(exc))[-4000:]
            if failure.attempts >= self.max_attempts:
                failure.dead_lettered_at = utcnow()
                log.error(
                    "event dead-lettered",
                    extra={"ctx": {"consumer": consumer, "event_id": str(envelope.event_id)}},
                )
            else:
                failure.next_attempt_at = utcnow() + _backoff(failure.attempts)
                log.warning(
                    "event consumer failed; will retry",
                    extra={"ctx": {"consumer": consumer, "attempts": failure.attempts}},
                )
            dead = failure.dead_lettered_at is not None
            s.commit()
            return dead
