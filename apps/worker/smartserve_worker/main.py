"""Worker process: drains the outbox and runs periodic jobs.

Run with SMARTSERVE_BACKGROUND_DISPATCH=false on the API when using a dedicated worker.
Note: realtime SSE hints are emitted by whichever process dispatches; with a separate worker,
the API's SSE clients fall back to their periodic snapshot refresh (documented limitation).
"""

from __future__ import annotations

import signal
import time

from shared_kernel.config import get_settings
from shared_kernel.db import session_factory
from shared_kernel.dispatcher import Dispatcher
from shared_kernel.jobs import JobRunner
from shared_kernel.logging import configure_logging, get_logger
from smartserve_api.modules import build_registry

log = get_logger("smartserve.worker")


def main() -> None:
    settings = get_settings()
    configure_logging(json_logs=settings.log_json)
    registry = build_registry()
    dispatcher = Dispatcher(registry, session_factory, max_attempts=settings.outbox_max_attempts)
    jobs = JobRunner(registry, session_factory)
    running = True

    def _stop(*_: object) -> None:
        nonlocal running
        running = False

    signal.signal(signal.SIGTERM, _stop)
    signal.signal(signal.SIGINT, _stop)
    log.info("worker started", extra={"ctx": {"modules": registry.modules}})
    while running:
        try:
            n = dispatcher.dispatch_pending()
            jobs.run_due()
        except Exception:
            log.exception("worker iteration failed")
            n = 0
        if n == 0:
            time.sleep(0.5)
    log.info("worker stopped")


if __name__ == "__main__":
    main()
