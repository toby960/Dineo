from __future__ import annotations

import uuid
from datetime import timedelta

import pytest

from contracts.events import (
    OrderCancelledV1,
    OrderReadyV1,
    OrderSubmittedV1,
    PaymentFailedV1,
    PaymentSucceededV1,
)
from modules.notifications.application.ports import ChannelError, OutboundMessage
from modules.notifications.domain import templates as t
from modules.notifications.domain.policies import (
    Audience,
    DeliveryStatus,
    backoff_delay,
    dedup_key,
    next_status_after_failure,
    provider_idempotency_key,
    truncate,
)
from modules.notifications.infrastructure.channels import ChannelConfig, FakeExternalChannel


def test_backoff_is_exponential_capped_and_jittered() -> None:
    assert backoff_delay(1, jitter=0) == timedelta(seconds=5)
    assert backoff_delay(2, jitter=0) == timedelta(seconds=10)
    assert backoff_delay(3, jitter=0) == timedelta(seconds=20)
    assert backoff_delay(3, jitter=1) == timedelta(seconds=25)
    assert backoff_delay(30, jitter=0) == timedelta(seconds=900)  # capped
    for _ in range(50):
        d = backoff_delay(2).total_seconds()
        assert 10 <= d <= 12.5
    with pytest.raises(ValueError):
        backoff_delay(0)
    with pytest.raises(ValueError):
        backoff_delay(1, jitter=2)


def test_dead_after_max_attempts() -> None:
    assert next_status_after_failure(1, 3) is DeliveryStatus.FAILED
    assert next_status_after_failure(2, 3) is DeliveryStatus.FAILED
    assert next_status_after_failure(3, 3) is DeliveryStatus.DEAD


def test_dedup_key_is_per_fact_subject_and_audience() -> None:
    oid = uuid.uuid4()
    assert dedup_key("order.ready", oid, Audience.STAFF) == dedup_key("order.ready", oid, Audience.STAFF)
    assert dedup_key("order.ready", oid, Audience.STAFF) != dedup_key(
        "order.ready", oid, Audience.TABLE_SESSION
    )
    assert dedup_key("order.ready", oid, Audience.STAFF) != dedup_key("order.accepted", oid, Audience.STAFF)
    d = uuid.uuid4()
    assert provider_idempotency_key(d) == provider_idempotency_key(d)


def test_truncate_collapses_whitespace() -> None:
    assert truncate("a\n\n b", 10) == "a b"
    assert truncate("x" * 20, 5) == "xxxx…"


def _submitted(session_id: uuid.UUID | None) -> OrderSubmittedV1:
    return OrderSubmittedV1(
        order_id=uuid.uuid4(),
        order_number="A7",
        table_session_id=session_id,
        table_id=uuid.uuid4() if session_id else None,
        table_label="12" if session_id else None,
        source="customer_qr" if session_id else "phone",
        menu_version_id=uuid.uuid4(),
        currency="USD",
        subtotal_minor=2500,
        items=[],
        requires_acceptance=True,
    )


def test_order_submitted_notifies_staff_and_session() -> None:
    sid = uuid.uuid4()
    drafts = t.order_submitted(_submitted(sid))
    assert [d.audience for d in drafts] == [Audience.STAFF, Audience.TABLE_SESSION]
    assert drafts[1].table_session_id == sid
    assert "awaiting acceptance" in drafts[0].title
    assert "25" not in drafts[0].body  # no amounts


def test_no_customer_notification_without_table_session() -> None:
    drafts = t.order_submitted(_submitted(None))
    assert [d.audience for d in drafts] == [Audience.STAFF]
    ready = OrderReadyV1(
        order_id=uuid.uuid4(), order_number="1", table_session_id=None, table_id=None, table_label=None
    )
    assert [d.audience for d in t.order_ready(ready)] == [Audience.STAFF]


def test_payment_notifications_never_include_payment_details() -> None:
    sid = uuid.uuid4()
    ok = PaymentSucceededV1(
        payment_id=uuid.uuid4(),
        bill_id=uuid.uuid4(),
        table_session_id=sid,
        amount_minor=4321,
        tip_minor=987,
        currency="USD",
        provider="fakepay",
        provider_reference="ch_SECRETREF",
        method="card",
    )
    failed = PaymentFailedV1(
        payment_id=uuid.uuid4(), bill_id=uuid.uuid4(), table_session_id=sid, reason="card 4242 declined"
    )
    for d in [*t.payment_succeeded(ok), *t.payment_failed(failed)]:
        text = f"{d.title} {d.body}"
        for forbidden in ("4321", "43.21", "987", "9.87", "ch_SECRETREF", "4242", "fakepay", "card", "USD"):
            assert forbidden not in text, (forbidden, text)


def test_partial_cancellations_are_distinct_facts() -> None:
    oid, a, b = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()

    def cancel(items: list[uuid.UUID], whole: bool) -> str:
        p = OrderCancelledV1(
            order_id=oid, table_session_id=None, reason="x", order_item_ids=items, whole_order=whole
        )
        return t.order_cancelled(p)[0].dedup_key

    assert cancel([a], False) != cancel([b], False)
    assert cancel([a, b], False) == cancel([b, a], False)
    assert cancel([a, b], True) != cancel([a, b], False)


def _msg(key: str) -> OutboundMessage:
    return OutboundMessage(key, uuid.uuid4(), uuid.uuid4(), "staff", None, "K", "t", "b")


def test_fake_external_channel_dedups_by_idempotency_key() -> None:
    ch = FakeExternalChannel()
    ch.fail_after_accept_next = 1
    with pytest.raises(ChannelError):
        ch.send(_msg("k1"))
    r = ch.send(_msg("k1"))
    assert len(ch.messages) == 1 and ch.calls == 2 and r.provider_message_id.startswith("fake-")
    ch.fail_next = 1
    with pytest.raises(ChannelError):
        ch.send(_msg("k2"))
    assert len(ch.messages) == 1


def test_channel_config_routes() -> None:
    cfg = ChannelConfig()
    assert [c.name for c in cfg.channels_for(Audience.STAFF)] == ["in_app"]
    ext = FakeExternalChannel("sms")
    cfg.configure(ext, [Audience.TABLE_SESSION], max_attempts=3)
    assert [c.name for c in cfg.channels_for(Audience.TABLE_SESSION)] == ["in_app", "sms"]
    assert [c.name for c in cfg.channels_for(Audience.STAFF)] == ["in_app"]
    assert cfg.max_attempts == 3
    cfg.reset()
    assert cfg.get("sms") is None


def test_task_created_does_not_duplicate_alerts_for_already_notified_facts() -> None:
    import uuid

    from contracts.events import TaskCreatedV1
    from modules.notifications.domain.templates import task_created

    def make(kind: str) -> TaskCreatedV1:
        return TaskCreatedV1(
            task_id=uuid.uuid4(),
            kind=kind,
            table_id=None,  # type: ignore[arg-type]
            table_session_id=None,
            order_id=None,
        )

    for kind in ("SERVE_ORDER", "ASSIST_TABLE", "CLEAR_TABLE"):
        assert task_created(make(kind)) == []
    assert len(task_created(make("CLEAN_TABLE"))) == 1
