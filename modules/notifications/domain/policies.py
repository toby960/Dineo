"""Pure notification rules: audiences, delivery states, retry backoff, deduplication keys.

No database or network access here.
"""

from __future__ import annotations

import hashlib
import random
import uuid
from datetime import timedelta
from enum import StrEnum


class Audience(StrEnum):
    STAFF = "staff"
    TABLE_SESSION = "table_session"


class DeliveryStatus(StrEnum):
    PENDING = "PENDING"  # waiting for the delivery job (first attempt or retry)
    SENT = "SENT"  # accepted by the channel/provider (terminal)
    FAILED = "FAILED"  # last attempt failed; retry scheduled at next_attempt_at
    DEAD = "DEAD"  # max attempts exhausted; needs operator attention (terminal)


RETRYABLE_STATUSES = (DeliveryStatus.PENDING, DeliveryStatus.FAILED)

DEFAULT_MAX_ATTEMPTS = 5
BACKOFF_BASE_SECONDS = 5.0
BACKOFF_CAP_SECONDS = 900.0
MAX_ERROR_LENGTH = 1000
MAX_DEDUP_KEY_LENGTH = 255  # notifications_notifications.dedup_key column size


def backoff_delay(attempts: int, *, jitter: float | None = None) -> timedelta:
    """Delay before the next attempt after `attempts` failed attempts (attempts >= 1).

    Exponential: base * 2**(attempts-1), capped, plus up to +25% jitter. `jitter` in [0, 1]
    makes it deterministic for tests; None draws a random jitter.
    """
    if attempts < 1:
        raise ValueError("attempts must be >= 1")
    base = min(BACKOFF_BASE_SECONDS * 2 ** (attempts - 1), BACKOFF_CAP_SECONDS)
    j = random.random() if jitter is None else jitter  # noqa: S311 - jitter only, not security
    if not 0.0 <= j <= 1.0:
        raise ValueError("jitter must be within [0, 1]")
    return timedelta(seconds=base * (1 + 0.25 * j))


def next_status_after_failure(attempts: int, max_attempts: int) -> DeliveryStatus:
    return DeliveryStatus.DEAD if attempts >= max_attempts else DeliveryStatus.FAILED


def dedup_key(fact: str, subject_id: uuid.UUID | str, audience: Audience) -> str:
    """Identifies one notification for one business fact and audience.

    Built from the fact (e.g. "order.ready") and its subject id (order_id, task_id...),
    never from the event_id alone, so two distinct events describing the same fact
    produce one notification.

    Always fits the column: a long subject (e.g. the item set of a partial cancellation)
    is replaced by its SHA-256, which is just as deterministic, so dedup still holds.
    """
    key = f"{fact}:{subject_id}:{audience.value}"
    if len(key) <= MAX_DEDUP_KEY_LENGTH:
        return key
    digest = hashlib.sha256(str(subject_id).encode()).hexdigest()
    return f"{fact}:sha256-{digest}:{audience.value}"


def provider_idempotency_key(delivery_id: uuid.UUID) -> str:
    """Stable key sent to the provider on every attempt of the same delivery.

    Providers that support idempotency keys drop repeated sends with the same key, so a
    retry after an ambiguous failure (timeout after acceptance) never produces a second
    customer message.
    """
    return f"ss-notif-{delivery_id}"


def truncate(text: str, limit: int) -> str:
    text = " ".join(text.split())  # collapse whitespace/newlines
    return text if len(text) <= limit else text[: limit - 1] + "…"
