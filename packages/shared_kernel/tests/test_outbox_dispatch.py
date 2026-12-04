"""Integration: outbox atomicity, idempotent consumers, retry and dead-letter, idempotency keys."""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from shared_kernel.db import session_factory
from shared_kernel.dispatcher import DeliveryFailure, Dispatcher, InboxRecord
from shared_kernel.errors import ValidationFailed
from shared_kernel.events import Actor, EventEnvelope, OutboxRecord, emit
from shared_kernel.idempotency import fingerprint, run_idempotent
from shared_kernel.registry import ModuleRegistry

pytestmark = pytest.mark.integration


def _emit(s: Session, event_type: str = "test.happened.v1") -> uuid.UUID:
    env = emit(
        s,
        event_type,
        tenant_id=uuid.uuid4(),
        location_id=None,
        aggregate_id=uuid.uuid4(),
        payload={"x": 1},
        actor=Actor.system(),
    )
    return env.event_id


def _isolated_dispatcher(event_type: str, handler: Any, max_attempts: int = 3) -> Dispatcher:
    reg = ModuleRegistry()
    reg.subscribe(event_type, f"test.{uuid.uuid4().hex[:6]}", handler)
    return Dispatcher(reg, session_factory, max_attempts=max_attempts)


def test_rolled_back_transaction_publishes_nothing(database_url: str) -> None:
    with session_factory()() as s:
        eid = _emit(s)
        s.rollback()
    with session_factory()() as s:
        assert s.execute(select(OutboxRecord).where(OutboxRecord.event_id == eid)).first() is None


def test_event_delivered_once_even_if_redelivered(database_url: str) -> None:
    et = f"test.once.{uuid.uuid4().hex[:6]}.v1"
    seen: list[uuid.UUID] = []

    def handler(_: Session, env: EventEnvelope) -> None:
        seen.append(env.event_id)

    d = _isolated_dispatcher(et, handler)
    with session_factory()() as s:
        eid = _emit(s, et)
        s.commit()
    d.dispatch_pending()
    # simulate re-delivery (e.g. worker crashed before marking dispatched)
    with session_factory()() as s:
        row = s.execute(select(OutboxRecord).where(OutboxRecord.event_id == eid)).scalar_one()
        row.dispatched_at = None
        s.commit()
    d.dispatch_pending()
    assert seen == [eid]


def test_failing_consumer_retries_then_dead_letters(database_url: str) -> None:
    et = f"test.fail.{uuid.uuid4().hex[:6]}.v1"
    calls = {"n": 0}

    def handler(s: Session, env: EventEnvelope) -> None:
        calls["n"] += 1
        raise RuntimeError("boom")

    d = _isolated_dispatcher(et, handler, max_attempts=2)
    with session_factory()() as s:
        eid = _emit(s, et)
        s.commit()
    d.dispatch_pending()
    with session_factory()() as s:
        f = s.execute(select(DeliveryFailure).where(DeliveryFailure.event_id == eid)).scalar_one()
        assert f.attempts == 1 and f.dead_lettered_at is None
        f.next_attempt_at = f.next_attempt_at.replace(year=2000)  # make retry due now
        s.commit()
    d.dispatch_pending()
    with session_factory()() as s:
        f = s.execute(select(DeliveryFailure).where(DeliveryFailure.event_id == eid)).scalar_one()
        assert f.dead_lettered_at is not None
        row = s.execute(select(OutboxRecord).where(OutboxRecord.event_id == eid)).scalar_one()
        assert row.dispatched_at is not None and row.has_dead_letters
        assert s.execute(select(InboxRecord).where(InboxRecord.event_id == eid)).first() is None
    assert calls["n"] == 2


def test_handler_failure_rolls_back_its_writes(database_url: str) -> None:
    et = f"test.rb.{uuid.uuid4().hex[:6]}.v1"

    def handler(s: Session, env: EventEnvelope) -> None:
        _emit(s, "test.side_effect.v1")  # must not survive the failure
        raise RuntimeError("fail after write")

    d = _isolated_dispatcher(et, handler)
    with session_factory()() as s:
        _emit(s, et)
        s.commit()
        before = s.query(OutboxRecord).count()
    d.dispatch_pending()
    with session_factory()() as s:
        assert s.query(OutboxRecord).count() == before


def test_idempotency_replays_and_rejects_mismatch(database_url: str) -> None:
    scope = f"test:{uuid.uuid4()}"
    calls = {"n": 0}

    def compute() -> dict[str, Any]:
        calls["n"] += 1
        return {"id": calls["n"]}

    with session_factory()() as s:
        r1 = run_idempotent(
            s, scope=scope, key="key-12345", request_fingerprint=fingerprint("a"), compute=compute
        )
        s.commit()
    with session_factory()() as s:
        r2 = run_idempotent(
            s, scope=scope, key="key-12345", request_fingerprint=fingerprint("a"), compute=compute
        )
        assert r2.replayed and r2.body == r1.body
        with pytest.raises(ValidationFailed):
            run_idempotent(
                s, scope=scope, key="key-12345", request_fingerprint=fingerprint("b"), compute=compute
            )
    assert calls["n"] == 1
