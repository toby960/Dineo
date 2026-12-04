"""Worker process: drains the outbox and runs periodic jobs.

Run with SMARTSERVE_BACKGROUND_DISPATCH=false on the API when using a dedicated worker.
Note: realtime SSE hints are emitted by whichever process dispatches; with a separate worker,
the API's SSE clients fall back to their periodic snapshot refresh (documented limitation).
"""

from __future__ import annotations

import os
import signal
import time

from shared_kernel.config import get_settings
from shared_kernel.db import session_factory
from shared_kernel.dispatcher import Dispatcher
from shared_kernel.jobs import JobRunner
from shared_kernel.logging import configure_logging, get_logger
from shared_kernel.realtime import realtime_sinks
from smartserve_api.modules import build_registry

log = get_logger("smartserve.worker")


# The worker needs at most 3 connections (outbox batch + consumer work + failure record),
# so it must not reserve the API-sized pool. Explicit environment values still win.
os.environ.setdefault("SMARTSERVE_DB_POOL_SIZE", "3")
os.environ.setdefault("SMARTSERVE_DB_MAX_OVERFLOW", "2")
os.environ.setdefault("SMARTSERVE_DB_APPLICATION_NAME", "smartserve-worker")

IDLE_SLEEP_S = 0.25
MAX_ERROR_SLEEP_S = 10.0


def main() -> None:
    settings = get_settings()
    configure_logging(json_logs=settings.log_json)
    registry = build_registry()
    if settings.effective_realtime_fanout != "postgres":
        log.warning("worker dispatching with local realtime fan-out: live screens get no hints")
    dispatcher = Dispatcher(
        registry,
        session_factory,
        max_attempts=settings.outbox_max_attempts,
        sinks=realtime_sinks(settings.effective_realtime_fanout),
    )
    jobs = JobRunner(registry, session_factory)
    running = True

    def _stop(*_: object) -> None:
        nonlocal running
        running = False

    signal.signal(signal.SIGTERM, _stop)
    signal.signal(signal.SIGINT, _stop)
    log.info("worker started", extra={"ctx": {"modules": registry.modules}})
    errors = 0
    while running:
        try:
            n = dispatcher.dispatch_pending()
            jobs.run_due()
            errors = 0
        except Exception:
            # e.g. database restart: back off instead of spinning; pool_pre_ping replaces
            # dead connections once the database is back
            errors += 1
            log.exception("worker iteration failed", extra={"ctx": {"consecutive_errors": errors}})
            n = 0
        if n == 0:
            delay = IDLE_SLEEP_S if errors == 0 else min(IDLE_SLEEP_S * 2**errors, MAX_ERROR_SLEEP_S)
            deadline = time.monotonic() + delay
            while running and time.monotonic() < deadline:  # stay responsive to SIGTERM
                time.sleep(0.1)
    log.info("worker stopped")


if __name__ == "__main__":
    main()
