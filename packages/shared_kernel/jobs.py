"""Runs registered periodic jobs. Used by the worker and the API background thread."""

from __future__ import annotations

import time
from collections.abc import Callable

from sqlalchemy.orm import Session, sessionmaker

from shared_kernel.logging import get_logger
from shared_kernel.registry import ModuleRegistry

log = get_logger("smartserve.jobs")


class JobRunner:
    def __init__(self, registry: ModuleRegistry, factory: Callable[[], sessionmaker[Session]]) -> None:
        self.registry = registry
        self._factory = factory
        self._last_run: dict[str, float] = {}

    def run_due(self, force: bool = False) -> None:
        now = time.monotonic()
        for job in self.registry.jobs:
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
