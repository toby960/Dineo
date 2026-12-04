"""Runs registered periodic jobs. Used by the worker and the API background thread."""

from __future__ import annotations

import os
import time
from collections.abc import Callable
from datetime import timedelta

from sqlalchemy.orm import Session, sessionmaker

from shared_kernel.logging import get_logger
from shared_kernel.registry import Job, ModuleRegistry

log = get_logger("smartserve.jobs")


def _purge_platform_tables(session: Session) -> None:
    """Hourly retention purge of outbox/inbox/idempotency rows (see dispatcher.purge_delivered).

    Off in the test environment (tests move the clock and inspect the outbox) unless
    SMARTSERVE_RETENTION_PURGE=on; SMARTSERVE_RETENTION_PURGE=off disables it anywhere.
    """
    from shared_kernel.config import get_settings
    from shared_kernel.dispatcher import purge_delivered

    mode = os.environ.get("SMARTSERVE_RETENTION_PURGE", "")
    if mode == "off" or (mode != "on" and get_settings().environment == "test"):
        return

    days = int(os.environ.get("SMARTSERVE_OUTBOX_RETENTION_DAYS", "14"))
    key_days = int(os.environ.get("SMARTSERVE_IDEMPOTENCY_RETENTION_DAYS", "7"))
    removed = purge_delivered(
        session, outbox_retention=timedelta(days=days), idempotency_retention=timedelta(days=key_days)
    )
    if any(removed.values()):
        log.info("platform retention purge", extra={"ctx": removed})


PLATFORM_JOBS = [Job("platform.retention_purge", 3600.0, _purge_platform_tables)]


class JobRunner:
    def __init__(self, registry: ModuleRegistry, factory: Callable[[], sessionmaker[Session]]) -> None:
        self.registry = registry
        self._factory = factory
        self._last_run: dict[str, float] = {}

    def run_due(self, force: bool = False) -> None:
        now = time.monotonic()
        for job in [*PLATFORM_JOBS, *self.registry.jobs]:
            last = self._last_run.get(job.name)
            if not force and last is not None and now - last < job.interval_seconds:
                continue
            self._last_run[job.name] = now
            with self._factory()() as s:
                try:
                    job.run(s)
                    s.commit()
                except Exception:
                    s.rollback()
                    log.exception("periodic job failed", extra={"ctx": {"job": job.name}})
