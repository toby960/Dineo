"""Channel adapters and the process-wide channel configuration."""

from __future__ import annotations

import threading
import uuid
from collections.abc import Iterable

from modules.notifications.application.ports import (
    ChannelError,
    NotificationChannel,
    OutboundMessage,
    SendResult,
)
from modules.notifications.domain.policies import DEFAULT_MAX_ATTEMPTS, Audience

IN_APP = "in_app"


class InAppChannel:
    """The notification row itself is the in-app message (staff feed / customer feed)."""

    name = IN_APP
    delivers_inline = True

    def send(self, message: OutboundMessage) -> SendResult:
        return SendResult(provider_message_id=f"in-app:{message.idempotency_key}")


class FakeExternalChannel:
    """Test double for an external provider (SMS/push) that honours idempotency keys.

    - `fail_next`: the next N sends raise ChannelError *before* the provider accepts.
    - `fail_after_accept_next`: the next N sends are accepted by the provider but the
      response is lost (timeout); a retry with the same key must not create a 2nd message.
    - `always_fail`: every send fails.
    `messages` holds what end users actually received (one entry per idempotency key).
    """

    delivers_inline = False

    def __init__(self, name: str = "fake_external") -> None:
        self.name = name
        self.fail_next = 0
        self.fail_after_accept_next = 0
        self.always_fail = False
        self.calls = 0
        self.messages: dict[str, OutboundMessage] = {}
        self._ids: dict[str, str] = {}
        self._lock = threading.Lock()

    def send(self, message: OutboundMessage) -> SendResult:
        with self._lock:
            self.calls += 1
            if self.always_fail:
                raise ChannelError("provider unavailable")
            if self.fail_next > 0:
                self.fail_next -= 1
                raise ChannelError("provider unavailable")
            key = message.idempotency_key
            if key not in self._ids:  # provider-side dedup by idempotency key
                self._ids[key] = f"fake-{uuid.uuid4().hex[:12]}"
                self.messages[key] = message
            if self.fail_after_accept_next > 0:
                self.fail_after_accept_next -= 1
                raise ChannelError("timeout waiting for provider response")
            return SendResult(provider_message_id=self._ids[key])


class ChannelConfig:
    """Which channels deliver which audience. Default: in-app only (no external providers).

    External adapters are configured at startup (or by tests) via `configure`.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.reset()

    def reset(self) -> None:
        with self._lock:
            self._channels: dict[str, NotificationChannel] = {IN_APP: InAppChannel()}
            self._routes: dict[Audience, tuple[str, ...]] = {
                Audience.STAFF: (IN_APP,),
                Audience.TABLE_SESSION: (IN_APP,),
            }
            self.max_attempts = DEFAULT_MAX_ATTEMPTS

    def configure(
        self,
        channel: NotificationChannel,
        audiences: Iterable[Audience],
        *,
        max_attempts: int | None = None,
    ) -> None:
        with self._lock:
            self._channels[channel.name] = channel
            for a in audiences:
                if channel.name not in self._routes[a]:
                    self._routes[a] = (*self._routes[a], channel.name)
            if max_attempts is not None:
                if max_attempts < 1:
                    raise ValueError("max_attempts must be >= 1")
                self.max_attempts = max_attempts

    def channels_for(self, audience: Audience) -> list[NotificationChannel]:
        with self._lock:
            return [self._channels[n] for n in self._routes[audience]]

    def get(self, name: str) -> NotificationChannel | None:
        with self._lock:
            return self._channels.get(name)


channel_config = ChannelConfig()
