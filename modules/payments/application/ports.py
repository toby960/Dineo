"""Payment provider port. Adapters translate provider payloads into these neutral types;
nothing provider-specific may leak past this boundary into the domain or the database."""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Literal, Protocol

ProviderEventType = Literal[
    "payment.succeeded", "payment.failed", "refund.succeeded", "refund.failed", "other"
]


class ProviderError(Exception):
    """Provider unreachable, timed out or returned a server error. Never implies success."""


class WebhookVerificationError(Exception):
    """Signature missing/invalid/expired or payload malformed. Nothing may be changed."""

    def __init__(self, message: str, code: str = "WEBHOOK_SIGNATURE_INVALID") -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class CheckoutRequest:
    payment_id: uuid.UUID
    tenant_id: uuid.UUID
    location_id: uuid.UUID
    amount_minor: int  # total charged (bill portion + tip)
    currency: str


@dataclass(frozen=True)
class CheckoutSession:
    provider_reference: str
    redirect_url: str


@dataclass(frozen=True)
class RefundResult:
    provider_refund_reference: str
    status: Literal["succeeded", "pending", "failed"]
    failure_reason: str | None = None


@dataclass(frozen=True)
class ProviderEvent:
    provider_event_id: str
    type: ProviderEventType
    provider_reference: str | None
    amount_minor: int | None
    currency: str | None
    provider_refund_reference: str | None = None
    failure_reason: str | None = None
    # Our payment id echoed back by the provider (e.g. client_reference_id / metadata). Lets a
    # webhook that beats initiation step 3 find its payment.
    merchant_reference: str | None = None


@dataclass(frozen=True)
class ProviderTransaction:
    """Provider-side view of a checkout, for reconciliation."""

    provider_reference: str
    status: Literal["open", "approved", "declined", "expired"]
    amount_minor: int
    currency: str
    refunded_minor: int
    created_at: datetime


class PaymentGateway(Protocol):
    name: str
    timeout_seconds: float
    # How long a checkout stays payable at the provider. A PENDING payment must keep
    # reserving its amount at least this long, or two guests can both pay the same balance.
    checkout_ttl: timedelta

    def create_checkout(self, request: CheckoutRequest) -> CheckoutSession:
        """Idempotent per request.payment_id (a retry returns the same checkout). Must enforce
        timeout_seconds. Raises ProviderError on outage/timeout."""
        ...

    def cancel_checkout(self, provider_reference: str) -> bool:
        """Make an unpaid checkout permanently unpayable (the guest abandoned it). Returns True
        only if the checkout can now never be paid (cancelled, expired or declined); False if
        it was approved or its state is unknown. Raises ProviderError on outage/timeout."""
        ...

    def refund(self, provider_reference: str, amount_minor: int, idempotency_key: str) -> RefundResult:
        """Idempotent per idempotency_key. Raises ProviderError on outage/timeout."""
        ...

    def verify_webhook(self, headers: Mapping[str, str], raw_body: bytes) -> ProviderEvent:
        """Raises WebhookVerificationError on bad/expired signature or malformed body."""
        ...

    def list_transactions(
        self, tenant_id: uuid.UUID, location_id: uuid.UUID, start: datetime, end: datetime
    ) -> list[ProviderTransaction]:
        """Provider records created in [start, end). Raises ProviderError on outage."""
        ...
