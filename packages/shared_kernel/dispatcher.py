"""Outbox dispatcher with idempotent inbox, retry with backoff, and dead-lettering."""

from __future__ import annotations

import random
import traceback
import uuid
from collections.abc import Callable
from datetime import datetime, timedelta

from sqlalchemy import DateTime, Index, Integer, String, Text, Uuid, delete, select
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

    __table_args__ = (
        # the dispatcher's poll query looks up live (not dead-lettered) failures by event_id
        Index(
            "ix_platform_delivery_failures_live",
            "event_id",
            postgresql_where=dead_lettered_at.is_(None),
        ),
    )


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
            done, fetched = self._dispatch_batch(batch_size)
            total += done
            # Keep going until a poll finds nothing: consumers may have emitted follow-up
            # events, and events that just failed are backing off and excluded from the next
            # poll, so every round makes progress and newer events are never stuck behind them.
            if fetched == 0:
                break
        return total

    def _dispatch_batch(self, batch_size: int) -> tuple[int, int]:
        """Deliver one batch. Returns (events completed, events fetched)."""
        completed = 0
        factory = self._factory()
        with factory() as outer, factory() as work:
            # Skip events whose failed consumer is still backing off, so a batch full of
            # retrying events can never stall newer events behind it (head-of-line blocking).
            backing_off = (
                select(DeliveryFailure.event_id)
                .where(
                    DeliveryFailure.event_id == OutboxRecord.event_id,
                    DeliveryFailure.dead_lettered_at.is_(None),
                    DeliveryFailure.next_attempt_at > utcnow(),
                )
                .exists()
            )
            rows = (
                outer.execute(
                    select(OutboxRecord)
                    .where(OutboxRecord.dispatched_at.is_(None), ~backing_off)
                    .order_by(OutboxRecord.seq)
                    .limit(batch_size)
                    .with_for_update(skip_locked=True, of=OutboxRecord)
                )
                .scalars()
                .all()
            )
            if not rows:
                return 0, 0
            failures: dict[tuple[str, uuid.UUID], tuple[datetime | None, datetime]] = {
                (c, e): (dead, nxt)
                for c, e, dead, nxt in outer.execute(
                    select(
                        DeliveryFailure.consumer,
                        DeliveryFailure.event_id,
                        DeliveryFailure.dead_lettered_at,
                        DeliveryFailure.next_attempt_at,
                    ).where(DeliveryFailure.event_id.in_([r.event_id for r in rows]))
                )
            }
            for row in rows:
                envelope = EventEnvelope.model_validate(row.envelope)
                settled, dead = self._deliver(envelope, work, failures)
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
        return completed, len(rows)

    def _deliver(
        self,
        envelope: EventEnvelope,
        work: Session,
        failures: dict[tuple[str, uuid.UUID], tuple[datetime | None, datetime]],
    ) -> tuple[bool, bool]:
        """Run every consumer once. Returns (all settled, any dead-lettered)."""
        all_settled = True
        any_dead = False
        set_correlation_id(str(envelope.correlation_id))
        set_causation_id(str(envelope.event_id))
        try:
            for sub in self.registry.consumers_for(envelope.event_type):
                outcome = self._deliver_one(
                    sub.consumer, sub.handler, envelope, work, failures.get((sub.consumer, envelope.event_id))
                )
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
        s: Session,
        failure: tuple[datetime | None, datetime] | None,
    ) -> str:
        """Returns "done", "pending" (will retry) or "dead" (dead-lettered).

        Each consumer runs in its own transaction on the batch's work session; the identity
        map is cleared afterwards so no consumer ever sees objects cached by another.
        """
        if failure is not None:
            dead_at, next_at = failure
            if dead_at is not None:
                return "dead"
            if next_at > utcnow():
                return "pending"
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
            if failure is not None:  # a retry succeeded: it is no longer "retrying" (LT-6)
                s.execute(
                    delete(DeliveryFailure).where(
                        DeliveryFailure.consumer == consumer,
                        DeliveryFailure.event_id == envelope.event_id,
                    )
                )
            s.commit()
            return "done"
        except Exception as exc:
            s.rollback()
            return "dead" if self._record_failure(consumer, envelope, exc) else "pending"
        finally:
            s.expunge_all()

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


def purge_delivered(
    session: Session,
    *,
    outbox_retention: timedelta = timedelta(days=14),
    idempotency_retention: timedelta = timedelta(days=7),
    batch: int = 5000,
) -> dict[str, int]:
    """Retention for platform plumbing tables (envelopes can contain personal data).

    Deletes fully delivered outbox rows (never ones with dead letters), their inbox rows,
    and expired idempotency keys, older than the retention windows. An inbox row is only
    needed while its outbox row could still be re-delivered, so both go together.
    Bounded per call; runs as a periodic job (shared_kernel.jobs).
    """
    now = utcnow()
    cutoff = now - outbox_retention
    victims = (
        select(OutboxRecord.seq)
        .where(
            OutboxRecord.dispatched_at.is_not(None),
            OutboxRecord.dispatched_at < cutoff,
            OutboxRecord.has_dead_letters.is_(False),
        )
        .order_by(OutboxRecord.seq)
        .limit(batch)
    )
    removed = (
        session.execute(
            delete(OutboxRecord).where(OutboxRecord.seq.in_(victims)).returning(OutboxRecord.event_id)
        )
        .scalars()
        .all()
    )
    inbox = 0
    if removed:
        inbox = len(
            session.execute(
                delete(InboxRecord).where(InboxRecord.event_id.in_(removed)).returning(InboxRecord.event_id)
            ).all()
        )
    from shared_kernel.idempotency import IdempotencyRecord  # platform table, same retention job

    keys = session.execute(
        delete(IdempotencyRecord)
        .where(
            IdempotencyRecord.id.in_(
                select(IdempotencyRecord.id)
                .where(IdempotencyRecord.created_at < now - idempotency_retention)
                .limit(batch)
            )
        )
        .returning(IdempotencyRecord.id)
    ).all()
    return {"outbox": len(removed), "inbox": inbox, "idempotency_keys": len(keys)}
