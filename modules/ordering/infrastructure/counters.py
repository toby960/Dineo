"""Order-number allocation outside the request transaction (load test LT-4).

The per-location/day counter row is incremented by ONE autocommit statement on a small
dedicated connection pool, so its row lock is held for a single round trip instead of until the
submitting request commits (which serialized every submit of a location).

Consequences (documented in the README): numbers are unique per (location, business_date) and
increase in allocation order; a submit that rolls back after allocating leaves a gap. Idempotent
replays return the stored response, so they keep their number and never allocate again.

A separate pool (not the request pool) is used on purpose: a request already holds one request-
pool connection, so borrowing a second from the same pool could deadlock under load.
"""

from __future__ import annotations

import threading
import uuid
from datetime import date

from sqlalchemy import Engine, create_engine
from sqlalchemy.dialects.postgresql import insert as pg_insert

from modules.ordering.infrastructure.models import OrderCounterModel
from shared_kernel.db import get_engine

_lock = threading.Lock()
_engine: Engine | None = None
_engine_url: str | None = None


def _counter_engine() -> Engine:
    global _engine, _engine_url
    main = get_engine()
    url = main.url.render_as_string(hide_password=False)
    with _lock:
        if _engine is None or _engine_url != url:
            if _engine is not None:
                _engine.dispose()
            _engine = create_engine(
                main.url,
                isolation_level="AUTOCOMMIT",
                pool_size=2,
                max_overflow=8,
                pool_timeout=10,
                pool_pre_ping=True,
            )
            _engine_url = url
        return _engine


def allocate_order_number(tenant_id: uuid.UUID, location_id: uuid.UUID, day: date) -> int:
    stmt = (
        pg_insert(OrderCounterModel)
        .values(location_id=location_id, business_date=day, tenant_id=tenant_id, last_value=1)
        .on_conflict_do_update(
            index_elements=["location_id", "business_date"],
            set_={"last_value": OrderCounterModel.last_value + 1},
        )
        .returning(OrderCounterModel.last_value)
    )
    with _counter_engine().connect() as conn:  # autocommit: the row lock ends with the statement
        return int(conn.execute(stmt).scalar_one())
