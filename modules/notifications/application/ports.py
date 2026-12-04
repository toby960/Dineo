"""Port for delivery channels (in-app, SMS, push, pager...). Providers live behind adapters."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True)
class OutboundMessage:
    idempotency_key: str  # identical on every retry of the same delivery
    tenant_id: uuid.UUID
    location_id: uuid.UUID
    audience: str
    table_session_id: uuid.UUID | None
    kind: str
    title: str
    body: str


@dataclass(frozen=True)
class SendResult:
    provider_message_id: str


class ChannelError(Exception):
    """A send failed. The delivery job retries with backoff until max attempts."""


class NotificationChannel(Protocol):
    name: str
    delivers_inline: bool  # True: delivery is SENT at creation (no external I/O, e.g. in-app feed)

    def send(self, message: OutboundMessage) -> SendResult:
        """Deliver once. Implementations MUST enforce a timeout and pass
        `message.idempotency_key` to the provider so retries cannot duplicate messages.
        Raise ChannelError on failure."""
        ...
