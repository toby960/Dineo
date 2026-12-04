"""Resolve provider adapters by name. Add real providers here (behind the same port)."""

from __future__ import annotations

from modules.payments.application.ports import PaymentGateway
from shared_kernel.config import get_settings


def available_providers() -> list[str]:
    return ["fake"] if get_settings().enable_fake_payments else []


def default_online_provider() -> str | None:
    providers = available_providers()
    return providers[0] if providers else None


def get_gateway(provider: str) -> PaymentGateway | None:
    if provider == "fake" and get_settings().enable_fake_payments:
        from modules.payments.infrastructure.adapters.fake_gateway import FakePaymentGateway

        return FakePaymentGateway()
    return None
