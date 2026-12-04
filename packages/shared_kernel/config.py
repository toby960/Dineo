from __future__ import annotations

from functools import lru_cache
from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict

_DEV_SECRET_KEY = "dev-only-change-me-0123456789abcdef0123456789abcdef"  # noqa: S105  # nosec B105 - refused in production
_DEV_DATABASE_URL = "postgresql+psycopg://smartserve:smartserve@localhost:55432/smartserve"
MIN_SECRET_KEY_LENGTH = 32
MIN_BOOTSTRAP_TOKEN_LENGTH = 32


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="SMARTSERVE_", env_file=".env", extra="ignore")

    environment: Literal["development", "test", "staging", "production"] = "development"
    database_url: str = _DEV_DATABASE_URL
    secret_key: str = _DEV_SECRET_KEY
    event_dispatch: Literal["inline", "worker"] = "inline"
    public_web_url: str = "http://localhost:3000"
    staff_token_ttl_seconds: int = 12 * 3600
    table_token_ttl_seconds: int = 6 * 3600
    cookie_secure: bool = False
    fake_payment_webhook_secret: str = "dev-fake-webhook-secret"  # noqa: S105
    outbox_max_attempts: int = 5
    log_json: bool = False
    bootstrap_token: str | None = None  # enables POST /api/v1/onboarding (pilot setup)
    enable_fake_payments: bool = True  # never enable in production
    background_dispatch: bool = True  # API process polls the outbox in a thread
    max_request_body_bytes: int = 1024 * 1024  # 413 above this; webhooks/JSON are far smaller
    # Admission control (load test LT-1): requests beyond this many in flight wait for a slot instead
    # of all grabbing DB connections and starving each other. None = derived from the DB pool size.
    max_inflight_requests: int | None = None
    # Realtime hints: "local" = this process only; "postgres" = LISTEN/NOTIFY across processes
    # (required with several uvicorn workers). None = postgres when event_dispatch == "worker".
    realtime_fanout: Literal["local", "postgres"] | None = None
    dispatch_poll_interval_s: float = 0.25  # background outbox poll (KDS freshness, LT-2)
    admission_timeout_s: float = 10.0  # waited this long for a slot -> 503 Retry-After

    @property
    def effective_realtime_fanout(self) -> str:
        """`postgres` whenever another process may dispatch events (separate worker)."""
        if self.realtime_fanout:
            return self.realtime_fanout
        return "postgres" if self.event_dispatch == "worker" else "local"

    @property
    def is_production(self) -> bool:
        return self.environment == "production"


def production_config_errors(settings: Settings) -> list[str]:
    """Reasons this configuration is unsafe to run as production (empty list = OK)."""
    if not settings.is_production:
        return []
    errors: list[str] = []
    key = settings.secret_key
    if key.startswith("dev-") or key == _DEV_SECRET_KEY or len(key) < MIN_SECRET_KEY_LENGTH:
        errors.append(
            "SMARTSERVE_SECRET_KEY must be set to a random value of at least "
            f"{MIN_SECRET_KEY_LENGTH} characters"
        )
    if settings.enable_fake_payments:
        errors.append("fake payments must be disabled in production (SMARTSERVE_ENABLE_FAKE_PAYMENTS=false)")
    if not settings.cookie_secure:
        errors.append("SMARTSERVE_COOKIE_SECURE must be true in production (TLS-only cookies)")
    if not settings.public_web_url.startswith("https://"):
        errors.append("SMARTSERVE_PUBLIC_WEB_URL must be an https:// URL in production")
    if settings.database_url == _DEV_DATABASE_URL:
        errors.append("SMARTSERVE_DATABASE_URL must not use the development default in production")
    token = settings.bootstrap_token
    if token is not None and (len(token) < MIN_BOOTSTRAP_TOKEN_LENGTH or token.startswith(("dev-", "test-"))):
        errors.append(
            "SMARTSERVE_BOOTSTRAP_TOKEN must be unset, or a random value of at least "
            f"{MIN_BOOTSTRAP_TOKEN_LENGTH} characters, in production"
        )
    return errors


@lru_cache
def get_settings() -> Settings:
    settings = Settings()
    errors = production_config_errors(settings)
    if errors:
        raise RuntimeError("Unsafe production configuration: " + "; ".join(errors))
    return settings
