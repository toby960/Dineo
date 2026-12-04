"""FastAPI application factory (API/BFF layer)."""

from __future__ import annotations

import asyncio
import threading
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request, Response
from fastapi.concurrency import run_in_threadpool
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.exc import DataError, IntegrityError, OperationalError
from starlette.exceptions import HTTPException as StarletteHTTPException

from shared_kernel.config import get_settings
from shared_kernel.correlation import get_correlation_id, set_correlation_id
from shared_kernel.db import default_max_inflight, get_engine, session_factory
from shared_kernel.dispatcher import Dispatcher
from shared_kernel.errors import AppError, error_body
from shared_kernel.jobs import JobRunner
from shared_kernel.logging import configure_logging, get_logger
from shared_kernel.realtime import realtime_sinks, start_listener
from smartserve_api.modules import build_registry
from smartserve_api.onboarding import router as onboarding_router
from smartserve_api.realtime import customer_router
from smartserve_api.realtime import router as realtime_router

log = get_logger("smartserve.api")
_UNSAFE = {"POST", "PUT", "PATCH", "DELETE"}
_DOCS_PATHS = ("/api/docs", "/api/v1/openapi.json")
# Long-lived SSE streams and liveness never touch the pool per request: not admission-controlled.
_UNMETERED_SUFFIXES = ("/realtime",)
_UNMETERED_PATHS = ("/api/health/live",)
# JSON API responses never need to load sub-resources or be framed.
_API_CSP = "default-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'"


def create_app(modules: list[str] | None = None) -> FastAPI:
    settings = get_settings()
    configure_logging(json_logs=settings.log_json)
    registry = build_registry(modules)
    fanout = settings.effective_realtime_fanout
    dispatcher = Dispatcher(
        registry,
        session_factory,
        max_attempts=settings.outbox_max_attempts,
        sinks=realtime_sinks(fanout),
    )
    jobs = JobRunner(registry, session_factory)
    stop = threading.Event()

    def _poll() -> None:
        while not stop.wait(settings.dispatch_poll_interval_s):
            try:
                dispatcher.dispatch_pending()
                jobs.run_due()
            except Exception:
                log.exception("background dispatch failed")

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        threads: list[threading.Thread] = []
        if settings.background_dispatch:
            thread = threading.Thread(target=_poll, name="outbox-dispatcher", daemon=True)
            thread.start()
            threads.append(thread)
        if fanout == "postgres":  # receive hints dispatched by any process
            threads.append(start_listener(settings.database_url, stop))
        yield
        stop.set()
        for thread in threads:
            thread.join(timeout=5)

    # Interactive docs and the schema are development aids; production does not publish them.
    app = FastAPI(
        title="SmartServe AI API",
        version="0.1.0",
        openapi_url=None if settings.is_production else "/api/v1/openapi.json",
        docs_url=None if settings.is_production else "/api/docs",
        redoc_url=None,
        lifespan=lifespan,
        # Uvicorn has no request-body limit; without one a client can make the API buffer an
        # arbitrarily large body. Enforced on declared and streamed (chunked) bodies -> 413.
        max_body_size=settings.max_request_body_bytes,
    )
    app.state.registry = registry
    app.state.dispatcher = dispatcher
    app.state.jobs = jobs

    admission_limit = settings.max_inflight_requests or default_max_inflight()
    admission = asyncio.Semaphore(admission_limit)
    app.state.admission_limit = admission_limit

    @app.middleware("http")
    async def correlation_and_dispatch(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        incoming = request.headers.get("x-correlation-id")
        try:
            cid = str(uuid.UUID(incoming)) if incoming else str(uuid.uuid4())
        except ValueError:
            cid = str(uuid.uuid4())
        set_correlation_id(cid)
        path = request.url.path
        if path.endswith(_UNMETERED_SUFFIXES) or path in _UNMETERED_PATHS:
            response = await call_next(request)
        else:
            try:
                await asyncio.wait_for(admission.acquire(), timeout=settings.admission_timeout_s)
            except TimeoutError:
                log.warning("admission queue timeout", extra={"ctx": {"limit": admission_limit}})
                response = JSONResponse(
                    error_body("SERVER_BUSY", "The server is busy, please retry", [], cid),
                    status_code=503,
                    headers={"Retry-After": "2"},
                )
            else:
                try:
                    response = await call_next(request)
                    if settings.event_dispatch == "inline" and request.method in _UNSAFE:
                        try:
                            await run_in_threadpool(dispatcher.dispatch_pending)
                        except Exception:  # dispatch failure must never fail the committed request
                            log.exception("inline dispatch failed")
                finally:
                    admission.release()
        response.headers["X-Correlation-Id"] = cid
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("Referrer-Policy", "no-referrer")
        response.headers.setdefault("Cache-Control", "no-store")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Cross-Origin-Opener-Policy", "same-origin")
        response.headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
        if not request.url.path.startswith(_DOCS_PATHS):  # Swagger UI needs scripts/styles
            response.headers.setdefault("Content-Security-Policy", _API_CSP)
        if settings.cookie_secure:  # TLS deployment
            response.headers.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
        return response

    @app.exception_handler(AppError)
    async def app_error(_: Request, exc: AppError) -> JSONResponse:
        return JSONResponse(
            error_body(exc.code, exc.message, exc.details, get_correlation_id()),
            status_code=exc.status_code,
        )

    @app.exception_handler(RequestValidationError)
    async def validation_error(_: Request, exc: RequestValidationError) -> JSONResponse:
        details = [
            {"loc": list(e.get("loc", [])), "msg": e.get("msg"), "type": e.get("type")} for e in exc.errors()
        ]
        return JSONResponse(
            error_body("VALIDATION_FAILED", "Request validation failed", details, get_correlation_id()),
            status_code=422,
        )

    @app.exception_handler(StarletteHTTPException)
    async def http_error(_: Request, exc: StarletteHTTPException) -> JSONResponse:
        code = {
            404: "NOT_FOUND",
            405: "METHOD_NOT_ALLOWED",
            401: "UNAUTHENTICATED",
            413: "PAYLOAD_TOO_LARGE",
        }.get(exc.status_code, "HTTP_ERROR")
        return JSONResponse(
            error_body(code, str(exc.detail), [], get_correlation_id()),
            status_code=exc.status_code,
        )

    # Safety nets: modules translate expected conflicts themselves; anything that still
    # reaches the database as a constraint or data error is a client problem, not a 500.
    @app.exception_handler(IntegrityError)
    async def integrity_error(_: Request, exc: IntegrityError) -> JSONResponse:
        ctx = {"error": type(exc.orig).__name__}
        log.warning("integrity error reached the API boundary", extra={"ctx": ctx})
        return JSONResponse(
            error_body("CONFLICT", "The request conflicts with existing data", [], get_correlation_id()),
            status_code=409,
        )

    @app.exception_handler(DataError)
    async def data_error(_: Request, exc: DataError) -> JSONResponse:
        ctx = {"error": type(exc.orig).__name__}
        log.warning("data error reached the API boundary", extra={"ctx": ctx})
        return JSONResponse(
            error_body(
                "INVALID_DATA",
                "The request contains a value the system cannot store",
                [],
                get_correlation_id(),
            ),
            status_code=422,
        )

    @app.exception_handler(OperationalError)
    async def database_unavailable(_: Request, exc: OperationalError) -> JSONResponse:
        # DB down / restarting / statement timeout: transient, the client may retry.
        log.warning("database unavailable", extra={"ctx": {"error": type(exc.orig).__name__}})
        return JSONResponse(
            error_body(
                "SERVICE_UNAVAILABLE",
                "The service is temporarily unavailable, please retry",
                [],
                get_correlation_id(),
            ),
            status_code=503,
            headers={"Retry-After": "5"},
        )

    @app.exception_handler(Exception)
    async def unhandled(_: Request, exc: Exception) -> JSONResponse:
        log.exception("unhandled error", exc_info=exc)
        return JSONResponse(
            error_body("INTERNAL_ERROR", "An unexpected error occurred", [], get_correlation_id()),
            status_code=500,
        )

    @app.get("/api/health/live", tags=["health"])
    def live() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/api/health/ready", tags=["health"])
    def ready() -> JSONResponse:
        try:
            with get_engine().connect() as conn:
                conn.execute(text("select 1"))
        except Exception:
            return JSONResponse({"status": "unavailable", "database": "down"}, status_code=503)
        return JSONResponse({"status": "ok", "database": "up", "modules": registry.modules})

    app.include_router(onboarding_router)
    app.include_router(realtime_router)
    if "tables" in registry.modules:
        app.include_router(customer_router())
    for router in registry.routers:
        app.include_router(router)
    return app
