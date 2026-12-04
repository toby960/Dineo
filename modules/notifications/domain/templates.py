"""Turn contract events into notification drafts (pure; unit-testable).

Content rules (CLAUDE.md §7.12): no payment amounts, card data, provider references or
payment failure reasons; no customer personal data. Only operational facts.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from contracts.events import (
    OrderAcceptedV1,
    OrderCancelledV1,
    OrderReadyV1,
    OrderRejectedV1,
    OrderSubmittedV1,
    PaymentFailedV1,
    PaymentSucceededV1,
    TableAssistanceRequestedV1,
    TablePaymentCompletedV1,
    TaskCreatedV1,
)
from modules.notifications.domain.policies import Audience, dedup_key, truncate

TITLE_MAX = 120
BODY_MAX = 500


@dataclass(frozen=True)
class NotificationDraft:
    audience: Audience
    kind: str
    title: str
    body: str
    dedup_key: str
    table_session_id: uuid.UUID | None = None

    def __post_init__(self) -> None:
        if self.audience is Audience.TABLE_SESSION and self.table_session_id is None:
            raise ValueError("table_session audience requires table_session_id")


def _staff(kind: str, title: str, body: str, key: str) -> NotificationDraft:
    return NotificationDraft(Audience.STAFF, kind, truncate(title, TITLE_MAX), truncate(body, BODY_MAX), key)


def _customer(
    kind: str, title: str, body: str, key: str, session_id: uuid.UUID | None
) -> list[NotificationDraft]:
    if session_id is None:  # phone/manual orders have no table session to notify
        return []
    return [
        NotificationDraft(
            Audience.TABLE_SESSION,
            kind,
            truncate(title, TITLE_MAX),
            truncate(body, BODY_MAX),
            key,
            session_id,
        )
    ]


def _table(label: str | None) -> str:
    return f"Table {label}" if label else "No table"


def order_submitted(p: OrderSubmittedV1) -> list[NotificationDraft]:
    fact = "order.submitted"
    title = f"New order #{p.order_number}" + (" awaiting acceptance" if p.requires_acceptance else "")
    staff = _staff(
        "ORDER_SUBMITTED",
        title,
        f"{_table(p.table_label)} · {sum(i.quantity for i in p.items)} item(s) · source {p.source}",
        dedup_key(fact, p.order_id, Audience.STAFF),
    )
    return [
        staff,
        *_customer(
            "ORDER_RECEIVED",
            f"Order #{p.order_number} received",
            "We have received your order. We'll let you know when it is on its way.",
            dedup_key(fact, p.order_id, Audience.TABLE_SESSION),
            p.table_session_id,
        ),
    ]


def order_accepted(p: OrderAcceptedV1) -> list[NotificationDraft]:
    return _customer(
        "ORDER_ACCEPTED",
        f"Order #{p.order_number} accepted",
        "The kitchen has accepted your order.",
        dedup_key("order.accepted", p.order_id, Audience.TABLE_SESSION),
        p.table_session_id,
    )


def order_rejected(p: OrderRejectedV1) -> list[NotificationDraft]:
    return _customer(
        "ORDER_REJECTED",
        "Your order could not be accepted",
        "Sorry, we could not accept your order. Please ask a member of staff for help.",
        dedup_key("order.rejected", p.order_id, Audience.TABLE_SESSION),
        p.table_session_id,
    )


def order_ready(p: OrderReadyV1) -> list[NotificationDraft]:
    return [
        _staff(
            "ORDER_READY",
            f"Order #{p.order_number} ready to serve",
            f"{_table(p.table_label)}: all items are ready at the pass.",
            dedup_key("order.ready", p.order_id, Audience.STAFF),
        ),
        *_customer(
            "ORDER_READY",
            f"Order #{p.order_number} is ready",
            "Your order is ready and will be with you shortly.",
            dedup_key("order.ready", p.order_id, Audience.TABLE_SESSION),
            p.table_session_id,
        ),
    ]


def order_cancelled(p: OrderCancelledV1) -> list[NotificationDraft]:
    # partial cancellations of the same order are distinct facts: key on the item set
    subject = f"{p.order_id}:{'all' if p.whole_order else ','.join(sorted(map(str, p.order_item_ids)))}"
    what = "Order cancelled" if p.whole_order else "Item(s) cancelled"
    return [
        _staff(
            "ORDER_CANCELLED",
            what,
            f"{len(p.order_item_ids)} item(s) cancelled on order {p.order_id}.",
            dedup_key("order.cancelled", subject, Audience.STAFF),
        ),
        *_customer(
            "ORDER_CANCELLED",
            "Your order was cancelled" if p.whole_order else "Part of your order was cancelled",
            "Please ask a member of staff if you have any questions.",
            dedup_key("order.cancelled", subject, Audience.TABLE_SESSION),
            p.table_session_id,
        ),
    ]


def payment_succeeded(p: PaymentSucceededV1) -> list[NotificationDraft]:
    # deliberately no amount, method, provider or reference
    return _customer(
        "PAYMENT_RECEIVED",
        "Payment received",
        "Thank you, your payment has been received.",
        dedup_key("payment.succeeded", p.payment_id, Audience.TABLE_SESSION),
        p.table_session_id,
    )


def payment_failed(p: PaymentFailedV1) -> list[NotificationDraft]:
    # provider failure reasons may contain payment details: never forwarded
    return _customer(
        "PAYMENT_NOT_COMPLETED",
        "Payment not completed",
        "Your payment was not completed. Please try again or ask a member of staff.",
        dedup_key("payment.failed", p.payment_id, Audience.TABLE_SESSION),
        p.table_session_id,
    )


def assistance_requested(p: TableAssistanceRequestedV1, event_id: uuid.UUID) -> list[NotificationDraft]:
    # each request is its own fact; the payload carries no request id, so the event id is the key
    return [
        _staff(
            "ASSISTANCE_REQUESTED",
            f"{_table(p.table_label)} needs assistance",
            f"Reason: {p.reason.replace('_', ' ')}",
            dedup_key("table.assistance_requested", event_id, Audience.STAFF),
        )
    ]


def table_payment_completed(p: TablePaymentCompletedV1) -> list[NotificationDraft]:
    return [
        _staff(
            "TABLE_PAID",
            "Table paid, awaiting clearance",
            "A table has settled its bill and can be cleared once guests leave.",
            dedup_key("table.payment_completed", p.bill_id, Audience.STAFF),
        )
    ]


_TASK_TITLES = {
    "SERVE_ORDER": "Serve order",
    "ASSIST_TABLE": "Assist table",
    "CLEAR_TABLE": "Clear table",
    "CLEAN_TABLE": "Clean table",
    "OTHER": "New task",
}


# Kinds whose originating fact already notifies staff (order.ready, table.assistance_requested,
# table.payment_completed): a second "task created" alert would be duplicate noise.
_ALREADY_NOTIFIED_TASK_KINDS = frozenset({"SERVE_ORDER", "ASSIST_TABLE", "CLEAR_TABLE"})


def task_created(p: TaskCreatedV1) -> list[NotificationDraft]:
    if p.kind in _ALREADY_NOTIFIED_TASK_KINDS:
        return []
    return [
        _staff(
            "TASK_CREATED",
            f"New task: {_TASK_TITLES.get(p.kind, 'New task')}",
            "A new task is waiting in the task queue.",
            dedup_key("task.created", p.task_id, Audience.STAFF),
        )
    ]
