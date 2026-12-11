"""FakePaymentGateway: a sandbox provider for development, tests and pilots.

It behaves like an external system: its state lives in `payments_fake_*` and is written in
its OWN short transactions (never in the caller's), so a rolled-back request can leave an
orphan checkout at the "provider" -- exactly what reconciliation must detect.

Webhooks are signed `X-Fake-Signature: t=<unix>,v1=<hex HMAC-SHA256("{t}.{raw_body}")>`
with `settings.fake_payment_webhook_secret` and accepted within a 5-minute tolerance.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import time
import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Literal

from sqlalchemy import select

from modules.payments.application.ports import (
    CheckoutRequest,
    CheckoutSession,
    ProviderError,
    ProviderEvent,
    ProviderEventType,
    ProviderTransaction,
    RefundResult,
    WebhookVerificationError,
)
from modules.payments.infrastructure.models import FakeCheckoutModel, FakeRefundModel
from shared_kernel.clock import utcnow
from shared_kernel.config import get_settings
from shared_kernel.db import session_factory
from shared_kernel.errors import Conflict, NotFound
from shared_kernel.ids import new_opaque_token

SIGNATURE_HEADER = "x-fake-signature"
SIGNATURE_TOLERANCE_SECONDS = 300
CHECKOUT_TTL = timedelta(minutes=30)
DEFAULT_TIMEOUT_SECONDS = 10.0

_EVENT_TYPES: dict[str, ProviderEventType] = {
    "checkout.approved": "payment.succeeded",
    "checkout.declined": "payment.failed",
    "refund.succeeded": "refund.succeeded",
    "refund.failed": "refund.failed",
}


@dataclass
class FakeProviderControls:
    """Test/demo switches simulating provider behaviour."""

    outage: bool = False
    latency_seconds: float = 0.0  # simulated; > timeout => ProviderError (timeout)
    refund_outcome: Literal["succeeded", "pending", "failed"] = "succeeded"

    def reset(self) -> None:
        self.outage = False
        self.latency_seconds = 0.0
        self.refund_outcome = "succeeded"


controls = FakeProviderControls()


# ------------------------------------------------------------------ signing helpers
def compute_signature(secret: str, timestamp: int, raw_body: bytes) -> str:
    msg = f"{timestamp}.".encode() + raw_body
    return hmac.new(secret.encode(), msg, hashlib.sha256).hexdigest()


def sign_webhook(raw_body: bytes, *, secret: str | None = None, timestamp: int | None = None) -> str:
    ts = int(utcnow().timestamp()) if timestamp is None else timestamp
    sig = compute_signature(secret or get_settings().fake_payment_webhook_secret, ts, raw_body)
    return f"t={ts},v1={sig}"


def parse_signature_header(value: str) -> tuple[int, list[str]]:
    ts: int | None = None
    sigs: list[str] = []
    for part in value.split(","):
        key, sep, val = part.strip().partition("=")
        if not sep:
            continue
        if key == "t":
            try:
                ts = int(val)
            except ValueError as exc:
                raise WebhookVerificationError("Malformed signature timestamp") from exc
        elif key == "v1":
            sigs.append(val)
    if ts is None or not sigs:
        raise WebhookVerificationError("Malformed signature header")
    return ts, sigs


def verify_signature(
    headers: Mapping[str, str], raw_body: bytes, *, secret: str, now: datetime | None = None
) -> None:
    lowered = {k.lower(): v for k, v in headers.items()}
    header = lowered.get(SIGNATURE_HEADER)
    if not header:
        raise WebhookVerificationError("Missing signature header")
    ts, sigs = parse_signature_header(header)
    current = int((now or utcnow()).timestamp())
    if abs(current - ts) > SIGNATURE_TOLERANCE_SECONDS:
        raise WebhookVerificationError(
            "Signature timestamp outside tolerance", code="WEBHOOK_SIGNATURE_EXPIRED"
        )
    expected = compute_signature(secret, ts, raw_body)
    # compare bytes: compare_digest on str raises TypeError for non-ASCII input (a 500)
    expected_b = expected.encode()
    if not any(hmac.compare_digest(expected_b, s.encode("utf-8", "replace")) for s in sigs):
        raise WebhookVerificationError("Signature mismatch")


def build_event_body(
    event_type: str,
    *,
    checkout_ref: str,
    amount_minor: int,
    currency: str,
    refund_ref: str | None = None,
    decline_code: str | None = None,
    merchant_ref: str | None = None,
) -> bytes:
    data: dict[str, Any] = {"checkout": checkout_ref, "amount_minor": amount_minor, "currency": currency}
    if merchant_ref:
        data["merchant_reference"] = merchant_ref
    if refund_ref:
        data["refund"] = refund_ref
    if decline_code:
        data["decline_code"] = decline_code
    body = {
        "id": f"evt_{uuid.uuid4().hex}",
        "type": event_type,
        "created": int(utcnow().timestamp()),
        "data": data,
    }
    return json.dumps(body, separators=(",", ":")).encode()


def _text(value: Any, *, required: bool = False, max_len: int = 200) -> str | None:
    """A provider string field: must be a non-empty string that fits our columns."""
    if value is None and not required:
        return None
    if not isinstance(value, str) or not value or len(value) > max_len or "\x00" in value:
        raise ValueError("invalid string field")
    return value


# ------------------------------------------------------------------ the adapter
class FakePaymentGateway:
    name = "fake"
    checkout_ttl = CHECKOUT_TTL

    def __init__(self, timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS) -> None:
        self.timeout_seconds = timeout_seconds

    def _call_guard(self) -> None:
        if controls.outage:
            raise ProviderError("fake provider outage")
        if controls.latency_seconds > self.timeout_seconds:
            raise ProviderError(f"fake provider timed out after {self.timeout_seconds}s")
        if controls.latency_seconds > 0:
            time.sleep(controls.latency_seconds)

    def create_checkout(self, request: CheckoutRequest) -> CheckoutSession:
        self._call_guard()
        ref = f"fk_{new_opaque_token(24)}"
        now = utcnow()
        with session_factory()() as s, s.begin():
            existing = s.execute(
                select(FakeCheckoutModel).where(
                    FakeCheckoutModel.merchant_reference == str(request.payment_id)
                )
            ).scalar_one_or_none()
            if existing is not None:  # idempotent per payment_id, like real providers' keys
                return CheckoutSession(
                    existing.provider_reference,
                    f"{get_settings().public_web_url}/fake-pay/{existing.provider_reference}",
                )
            s.add(
                FakeCheckoutModel(
                    provider_reference=ref,
                    tenant_id=request.tenant_id,
                    location_id=request.location_id,
                    merchant_reference=str(request.payment_id),
                    amount_minor=request.amount_minor,
                    currency=request.currency,
                    status="open",
                    refunded_minor=0,
                    created_at=now,
                    expires_at=now + CHECKOUT_TTL,
                )
            )
        return CheckoutSession(ref, f"{get_settings().public_web_url}/fake-pay/{ref}")

    def cancel_checkout(self, provider_reference: str) -> bool:
        self._call_guard()
        with session_factory()() as s, s.begin():
            row = s.get(FakeCheckoutModel, provider_reference, with_for_update=True)
            if row is None:
                return False
            if row.status == "open":
                row.status = "expired"  # the hosted page now refuses Approve ("Checkout already completed")
                row.completed_at = utcnow()
                return True
            return row.status in ("expired", "declined")

    def refund(self, provider_reference: str, amount_minor: int, idempotency_key: str) -> RefundResult:
        self._call_guard()
        with session_factory()() as s, s.begin():
            existing = s.execute(
                select(FakeRefundModel).where(FakeRefundModel.idempotency_key == idempotency_key)
            ).scalar_one_or_none()
            if existing is not None:
                return RefundResult(existing.provider_refund_reference, "succeeded")
            if controls.refund_outcome == "failed":
                return RefundResult(f"fr_{new_opaque_token(12)}", "failed", "REFUND_DECLINED")
            checkout = s.get(FakeCheckoutModel, provider_reference, with_for_update=True)
            if checkout is None or checkout.status != "approved":
                return RefundResult(f"fr_{new_opaque_token(12)}", "failed", "NOT_REFUNDABLE")
            if checkout.refunded_minor + amount_minor > checkout.amount_minor:
                return RefundResult(f"fr_{new_opaque_token(12)}", "failed", "EXCEEDS_CAPTURED")
            ref = f"fr_{new_opaque_token(18)}"
            checkout.refunded_minor += amount_minor
            s.add(
                FakeRefundModel(
                    provider_refund_reference=ref,
                    provider_reference=provider_reference,
                    idempotency_key=idempotency_key,
                    amount_minor=amount_minor,
                    created_at=utcnow(),
                )
            )
        if controls.refund_outcome == "pending":
            return RefundResult(ref, "pending")
        return RefundResult(ref, "succeeded")

    def verify_webhook(self, headers: Mapping[str, str], raw_body: bytes) -> ProviderEvent:
        verify_signature(headers, raw_body, secret=get_settings().fake_payment_webhook_secret)
        try:
            body = json.loads(raw_body)
            data = body.get("data") or {}
            if not isinstance(data, dict):
                raise TypeError("data must be an object")
            amount = data.get("amount_minor")
            # Money must be an exact integer: int(12.9) would silently become 12 and could
            # make a wrong amount "match". bool is an int subclass and is rejected too.
            if amount is not None and (not isinstance(amount, int) or isinstance(amount, bool)):
                raise TypeError("amount_minor must be an integer")
            return ProviderEvent(
                provider_event_id=_text(body["id"], required=True) or "",
                type=_EVENT_TYPES.get(_text(body["type"], required=True) or "", "other"),
                provider_reference=_text(data.get("checkout")),
                amount_minor=amount,
                currency=_text(data.get("currency"), max_len=3),
                provider_refund_reference=_text(data.get("refund")),
                failure_reason=_text(data.get("decline_code")),
                merchant_reference=_text(data.get("merchant_reference")),
            )
        except (ValueError, KeyError, TypeError, AttributeError) as exc:
            raise WebhookVerificationError(
                "Malformed webhook payload", code="WEBHOOK_PAYLOAD_INVALID"
            ) from exc

    def list_transactions(
        self, tenant_id: uuid.UUID, location_id: uuid.UUID, start: datetime, end: datetime
    ) -> list[ProviderTransaction]:
        self._call_guard()
        with session_factory()() as s:
            rows = s.execute(
                select(FakeCheckoutModel).where(
                    FakeCheckoutModel.tenant_id == tenant_id,
                    FakeCheckoutModel.location_id == location_id,
                    FakeCheckoutModel.created_at >= start,
                    FakeCheckoutModel.created_at < end,
                )
            ).scalars()
            now = utcnow()
            return [
                ProviderTransaction(
                    provider_reference=r.provider_reference,
                    status="expired" if r.status == "open" and r.expires_at <= now else r.status,  # type: ignore[arg-type]
                    amount_minor=r.amount_minor,
                    currency=r.currency,
                    refunded_minor=r.refunded_minor,
                    created_at=r.created_at,
                )
                for r in rows
            ]


# ------------------------------------------------------------------ simulated hosted page
@dataclass(frozen=True)
class FakeCheckoutView:
    provider_reference: str
    amount_minor: int
    currency: str
    status: str
    expires_at: datetime


def _view(row: FakeCheckoutModel) -> FakeCheckoutView:
    status = "expired" if row.status == "open" and row.expires_at <= utcnow() else row.status
    return FakeCheckoutView(row.provider_reference, row.amount_minor, row.currency, status, row.expires_at)


def get_checkout(provider_reference: str) -> FakeCheckoutView:
    with session_factory()() as s:
        row = s.get(FakeCheckoutModel, provider_reference)
        if row is None:
            raise NotFound("Checkout not found")
        return _view(row)


def complete_checkout(
    provider_reference: str,
    outcome: Literal["approve", "decline"],
    *,
    simulate_amount_minor: int | None = None,
) -> tuple[dict[str, str], bytes]:
    """The customer finishes the hosted page. Returns the SIGNED webhook (headers, raw body)
    the provider would send; the caller must deliver it through the normal webhook handler."""
    with session_factory()() as s, s.begin():
        row = s.get(FakeCheckoutModel, provider_reference, with_for_update=True)
        if row is None:
            raise NotFound("Checkout not found")
        if row.status != "open":
            raise Conflict("Checkout already completed", code="CHECKOUT_ALREADY_COMPLETED")
        now = utcnow()
        if row.expires_at <= now:
            row.status = "expired"
            raise Conflict("Checkout expired", code="CHECKOUT_EXPIRED")
        row.status = "approved" if outcome == "approve" else "declined"
        row.completed_at = now
        amount = row.amount_minor if simulate_amount_minor is None else simulate_amount_minor
        body = build_event_body(
            "checkout.approved" if outcome == "approve" else "checkout.declined",
            checkout_ref=row.provider_reference,
            amount_minor=amount,
            currency=row.currency,
            decline_code=None if outcome == "approve" else "card_declined",
            merchant_ref=row.merchant_reference,
        )
    return {"X-Fake-Signature": sign_webhook(body)}, body
