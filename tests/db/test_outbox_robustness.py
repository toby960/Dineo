"""Outbox + dispatcher under failure (CLAUDE.md §8, §11, §12.2, §12.6), on a private database.

Covers: no phantom events on rollback, concurrent dispatchers never double-deliver, crash
mid-delivery resumes exactly once, retry backoff growth and dead-lettering, no head-of-line
blocking behind retrying events, large backlog drain, and pool recovery after the database
drops every connection.
"""

from __future__ import annotations

import itertools
import os
import subprocess
import sys
import textwrap
import threading
import time
import uuid
from collections import Counter
from collections.abc import Callable
from datetime import timedelta

import pytest
from sqlalchemy import create_engine, func, select, text, update
from sqlalchemy.engine import Engine
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session, sessionmaker

from shared_kernel.clock import utcnow
from shared_kernel.db import make_engine
from shared_kernel.dispatcher import DeliveryFailure, Dispatcher, InboxRecord, _backoff
from shared_kernel.events import Actor, EventEnvelope, OutboxRecord, emit
from shared_kernel.registry import ModuleRegistry
from smartserve_api.migrate import ROOT

from .conftest import ADMIN_URL

pytestmark = pytest.mark.integration

Factory = Callable[[], sessionmaker[Session]]


def _emit_many(factory: Factory, event_type: str, n: int) -> list[uuid.UUID]:
    ids = []
    with factory()() as s:
        for _ in range(n):
            env = emit(
                s,
                event_type,
                tenant_id=uuid.uuid4(),
                location_id=None,
                aggregate_id=uuid.uuid4(),
                payload={"n": 1},
                actor=Actor.system(),
            )
            ids.append(env.event_id)
        s.commit()
    return ids


def _bulk_emit(engine: Engine, event_type: str, n: int) -> None:
    """Fast backlog: one INSERT ... SELECT building valid envelopes server-side."""
    with engine.begin() as c:
        c.execute(
            text(
                """
                insert into platform_outbox (event_id, event_type, tenant_id, location_id, aggregate_id,
                                             envelope, created_at, attempts, has_dead_letters)
                select e.id, cast(:et as varchar), e.t, null, e.a,
                       jsonb_build_object('event_id', e.id, 'event_type', cast(:et as text),
                         'occurred_at', now(), 'tenant_id', e.t, 'location_id', null, 'aggregate_id', e.a,
                         'aggregate_version', 1, 'correlation_id', gen_random_uuid(),
                         'causation_id', null, 'actor', jsonb_build_object('type','system','id','qa'),
                         'payload', '{}'::jsonb),
                       now(), 0, false
                from (select gen_random_uuid() id, gen_random_uuid() t, gen_random_uuid() a
                      from generate_series(1, :n)) e
                """
            ),
            {"et": event_type, "n": n},
        )


def _pending(factory: Factory) -> int:
    with factory()() as s:
        return s.scalar(select(func.count()).where(OutboxRecord.dispatched_at.is_(None))) or 0


def _drain(d: Dispatcher, **kw: int) -> int:
    total = 0
    while (n := d.dispatch_pending(**kw)) > 0:
        total += n
    return total


# -- atomicity ---------------------------------------------------------------------------


def test_flushed_then_rolled_back_event_is_never_delivered(platform_factory: Factory) -> None:
    seen: list[uuid.UUID] = []
    reg = ModuleRegistry()
    reg.subscribe("qa.phantom.v1", "qa.c", lambda _s, e: seen.append(e.event_id))
    with platform_factory()() as s:
        emit(
            s,
            "qa.phantom.v1",
            tenant_id=uuid.uuid4(),
            location_id=None,
            aggregate_id=uuid.uuid4(),
            payload={},
            actor=Actor.system(),
        )
        s.flush()  # row is physically written inside the transaction...
        s.rollback()  # ...and the business transaction fails afterwards
    Dispatcher(reg, platform_factory).dispatch_pending()
    assert seen == []
    assert _pending(platform_factory) == 0


# -- concurrency ---------------------------------------------------------------------------


def test_concurrent_dispatchers_never_double_deliver(platform_factory: Factory) -> None:
    n_events, n_workers = 600, 4
    calls: Counter[tuple[str, uuid.UUID]] = Counter()
    sink_calls: Counter[uuid.UUID] = Counter()
    lock = threading.Lock()

    def handler(name: str) -> Callable[[Session, EventEnvelope], None]:
        def _h(s: Session, env: EventEnvelope) -> None:
            time.sleep(0.0005)  # widen race windows
            with lock:
                calls[(name, env.event_id)] += 1

        return _h

    def sink(env: EventEnvelope) -> None:
        with lock:
            sink_calls[env.event_id] += 1

    reg = ModuleRegistry()
    reg.subscribe("qa.race.v1", "qa.race.a", handler("a"))
    reg.subscribe("qa.race.v1", "qa.race.b", handler("b"))
    ids = _emit_many(platform_factory, "qa.race.v1", n_events)
    errors: list[BaseException] = []

    def worker() -> None:
        d = Dispatcher(reg, platform_factory, sinks=[sink])
        try:
            for _ in range(200):
                d.dispatch_pending(batch_size=25, max_rounds=2)
                if _pending(platform_factory) == 0:
                    return
        except BaseException as exc:  # pragma: no cover - surfaced below
            errors.append(exc)

    threads = [threading.Thread(target=worker) for _ in range(n_workers)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=120)
    assert errors == []
    assert _pending(platform_factory) == 0
    assert len(calls) == 2 * n_events
    assert max(calls.values()) == 1, "a consumer handler ran twice for the same event"
    assert set(sink_calls) == set(ids) and max(sink_calls.values()) == 1
    with platform_factory()() as s:
        assert s.scalar(select(func.count()).select_from(InboxRecord)) == 2 * n_events


# -- crash recovery --------------------------------------------------------------------------

CRASH_SCRIPT = textwrap.dedent(
    """
    import os, sys
    from sqlalchemy import text
    from sqlalchemy.orm import sessionmaker
    from shared_kernel.db import make_engine
    from shared_kernel.dispatcher import Dispatcher
    from shared_kernel.registry import ModuleRegistry

    url, mode, crash_at = sys.argv[1], sys.argv[2], int(sys.argv[3])
    maker = sessionmaker(bind=make_engine(url), expire_on_commit=False)
    count = {"n": 0}

    def handler(s, env):
        s.execute(text("insert into qa_effects (event_id) values (:e)"), {"e": env.event_id})
        count["n"] += 1
        if mode == "in_handler" and count["n"] == crash_at:
            os._exit(17)  # dies with the consumer transaction open (never committed)

    def sink(env):
        if mode == "after_commit" and count["n"] == crash_at:
            os._exit(17)  # consumer committed, outbox row not yet marked dispatched

    reg = ModuleRegistry()
    reg.subscribe("qa.crash.v1", "qa.crash.effect", handler)
    Dispatcher(reg, lambda: maker, sinks=[sink]).dispatch_pending(batch_size=10)
    """
)


@pytest.mark.parametrize("mode", ["in_handler", "after_commit"])
def test_worker_crash_mid_delivery_resumes_exactly_once(
    platform_db: str, platform_engine: Engine, platform_factory: Factory, mode: str
) -> None:
    with platform_engine.begin() as c:
        c.execute(text("create table qa_effects (event_id uuid primary key)"))
    ids = _emit_many(platform_factory, "qa.crash.v1", 25)
    env = {
        **os.environ,
        "PYTHONPATH": os.pathsep.join(str(ROOT / p) for p in [".", "packages", "apps/api"]),
    }
    proc = subprocess.run(  # noqa: S603 - fixed interpreter and script
        [sys.executable, "-c", CRASH_SCRIPT, platform_db, mode, "4"],
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert proc.returncode == 17, proc.stderr[-2000:]
    assert _pending(platform_factory) == 25, "nothing may be marked dispatched by the crashed batch"

    def handler(s: Session, e: EventEnvelope) -> None:
        s.execute(text("insert into qa_effects (event_id) values (:e)"), {"e": e.event_id})

    reg = ModuleRegistry()
    reg.subscribe("qa.crash.v1", "qa.crash.effect", handler)
    _drain(Dispatcher(reg, platform_factory))
    with platform_engine.connect() as c:
        effects = [r[0] for r in c.execute(text("select event_id from qa_effects"))]
        failures = c.execute(text("select count(*) from platform_delivery_failures")).scalar_one()
    assert sorted(effects) == sorted(ids), "every event's effect must exist exactly once"
    assert failures == 0, "re-delivery must hit the inbox, not a duplicate-key failure"
    assert _pending(platform_factory) == 0


# -- retry, backoff, dead letter ---------------------------------------------------------------


def test_backoff_grows_exponentially_with_bounded_jitter() -> None:
    for attempt in range(1, 12):
        base = min(2**attempt, 300)
        for _ in range(50):
            delay = _backoff(attempt).total_seconds()
            assert base <= delay <= base * 1.5
    assert _backoff(20) <= timedelta(seconds=450)


def test_retries_with_growing_delay_then_dead_letters(platform_factory: Factory) -> None:
    calls = {"n": 0}

    def boom(_s: Session, _e: EventEnvelope) -> None:
        calls["n"] += 1
        raise RuntimeError("consumer down")

    reg = ModuleRegistry()
    reg.subscribe("qa.dlq.v1", "qa.dlq", boom)
    d = Dispatcher(reg, platform_factory, max_attempts=4)
    (eid,) = _emit_many(platform_factory, "qa.dlq.v1", 1)
    delays: list[float] = []
    for attempt in range(1, 5):
        before = utcnow()
        d.dispatch_pending()
        d.dispatch_pending()  # a second pass inside the backoff window must not retry
        assert calls["n"] == attempt
        with platform_factory()() as s:
            f = s.get(DeliveryFailure, ("qa.dlq", eid))
            assert f is not None and f.attempts == attempt and "consumer down" in f.last_error
            if attempt < 4:
                assert f.dead_lettered_at is None
                delays.append((f.next_attempt_at - before).total_seconds())
                f.next_attempt_at = utcnow() - timedelta(seconds=1)  # fast-forward
                s.commit()
            else:
                assert f.dead_lettered_at is not None
    assert all(b > a * 1.2 for a, b in itertools.pairwise(delays)), delays
    with platform_factory()() as s:
        row = s.execute(select(OutboxRecord).where(OutboxRecord.event_id == eid)).scalar_one()
        assert row.dispatched_at is not None and row.has_dead_letters
    d.dispatch_pending()
    assert calls["n"] == 4, "dead-lettered deliveries are not retried automatically"


def test_retrying_events_do_not_block_newer_events(platform_factory: Factory) -> None:
    """Head-of-line: a full batch of events in backoff must not stall everything behind it."""
    delivered: list[uuid.UUID] = []

    def boom(_s: Session, _e: EventEnvelope) -> None:
        raise RuntimeError("down")

    reg = ModuleRegistry()
    reg.subscribe("qa.hol.bad.v1", "qa.hol.bad", boom)
    reg.subscribe("qa.hol.good.v1", "qa.hol.good", lambda _s, e: delivered.append(e.event_id))
    d = Dispatcher(reg, platform_factory, max_attempts=5)
    _emit_many(platform_factory, "qa.hol.bad.v1", 12)
    d.dispatch_pending(batch_size=5)  # all 12 fail once and enter backoff
    good = _emit_many(platform_factory, "qa.hol.good.v1", 3)
    d.dispatch_pending(batch_size=5)
    assert delivered == good


def test_successful_retry_clears_its_failure_record(platform_factory: Factory) -> None:
    """LT-6: once a retry succeeds the failure row is removed, so "retrying" counts stay true."""
    calls: list[uuid.UUID] = []

    def flaky(_s: Session, e: EventEnvelope) -> None:
        calls.append(e.event_id)
        if len(calls) == 1:
            raise RuntimeError("transient")

    reg = ModuleRegistry()
    reg.subscribe("qa.flaky.v1", "qa.flaky", flaky)
    d = Dispatcher(reg, platform_factory, max_attempts=5)
    (event_id,) = _emit_many(platform_factory, "qa.flaky.v1", 1)
    d.dispatch_pending()
    with platform_factory()() as s:
        assert s.get(DeliveryFailure, ("qa.flaky", event_id)) is not None
        s.execute(update(DeliveryFailure).values(next_attempt_at=utcnow() - timedelta(seconds=1)))
        s.commit()
    d.dispatch_pending()
    with platform_factory()() as s:
        assert s.get(DeliveryFailure, ("qa.flaky", event_id)) is None
        assert s.get(InboxRecord, ("qa.flaky", event_id)) is not None
    assert calls == [event_id, event_id]


# -- throughput ------------------------------------------------------------------------------


def test_large_backlog_drains_completely(platform_engine: Engine, platform_factory: Factory) -> None:
    n = int(os.environ.get("QA_BACKLOG_EVENTS", "5000"))
    seen: Counter[uuid.UUID] = Counter()
    reg = ModuleRegistry()
    reg.subscribe("qa.bulk.v1", "qa.bulk", lambda _s, e: seen.update([e.event_id]))
    _bulk_emit(platform_engine, "qa.bulk.v1", n)
    d = Dispatcher(reg, platform_factory)
    start = time.perf_counter()
    done = _drain(d)
    elapsed = time.perf_counter() - start
    print(f"\nbacklog: {n} events drained in {elapsed:.2f}s = {n / elapsed:.0f} events/s")
    assert done == n and len(seen) == n and max(seen.values()) == 1
    assert _pending(platform_factory) == 0


# -- connections -------------------------------------------------------------------------------


def _terminate_backends(url: str) -> int:
    db = platform_db_name(url)
    admin = create_engine(ADMIN_URL, isolation_level="AUTOCOMMIT")
    with admin.connect() as c:
        n = c.execute(
            text(
                "select count(pg_terminate_backend(pid)) from pg_stat_activity "
                "where datname = :d and pid <> pg_backend_pid()"
            ),
            {"d": db},
        ).scalar_one()
    admin.dispose()
    return int(n)


def platform_db_name(url: str) -> str:
    from sqlalchemy.engine import make_url

    return str(make_url(url).database)


def test_pool_recovers_after_all_connections_are_killed(platform_db: str, platform_factory: Factory) -> None:
    """Simulates a DB restart/failover: every pooled connection dies server-side."""
    seen: list[uuid.UUID] = []
    reg = ModuleRegistry()
    reg.subscribe("qa.restart.v1", "qa.restart", lambda _s, e: seen.append(e.event_id))
    d = Dispatcher(reg, platform_factory)
    _emit_many(platform_factory, "qa.restart.v1", 3)
    d.dispatch_pending()
    assert _terminate_backends(platform_db) >= 1
    ids = _emit_many(platform_factory, "qa.restart.v1", 2)  # pre_ping replaces dead connections
    d.dispatch_pending()
    assert seen[-2:] == ids


def test_sessions_get_statement_lock_and_idle_timeouts(
    platform_db: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SMARTSERVE_DB_STATEMENT_TIMEOUT_MS", "300")
    monkeypatch.setenv("SMARTSERVE_DB_LOCK_TIMEOUT_MS", "200")
    engine = make_engine(platform_db)
    try:
        with engine.connect() as c:
            assert c.execute(text("show statement_timeout")).scalar_one() == "300ms"
            assert c.execute(text("show lock_timeout")).scalar_one() == "200ms"
            assert c.execute(text("show idle_in_transaction_session_timeout")).scalar_one() == "1min"
            with pytest.raises(OperationalError, match="statement timeout"):
                c.execute(text("select pg_sleep(2)"))
        # lock_timeout: a second session gives up instead of queueing behind a row lock
        with engine.connect() as holder, engine.connect() as waiter:
            holder.execute(text("create table if not exists qa_lock (id int primary key)"))
            holder.commit()
            holder.execute(text("insert into qa_lock values (1) on conflict do nothing"))
            holder.commit()
            holder.execute(text("select * from qa_lock where id = 1 for update"))
            start = time.perf_counter()
            with pytest.raises(OperationalError, match="lock timeout"):
                waiter.execute(text("update qa_lock set id = 1 where id = 1"))
            assert time.perf_counter() - start < 2
    finally:
        engine.dispose()
    assert engine.pool.size() == int(os.environ.get("SMARTSERVE_DB_POOL_SIZE", "20"))  # type: ignore[attr-defined]


# -- retention -------------------------------------------------------------------------------


def test_retention_purge_keeps_recent_undelivered_and_dead_lettered(platform_factory: Factory) -> None:
    from shared_kernel.dispatcher import purge_delivered
    from shared_kernel.idempotency import IdempotencyRecord

    reg = ModuleRegistry()
    reg.subscribe("qa.keep.v1", "qa.keep", lambda _s, _e: None)
    old_ok, old_dead, recent, undelivered = (
        _emit_many(platform_factory, "qa.keep.v1", 1)[0] for _ in range(4)
    )
    Dispatcher(reg, platform_factory).dispatch_pending()
    long_ago = utcnow() - timedelta(days=30)
    with platform_factory()() as s:
        s.execute(
            update(OutboxRecord)
            .where(OutboxRecord.event_id.in_([old_ok, old_dead]))
            .values(dispatched_at=long_ago)
        )
        s.execute(update(OutboxRecord).where(OutboxRecord.event_id == old_dead).values(has_dead_letters=True))
        s.execute(
            update(OutboxRecord)
            .where(OutboxRecord.event_id == undelivered)
            .values(dispatched_at=None, created_at=long_ago)
        )
        s.add(IdempotencyRecord(scope="qa", key="old-key-123", fingerprint="f", created_at=long_ago))
        s.add(IdempotencyRecord(scope="qa", key="new-key-123", fingerprint="f", created_at=utcnow()))
        s.commit()
        removed = purge_delivered(s)
        s.commit()
        left = set(s.scalars(select(OutboxRecord.event_id)).all())
        inbox = set(s.scalars(select(InboxRecord.event_id)).all())
        keys = set(s.scalars(select(IdempotencyRecord.key)).all())
    assert removed == {"outbox": 1, "inbox": 1, "idempotency_keys": 1}
    assert left == {old_dead, recent, undelivered}
    assert old_ok not in inbox and recent in inbox
    assert keys == {"new-key-123"}


# -- worker process ------------------------------------------------------------------------------


def test_worker_process_survives_connection_loss_and_stops_cleanly() -> None:
    """Real worker process: delivers, survives every connection being killed, exits on SIGTERM."""
    import signal

    from alembic import command

    from smartserve_api.migrate import alembic_config

    from .conftest import scratch_db

    with scratch_db("smartserve_qa_worker") as url:
        command.upgrade(alembic_config(url), "heads")
        engine = make_engine(url)
        maker = sessionmaker(bind=engine, expire_on_commit=False)
        env = {
            **os.environ,
            "SMARTSERVE_DATABASE_URL": url,
            "SMARTSERVE_ENVIRONMENT": "development",
            "PYTHONPATH": os.pathsep.join(
                str(ROOT / p) for p in [".", "packages", "apps/api", "apps/worker"]
            ),
        }
        proc = subprocess.Popen(
            [sys.executable, "-m", "smartserve_worker.main"],
            env=env,
            cwd=ROOT,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
        )
        try:

            def wait_drained(timeout: float = 20) -> bool:
                deadline = time.monotonic() + timeout
                while time.monotonic() < deadline:
                    if _pending(lambda: maker) == 0:
                        return True
                    time.sleep(0.2)
                return False

            _emit_many(lambda: maker, "qa.worker.v1", 3)  # no consumer: settles immediately
            assert wait_drained(), "worker did not drain the outbox"
            killed = _terminate_backends(url)
            _emit_many(lambda: maker, "qa.worker.v1", 3)
            assert wait_drained(), "worker did not recover after its connections were killed"
            proc.send_signal(signal.SIGTERM)
            assert proc.wait(timeout=15) == 0
        finally:
            if proc.poll() is None:
                proc.kill()
            out = proc.stdout.read() if proc.stdout else ""
            engine.dispose()
    assert killed >= 1
    assert "worker stopped" in out, out[-2000:]


def test_events_emitted_by_consumers_are_delivered_in_the_same_drain(platform_factory: Factory) -> None:
    """Chained events (kitchen -> ordering -> tasks) must not wait for the next poll."""
    seen: list[str] = []

    def first(s: Session, e: EventEnvelope) -> None:
        seen.append("first")
        emit(
            s,
            "qa.chain.second.v1",
            tenant_id=e.tenant_id,
            location_id=None,
            aggregate_id=e.aggregate_id,
            payload={},
            actor=Actor.system(),
        )

    reg = ModuleRegistry()
    reg.subscribe("qa.chain.first.v1", "qa.chain.a", first)
    reg.subscribe("qa.chain.second.v1", "qa.chain.b", lambda _s, _e: seen.append("second"))
    _emit_many(platform_factory, "qa.chain.first.v1", 1)
    Dispatcher(reg, platform_factory).dispatch_pending()
    assert seen == ["first", "second"]


def test_db_errors_do_not_leak_bound_parameters(platform_db: str) -> None:
    """SQLAlchemy must not append bound values (emails, hashes) to exception text / logs.

    Note: PostgreSQL itself still echoes values in some messages (invalid input syntax,
    unique-violation DETAIL "Key (email)=(...)"); that part needs log scrubbing (DB-P3).
    """
    from sqlalchemy.exc import DBAPIError

    secret = "leaky.person@example.com"
    engine = make_engine(platform_db)
    try:
        with engine.connect() as c, pytest.raises(DBAPIError) as info:
            c.execute(text("select cast(:v as text), 1 / 0"), {"v": secret})
    finally:
        engine.dispose()
    assert secret not in str(info.value)
    assert "hidden due to hide_parameters" in str(info.value)
