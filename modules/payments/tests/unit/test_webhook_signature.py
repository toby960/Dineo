"""Fake provider webhook signature verification (no DB)."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

import pytest

from modules.payments.application.ports import WebhookVerificationError
from modules.payments.infrastructure.adapters import fake_gateway as fg
from shared_kernel.clock import FixedClock, set_clock

SECRET = "unit-test-secret"
NOW = datetime(2026, 12, 4, 12, 0, tzinfo=UTC)
BODY = (
    b'{"id":"evt_1","type":"checkout.approved",'
    b'"data":{"checkout":"fk_1","amount_minor":100,"currency":"USD"}}'
)


@pytest.fixture(autouse=True)
def _clock() -> None:
    set_clock(FixedClock(NOW))  # reset by the global autouse fixture


def _hdr(body: bytes = BODY, *, secret: str = SECRET, at: datetime = NOW) -> dict[str, str]:
    return {"X-Fake-Signature": fg.sign_webhook(body, secret=secret, timestamp=int(at.timestamp()))}


def test_valid_signature_case_insensitive_header() -> None:
    fg.verify_signature(_hdr(), BODY, secret=SECRET)
    lower = {k.lower(): v for k, v in _hdr().items()}
    fg.verify_signature(lower, BODY, secret=SECRET)


def test_signature_format_and_algorithm() -> None:
    header = _hdr()["X-Fake-Signature"]
    ts = int(NOW.timestamp())
    assert header.startswith(f"t={ts},v1=")
    assert header.split("v1=")[1] == fg.compute_signature(SECRET, ts, BODY)


@pytest.mark.parametrize(
    ("headers", "body", "code"),
    [
        ({}, BODY, "WEBHOOK_SIGNATURE_INVALID"),
        ({"X-Fake-Signature": ""}, BODY, "WEBHOOK_SIGNATURE_INVALID"),
        ({"X-Fake-Signature": "v1=abc"}, BODY, "WEBHOOK_SIGNATURE_INVALID"),
        ({"X-Fake-Signature": "t=notanint,v1=abc"}, BODY, "WEBHOOK_SIGNATURE_INVALID"),
        (None, BODY.replace(b"100", b"101"), "WEBHOOK_SIGNATURE_INVALID"),  # tampered
        ("wrong-secret", BODY, "WEBHOOK_SIGNATURE_INVALID"),
        ("old", BODY, "WEBHOOK_SIGNATURE_EXPIRED"),
        ("future", BODY, "WEBHOOK_SIGNATURE_EXPIRED"),
    ],
)
def test_rejections(headers: object, body: bytes, code: str) -> None:
    if headers is None:
        h = _hdr()
    elif headers == "wrong-secret":
        h = _hdr(secret="other")
    elif headers == "old":
        h = _hdr(at=NOW - timedelta(seconds=301))
    elif headers == "future":
        h = _hdr(at=NOW + timedelta(seconds=301))
    else:
        h = headers  # type: ignore[assignment]
    with pytest.raises(WebhookVerificationError) as exc:
        fg.verify_signature(h, body, secret=SECRET)
    assert exc.value.code == code


def test_tolerance_boundary_and_rotated_signatures() -> None:
    fg.verify_signature(_hdr(at=NOW - timedelta(seconds=300)), BODY, secret=SECRET)
    ts = int(NOW.timestamp())
    good = fg.compute_signature(SECRET, ts, BODY)
    fg.verify_signature({"X-Fake-Signature": f"t={ts},v1=deadbeef,v1={good}"}, BODY, secret=SECRET)


def test_gateway_maps_provider_payload_to_neutral_event(monkeypatch: pytest.MonkeyPatch) -> None:
    from shared_kernel.config import get_settings

    monkeypatch.setattr(get_settings(), "fake_payment_webhook_secret", SECRET)
    gw = fg.FakePaymentGateway()
    ev = gw.verify_webhook(_hdr(), BODY)
    assert (ev.provider_event_id, ev.type, ev.provider_reference, ev.amount_minor, ev.currency) == (
        "evt_1",
        "payment.succeeded",
        "fk_1",
        100,
        "USD",
    )
    unknown = json.dumps({"id": "evt_2", "type": "something.new", "data": {}}).encode()
    assert gw.verify_webhook(_hdr(unknown), unknown).type == "other"
    bad = b"not json"
    with pytest.raises(WebhookVerificationError) as exc:
        gw.verify_webhook(_hdr(bad), bad)
    assert exc.value.code == "WEBHOOK_PAYLOAD_INVALID"


def test_non_ascii_signature_is_rejected_not_a_type_error() -> None:
    """Regression (WS-A): hmac.compare_digest on str raised TypeError for non-ASCII input."""
    import pytest as _pytest

    from modules.payments.application.ports import WebhookVerificationError
    from modules.payments.infrastructure.adapters.fake_gateway import verify_signature

    body = b'{"id":"e"}'
    from datetime import UTC, datetime

    now = datetime.now(UTC)
    for header in (f"t={int(now.timestamp())},v1=éé", f"t={int(now.timestamp())},v1=\U0001f600"):
        with _pytest.raises(WebhookVerificationError):
            verify_signature({"X-Fake-Signature": header}, body, secret="s", now=now)
