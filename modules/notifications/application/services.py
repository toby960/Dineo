"""Notification creation (deduplicated), delivery with retry/backoff, and feed queries."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import and_, func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from modules.notifications.application.ports import ChannelError, OutboundMessage
from modules.notifications.domain.policies import (
    MAX_ERROR_LENGTH,
    RETRYABLE_STATUSES,
    Audience,
    DeliveryStatus,
    backoff_delay,
    next_status_after_failure,
    provider_idempotency_key,
)
from modules.notifications.domain.templates import NotificationDraft
from modules.notifications.infrastructure.channels import channel_config
from modules.notifications.infrastructure.models import (
    DeliveryModel,
    NotificationModel,
    NotificationReadModel,
)
from shared_kernel.clock import utcnow
from shared_kernel.errors import NotFound
from shared_kernel.ids import new_id
from shared_kernel.logging import get_logger

log = get_logger("smartserve.notifications")
DELIVERY_BATCH = 100


# ---------------------------------------------------------------- creation
def record_notifications(
    session: Session,
    *,
    tenant_id: uuid.UUID,
    location_id: uuid.UUID,
    drafts: list[NotificationDraft],
    source_event_id: uuid.UUID | None,
) -> list[uuid.UUID]:
    """Insert drafts; a draft whose (tenant, dedup_key) already exists is skipped.

    Returns ids of newly created notifications. Deliveries are created in the same
    transaction: inline channels are SENT immediately, external ones are PENDING for the
    delivery job (so event consumption never waits on a provider).
    """
    created: list[uuid.UUID] = []
    now = utcnow()
    for d in drafts:
        nid = session.execute(
            pg_insert(NotificationModel)
            .values(
                id=new_id(),
                tenant_id=tenant_id,
                location_id=location_id,
                audience=d.audience.value,
                table_session_id=d.table_session_id,
                kind=d.kind,
                title=d.title,
                body=d.body,
                dedup_key=d.dedup_key,
                source_event_id=source_event_id,
                created_at=now,
            )
            .on_conflict_do_nothing(index_elements=["tenant_id", "dedup_key"])
            .returning(NotificationModel.id)
        ).scalar_one_or_none()
        if nid is None:
            log.info("duplicate notification skipped", extra={"ctx": {"dedup_key": d.dedup_key}})
            continue
        created.append(nid)
        for channel in channel_config.channels_for(d.audience):
            inline = channel.delivers_inline
            session.add(
                DeliveryModel(
                    id=new_id(),
                    tenant_id=tenant_id,
                    notification_id=nid,
                    channel=channel.name,
                    status=DeliveryStatus.SENT if inline else DeliveryStatus.PENDING,
                    attempts=1 if inline else 0,
                    next_attempt_at=None if inline else now,
                    provider_message_id=f"in-app:{nid}" if inline else None,
                    sent_at=now if inline else None,
                    created_at=now,
                    updated_at=now,
                )
            )
    session.flush()
    return created


# ---------------------------------------------------------------- delivery job
def deliver_due(session: Session) -> int:
    """Periodic job: attempt due external deliveries. Returns the number attempted.

    Rows are locked with SKIP LOCKED so concurrent workers never send the same delivery
    at the same time; the provider idempotency key covers crash-after-send.
    """
    now = utcnow()
    rows = session.execute(
        select(DeliveryModel, NotificationModel)
        .join(NotificationModel, NotificationModel.id == DeliveryModel.notification_id)
        .where(
            DeliveryModel.status.in_([s.value for s in RETRYABLE_STATUSES]),
            DeliveryModel.next_attempt_at <= now,
        )
        .order_by(DeliveryModel.next_attempt_at)
        .limit(DELIVERY_BATCH)
        .with_for_update(of=DeliveryModel, skip_locked=True)
    ).all()
    max_attempts = channel_config.max_attempts
    for delivery, notification in rows:
        _attempt(delivery, notification, max_attempts)
    session.flush()
    return len(rows)


def _attempt(delivery: DeliveryModel, n: NotificationModel, max_attempts: int) -> None:
    now = utcnow()
    delivery.attempts += 1
    channel = channel_config.get(delivery.channel)
    try:
        if channel is None:
            raise ChannelError(f"channel {delivery.channel!r} is not configured")
        result = channel.send(
            OutboundMessage(
                idempotency_key=provider_idempotency_key(delivery.id),
                tenant_id=n.tenant_id,
                location_id=n.location_id,
                audience=n.audience,
                table_session_id=n.table_session_id,
                kind=n.kind,
                title=n.title,
                body=n.body,
            )
        )
    except Exception as exc:  # any adapter failure is a failed attempt, never a crash of the job
        delivery.last_error = f"{type(exc).__name__}: {exc}"[:MAX_ERROR_LENGTH]
        status = next_status_after_failure(delivery.attempts, max_attempts)
        delivery.status = status.value
        if status is DeliveryStatus.DEAD:
            delivery.next_attempt_at = None
            log.error(
                "notification delivery dead-lettered",
                extra={"ctx": {"delivery_id": str(delivery.id), "channel": delivery.channel}},
            )
        else:
            delivery.next_attempt_at = now + backoff_delay(delivery.attempts)
            log.warning(
                "notification delivery failed; will retry",
                extra={"ctx": {"delivery_id": str(delivery.id), "attempts": delivery.attempts}},
            )
        return
    delivery.status = DeliveryStatus.SENT.value
    delivery.provider_message_id = result.provider_message_id
    delivery.sent_at = now
    delivery.next_attempt_at = None
    delivery.last_error = None


# ---------------------------------------------------------------- queries
@dataclass(frozen=True)
class NotificationView:
    id: uuid.UUID
    kind: str
    title: str
    body: str
    created_at: datetime
    table_session_id: uuid.UUID | None
    read: bool


def list_staff_notifications(
    session: Session,
    *,
    tenant_id: uuid.UUID,
    location_id: uuid.UUID,
    user_id: uuid.UUID,
    unread_only: bool,
    limit: int,
    offset: int,
) -> tuple[list[NotificationView], int]:
    """Staff feed for one location: unread first, then newest first."""
    is_read = NotificationReadModel.user_id.is_not(None)
    base = (
        select(NotificationModel, is_read.label("is_read"))
        .outerjoin(
            NotificationReadModel,
            and_(
                NotificationReadModel.notification_id == NotificationModel.id,
                NotificationReadModel.user_id == user_id,
            ),
        )
        .where(
            NotificationModel.tenant_id == tenant_id,
            NotificationModel.location_id == location_id,
            NotificationModel.audience == Audience.STAFF.value,
        )
    )
    if unread_only:
        base = base.where(NotificationReadModel.user_id.is_(None))
    total = session.execute(select(func.count()).select_from(base.subquery())).scalar_one()
    rows = session.execute(
        base.order_by(is_read.asc(), NotificationModel.created_at.desc(), NotificationModel.id)
        .limit(limit)
        .offset(offset)
    ).all()
    return [_view(n, bool(r)) for n, r in rows], int(total)


def mark_read(
    session: Session,
    *,
    tenant_id: uuid.UUID,
    location_id: uuid.UUID,
    user_id: uuid.UUID,
    notification_id: uuid.UUID,
) -> NotificationView:
    n = session.execute(
        select(NotificationModel).where(
            NotificationModel.id == notification_id,
            NotificationModel.tenant_id == tenant_id,
            NotificationModel.location_id == location_id,
            NotificationModel.audience == Audience.STAFF.value,
        )
    ).scalar_one_or_none()
    if n is None:
        raise NotFound("Notification not found", code="NOTIFICATION_NOT_FOUND")
    session.execute(
        pg_insert(NotificationReadModel)
        .values(notification_id=n.id, user_id=user_id, tenant_id=tenant_id, read_at=utcnow())
        .on_conflict_do_nothing()
    )
    return _view(n, True)


def list_session_notifications(
    session: Session,
    *,
    tenant_id: uuid.UUID,
    location_id: uuid.UUID,
    table_session_id: uuid.UUID,
    limit: int = 50,
) -> list[NotificationView]:
    rows = (
        session.execute(
            select(NotificationModel)
            .where(
                NotificationModel.tenant_id == tenant_id,
                NotificationModel.location_id == location_id,
                NotificationModel.audience == Audience.TABLE_SESSION.value,
                NotificationModel.table_session_id == table_session_id,
            )
            .order_by(NotificationModel.created_at.desc(), NotificationModel.id)
            .limit(limit)
        )
        .scalars()
        .all()
    )
    return [_view(n, False) for n in rows]


def _view(n: NotificationModel, read: bool) -> NotificationView:
    return NotificationView(n.id, n.kind, n.title, n.body, n.created_at, n.table_session_id, read)
