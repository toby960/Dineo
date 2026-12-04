"""Fixtures for database/migration QA: private throwaway databases per test.

These tests never touch the shared session database's alembic state; each one that
migrates, downgrades or floods the outbox gets its own database and drops it afterwards.
"""

from __future__ import annotations

import os
import uuid
from collections.abc import Callable, Iterator
from contextlib import contextmanager

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine, make_url
from sqlalchemy.orm import Session, sessionmaker

from shared_kernel.db import make_engine
from smartserve_api.migrate import alembic_config

ADMIN_URL = os.environ.get(
    "SMARTSERVE_TEST_DATABASE_URL",
    "postgresql+psycopg://smartserve:smartserve@localhost:55432/smartserve",
)


def create_scratch_db(prefix: str = "smartserve_qa") -> str:
    name = f"{prefix}_{uuid.uuid4().hex[:10]}"
    admin = create_engine(ADMIN_URL, isolation_level="AUTOCOMMIT")
    with admin.connect() as c:
        c.execute(text(f'CREATE DATABASE "{name}"'))
    admin.dispose()
    return make_url(ADMIN_URL).set(database=name).render_as_string(hide_password=False)


def drop_scratch_db(url: str) -> None:
    name = make_url(url).database
    admin = create_engine(ADMIN_URL, isolation_level="AUTOCOMMIT")
    with admin.connect() as c:
        c.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
    admin.dispose()


@contextmanager
def scratch_db(prefix: str = "smartserve_qa") -> Iterator[str]:
    url = create_scratch_db(prefix)
    try:
        yield url
    finally:
        if not os.environ.get("SMARTSERVE_KEEP_TEST_DB"):
            drop_scratch_db(url)


@pytest.fixture
def empty_db() -> Iterator[str]:
    with scratch_db() as url:
        yield url


@pytest.fixture
def alembic_cfg(empty_db: str) -> Config:
    return alembic_config(empty_db)


@pytest.fixture
def platform_db() -> Iterator[str]:
    """A database with only the platform branch (outbox/inbox/failures) migrated."""
    with scratch_db("smartserve_qa_outbox") as url:
        command.upgrade(alembic_config(url), "platform@head")
        yield url


@pytest.fixture
def platform_engine(platform_db: str) -> Iterator[Engine]:
    engine = make_engine(platform_db)
    try:
        yield engine
    finally:
        engine.dispose()


@pytest.fixture
def platform_factory(platform_engine: Engine) -> Callable[[], sessionmaker[Session]]:
    maker = sessionmaker(bind=platform_engine, expire_on_commit=False)
    return lambda: maker


@contextmanager
def use_database(url: str) -> Iterator[None]:
    """Temporarily point the process-wide engine (and therefore the app) at another DB."""
    from shared_kernel import db as dbmod

    previous = dbmod.get_engine().url.render_as_string(hide_password=False)
    dbmod.configure_engine(url)
    try:
        yield
    finally:
        dbmod.configure_engine(previous)
