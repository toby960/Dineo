from __future__ import annotations

from functools import lru_cache
from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="SMARTSERVE_", env_file=".env", extra="ignore")

    environment: Literal["development", "test", "staging", "production"] = "development"
    database_url: str = "postgresql+psycopg://smartserve:smartserve@localhost:55432/smartserve"
    secret_key: str = "dev-only-change-me-0123456789abcdef0123456789abcdef"  # noqa: S105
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

    @property
    def is_production(self) -> bool:
        return self.environment == "production"


@lru_cache
def get_settings() -> Settings:
    settings = Settings()
    if settings.is_production and settings.secret_key.startswith("dev-only"):
        raise RuntimeError("SMARTSERVE_SECRET_KEY must be set in production")
    if settings.is_production and settings.enable_fake_payments:
        raise RuntimeError("fake payments must be disabled in production")
    return settings
