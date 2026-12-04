"""Database primitives: declarative base, engine/session factory, FastAPI dependency."""

from __future__ import annotations

import os
import uuid
from collections.abc import Iterator
from datetime import datetime
from typing import Annotated, Any

from fastapi import Depends
from sqlalchemy import DateTime, MetaData, Uuid, create_engine
from sqlalchemy.engine import Engine
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column, sessionmaker

from shared_kernel.clock import utcnow
from shared_kernel.config import get_settings

NAMING_CONVENTION = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_N_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING_CONVENTION)


class TimestampMixin:
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class TenantScopedMixin:
    """Every tenant-owned row carries tenant_id. Repositories MUST filter by it."""

    tenant_id: Mapped[uuid.UUID] = mapped_column(Uuid, index=True)


_engine: Engine | None = None
_session_factory: sessionmaker[Session] | None = None


def _env_int(name: str, default: int) -> int:
    raw = os.environ.get(name)
    return int(raw) if raw not in (None, "") else default


def engine_options() -> dict[str, Any]:
    """Pool and server-side guard rails for application connections (not migrations).

    Tunable with environment variables (docs/operations/RUNBOOK.md, "Database connections"):
    - SMARTSERVE_DB_POOL_SIZE (20) + SMARTSERVE_DB_MAX_OVERFLOW (10) connections per process.
    - SMARTSERVE_DB_POOL_TIMEOUT_S (10): wait for a free pooled connection, then fail fast.
    - SMARTSERVE_DB_POOL_RECYCLE_S (1800): replace connections older than this.
    - SMARTSERVE_DB_CONNECT_TIMEOUT_S (5): TCP/connect timeout to PostgreSQL.
    - SMARTSERVE_DB_STATEMENT_TIMEOUT_MS (15000): cancel runaway statements.
    - SMARTSERVE_DB_LOCK_TIMEOUT_MS (5000): fail instead of queueing on a lock for ever.
    - SMARTSERVE_DB_IDLE_TX_TIMEOUT_MS (60000): kill sessions left idle inside a transaction.
    pool_pre_ping validates a connection on checkout, so a database restart costs at most
    one failed ping per stale connection instead of an error to the caller.
    """
    statement = _env_int("SMARTSERVE_DB_STATEMENT_TIMEOUT_MS", 15_000)
    lock = _env_int("SMARTSERVE_DB_LOCK_TIMEOUT_MS", 5_000)
    idle_tx = _env_int("SMARTSERVE_DB_IDLE_TX_TIMEOUT_MS", 60_000)
    return {
        # keep bound parameters (emails, names, password hashes) out of exception text/logs
        "hide_parameters": True,
        "pool_pre_ping": True,
        "pool_size": _env_int("SMARTSERVE_DB_POOL_SIZE", 20),
        "max_overflow": _env_int("SMARTSERVE_DB_MAX_OVERFLOW", 10),
        "pool_timeout": _env_int("SMARTSERVE_DB_POOL_TIMEOUT_S", 10),
        "pool_recycle": _env_int("SMARTSERVE_DB_POOL_RECYCLE_S", 1800),
        "connect_args": {
            "connect_timeout": _env_int("SMARTSERVE_DB_CONNECT_TIMEOUT_S", 5),
            "application_name": os.environ.get("SMARTSERVE_DB_APPLICATION_NAME", "smartserve"),
            "options": (
                f"-c statement_timeout={statement} -c lock_timeout={lock}"
                f" -c idle_in_transaction_session_timeout={idle_tx}"
            ),
        },
    }


def pool_capacity() -> int:
    """Connections one process may open (pool + overflow); used to size API admission control."""
    opts = engine_options()
    return int(opts["pool_size"]) + int(opts["max_overflow"])


def default_max_inflight() -> int:
    """Requests allowed in flight per API process.

    A request can briefly hold two connections (its own session plus an inline event dispatch),
    and the background dispatcher/jobs need a few; keep a reserve so checkout never times out.
    """
    return max(4, (pool_capacity() - 4) * 2 // 3)


def make_engine(url: str) -> Engine:
    return create_engine(url, **engine_options())


def get_engine() -> Engine:
    global _engine
    if _engine is None:
        _engine = make_engine(get_settings().database_url)
    return _engine


def configure_engine(url: str) -> Engine:
    """Point the process at a specific database (used by tests)."""
    global _engine, _session_factory
    if _engine is not None:
        _engine.dispose()
    _engine = make_engine(url)
    _session_factory = None
    return _engine


def session_factory() -> sessionmaker[Session]:
    global _session_factory
    if _session_factory is None:
        _session_factory = sessionmaker(bind=get_engine(), expire_on_commit=False)
    return _session_factory


def get_db() -> Iterator[Session]:
    """One transaction per request: commit on success, rollback on error.

    Declared with scope="function" so the commit happens BEFORE the response is sent.
    """
    session = session_factory()()
    try:
        yield session
        session.commit()
    except BaseException:
        session.rollback()
        raise
    finally:
        session.close()


DbSession = Annotated[Session, Depends(get_db, scope="function")]
