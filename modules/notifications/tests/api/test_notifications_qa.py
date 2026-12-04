"""QA regressions (workstream C): bounded dedup keys (large partial cancellations), duplicate
and out-of-order delivery, provider outage without duplicate messages, payment-detail hygiene
across every template, pagination limits and malformed input."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session
from test_fixtures.plugin import TenantFixture

from contracts.events import (
    OrderAcceptedV1,
    OrderCancelledV1,
    OrderItemModifierV1,
    OrderItemV1,
    OrderReadyV1,
    OrderRejectedV1,
    OrderSubmittedV1,
    PaymentFailedV1,
    PaymentSucceededV1,
    TableAssistanceRequestedV1,
    TablePaymentCompletedV1,
    TaskCreatedV1,
)
from modules.notifications.application.services import deliver_due
from modules.notifications.domain import templates as t
from modules.notifications.domain.policies import MAX_DEDUP_KEY_LENGTH, Audience, dedup_key
from modules.notifications.infrastructure.channels import FakeExternalChannel, channel_config
from modules.notifications.infrastructure.models import NotificationModel
from modules.notifications.tests.api.test_notifications_api import _emit
from shared_kernel.db import session_factory
from shared_kernel.events import Actor, build_event

pytestmark = pytest.mark.integration


@pytest.fixture
def external() -> Iterator[FakeExternalChannel]:
    ch = FakeExternalChannel("qa_sms")
    channel_config.configure(ch, [Audience.TABLE_SESSION], max_attempts=3)
    try:
        yield ch
    finally:
        channel_config.reset()


def _count(db: Session, tenant_id: uuid.UUID, kind: str) -> int:
    db.rollback()
    return int(
        db.execute(
            select(func.count())
            .select_from(NotificationModel)
            .where(NotificationModel.tenant_id == tenant_id, NotificationModel.kind == kind)
        ).scalar_one()
    )


# ---------------------------------------------------------------- dedup keys
def test_dedup_key_is_bounded_and_deterministic() -> None:
    long_subject = ",".join(str(uuid.uuid4()) for _ in range(50))
    key = dedup_key("order.cancelled", long_subject, Audience.TABLE_SESSION)
    assert len(key) <= MAX_DEDUP_KEY_LENGTH
    assert key == dedup_key("order.cancelled", long_subject, Audience.TABLE_SESSION)
    assert key != dedup_key("order.cancelled", long_subject + "x", Audience.TABLE_SESSION)
    assert key != dedup_key("order.cancelled", long_subject, Audience.STAFF)
    short = dedup_key("order.ready", uuid.UUID(int=1), Audience.STAFF)
    assert short == f"order.ready:{uuid.UUID(int=1)}:staff"  # short keys stay readable


def test_large_partial_cancellation_notifies_once_and_never_dead_letters(
    client: TestClient, tenant: TenantFixture, db: Session, dispatch: Any
) -> None:
    """Regression: the item-set dedup key overflowed VARCHAR(255) for >= ~6 items, so the
    consumer failed on every retry and the cancellation was never notified."""
    order_id, sid = uuid.uuid4(), uuid.uuid4()
    items = [uuid.uuid4() for _ in range(40)]
    payload = OrderCancelledV1(
        order_id=order_id, table_session_id=sid, reason="86", order_item_ids=items, whole_order=False
    )
    _emit(db, tenant, "order.cancelled.v1", order_id, payload)
    _emit(db, tenant, "order.cancelled.v1", order_id, payload)  # same fact, new event id
    dispatch()
    failures = db.execute(
        text("select count(*) from platform_delivery_failures where consumer like 'notifications.%'")
    ).scalar_one()
    assert failures == 0
    assert _count(db, tenant.tenant_id, "ORDER_CANCELLED") == 2  # one staff + one customer
    feed = client.get(tenant.url("/notifications"), headers=tenant.admin.headers).json()["items"]
    assert [n["title"] for n in feed if n["kind"] == "ORDER_CANCELLED"] == ["Item(s) cancelled"]


def test_redelivery_bypassing_inbox_and_out_of_order_facts(
    client: TestClient, tenant: TenantFixture, db: Session
) -> None:
    from modules.notifications.application.consumers import _BUILDERS, _handler

    oid, sid = uuid.uuid4(), uuid.uuid4()

    def env(event_type: str, payload: Any) -> Any:
        return build_event(
            event_type,
            tenant_id=tenant.tenant_id,
            location_id=tenant.location_id,
            aggregate_id=oid,
            payload=payload,
            actor=Actor.system("test"),
        )

    ready = env(
        "order.ready.v1",
        OrderReadyV1(order_id=oid, order_number="R1", table_session_id=sid, table_id=None, table_label=None),
    )
    accepted = env(
        "order.accepted.v1", OrderAcceptedV1(order_id=oid, order_number="R1", table_session_id=sid)
    )
    # ready before accepted, each delivered three times straight to the handler
    for e in (ready, ready, accepted, ready, accepted, accepted):
        _handler(_BUILDERS[e.event_type][1])(db, e)
    db.commit()
    assert _count(db, tenant.tenant_id, "ORDER_READY") == 2  # staff + customer
    assert _count(db, tenant.tenant_id, "ORDER_ACCEPTED") == 1


# ---------------------------------------------------------------- delivery
def test_provider_outage_retries_then_sends_each_customer_message_once(
    tenant: TenantFixture, db: Session, dispatch: Any, external: FakeExternalChannel
) -> None:
    sid = uuid.uuid4()
    for _ in range(2):
        _emit(
            db,
            tenant,
            "order.accepted.v1",
            uuid.uuid4(),
            OrderAcceptedV1(order_id=uuid.uuid4(), order_number="P1", table_session_id=sid),
        )
    dispatch()
    external.always_fail = True

    def attempts() -> list[tuple[str, int]]:
        with session_factory()() as s:
            q = "select status, attempts from notifications_deliveries where channel = 'qa_sms' order by id"
            return [(r[0], int(r[1])) for r in s.execute(text(q)).all()]

    with session_factory()() as s:
        deliver_due(s)
        s.commit()
    assert external.messages == {} and attempts() == [("FAILED", 1), ("FAILED", 1)]
    # nothing is due yet (backoff): a tight loop does not hammer the provider
    with session_factory()() as s:
        deliver_due(s)
        s.commit()
    assert attempts() == [("FAILED", 1), ("FAILED", 1)]
    external.always_fail = False
    with session_factory()() as s:
        s.execute(
            text("update notifications_deliveries set next_attempt_at = now() where channel = 'qa_sms'")
        )
        s.commit()
    external.fail_after_accept_next = 1  # accepted, but the response is lost
    for _ in range(3):
        with session_factory()() as s:
            deliver_due(s)
            s.execute(
                text("update notifications_deliveries set next_attempt_at = now() where status = 'FAILED'")
            )
            s.commit()
    assert len(external.messages) == 2  # exactly one message per notification
    rows = (
        db.execute(text("select status from notifications_deliveries where channel = 'qa_sms'"))
        .scalars()
        .all()
    )
    assert sorted(rows) == ["SENT", "SENT"]


# ---------------------------------------------------------------- content hygiene
SECRET_AMOUNT = 987654
SECRET_TIP = 123457
SECRET_REF = "pi_SECRETREF_4242"
SECRET_REASON = "card_declined_4242424242424242"
SECRET_PROVIDER = "acmepay-secret"


def _all_drafts() -> list[t.NotificationDraft]:
    oid, sid, tid = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    item = OrderItemV1(
        order_item_id=uuid.uuid4(),
        menu_item_id=uuid.uuid4(),
        name="Burger",
        quantity=2,
        unit_price_minor=SECRET_AMOUNT,
        line_total_minor=SECRET_AMOUNT * 2,
        modifiers=[
            OrderItemModifierV1(modifier_option_id=uuid.uuid4(), name="Large", price_delta_minor=SECRET_TIP)
        ],
        special_instructions="no onions",
        station_ids=[],
        tax_category="standard",
    )
    pay = dict(
        payment_id=uuid.uuid4(),
        bill_id=uuid.uuid4(),
        table_session_id=sid,
        amount_minor=SECRET_AMOUNT,
        tip_minor=SECRET_TIP,
        currency="USD",
        provider=SECRET_PROVIDER,
    )
    return [
        *t.order_submitted(
            OrderSubmittedV1(
                order_id=oid,
                order_number="N1",
                table_session_id=sid,
                table_id=tid,
                table_label="7",
                source="customer_qr",
                menu_version_id=uuid.uuid4(),
                currency="USD",
                subtotal_minor=SECRET_AMOUNT,
                items=[item],
                requires_acceptance=True,
            )
        ),
        *t.order_accepted(OrderAcceptedV1(order_id=oid, order_number="N1", table_session_id=sid)),
        *t.order_rejected(OrderRejectedV1(order_id=oid, table_session_id=sid, reason=SECRET_REASON)),
        *t.order_ready(
            OrderReadyV1(order_id=oid, order_number="N1", table_session_id=sid, table_id=tid, table_label="7")
        ),
        *t.order_cancelled(
            OrderCancelledV1(
                order_id=oid, table_session_id=sid, reason=SECRET_REASON, order_item_ids=[], whole_order=True
            )
        ),
        *t.payment_succeeded(PaymentSucceededV1(**pay, provider_reference=SECRET_REF, method="card")),
        *t.payment_failed(
            PaymentFailedV1(
                payment_id=uuid.uuid4(), bill_id=uuid.uuid4(), table_session_id=sid, reason=SECRET_REASON
            )
        ),
        *t.assistance_requested(
            TableAssistanceRequestedV1(table_id=tid, table_session_id=sid, table_label="7", reason="payment"),
            uuid.uuid4(),
        ),
        *t.table_payment_completed(
            TablePaymentCompletedV1(table_id=tid, table_session_id=sid, bill_id=uuid.uuid4())
        ),
        *t.task_created(
            TaskCreatedV1(
                task_id=uuid.uuid4(), kind="OTHER", table_id=tid, table_session_id=sid, order_id=None
            )
        ),
    ]


def test_no_template_leaks_payment_details_or_free_text_reasons() -> None:
    drafts = _all_drafts()
    assert len(drafts) >= 12
    forbidden = [
        str(SECRET_AMOUNT),
        "9,876",
        "9876.54",
        str(SECRET_TIP),
        "1234.57",
        SECRET_REF,
        SECRET_REASON,
        "4242",
        SECRET_PROVIDER,
        "card",
    ]
    for d in drafts:
        text_ = f"{d.title} {d.body}".lower()
        for f in forbidden:
            assert f.lower() not in text_, (d.kind, f, text_)
        assert len(d.dedup_key) <= MAX_DEDUP_KEY_LENGTH


# ---------------------------------------------------------------- API input
@pytest.mark.parametrize(
    "query",
    ["limit=0", "limit=201", "limit=abc", "offset=-1", "unread_only=maybe"],
)
def test_feed_pagination_limits(client: TestClient, tenant: TenantFixture, query: str) -> None:
    r = client.get(tenant.url(f"/notifications?{query}"), headers=tenant.admin.headers)
    assert r.status_code == 422 and r.json()["error"]["code"] == "VALIDATION_FAILED"


def test_feed_page_shape_and_bounds(
    client: TestClient, tenant: TenantFixture, db: Session, dispatch: Any
) -> None:
    for i in range(5):
        _emit(
            db,
            tenant,
            "table.assistance_requested.v1",
            uuid.uuid4(),
            TableAssistanceRequestedV1(
                table_id=uuid.uuid4(), table_session_id=uuid.uuid4(), table_label=str(i), reason="help"
            ),
        )
    dispatch()
    r = client.get(tenant.url("/notifications?limit=2&offset=4"), headers=tenant.admin.headers).json()
    assert (r["total"], r["limit"], r["offset"], len(r["items"])) == (5, 2, 4, 1)
    r = client.get(tenant.url("/notifications?offset=500"), headers=tenant.admin.headers).json()
    assert r["items"] == [] and r["total"] == 5


def test_mark_read_malformed_and_wrong_tenant(
    client: TestClient, tenant: TenantFixture, other_tenant: TenantFixture, db: Session, dispatch: Any
) -> None:
    _emit(
        db,
        tenant,
        "table.assistance_requested.v1",
        uuid.uuid4(),
        TableAssistanceRequestedV1(
            table_id=uuid.uuid4(), table_session_id=uuid.uuid4(), table_label="1", reason="help"
        ),
    )
    dispatch()
    nid = client.get(tenant.url("/notifications"), headers=tenant.admin.headers).json()["items"][0]["id"]
    assert (
        client.post(tenant.url("/notifications/not-a-uuid/read"), headers=tenant.admin.headers).status_code
        == 422
    )
    r = client.post(other_tenant.url(f"/notifications/{nid}/read"), headers=other_tenant.admin.headers)
    assert r.status_code == 404 and r.json()["error"]["code"] == "NOTIFICATION_NOT_FOUND"
    assert (
        client.post(tenant.url(f"/notifications/{nid}/read"), headers=other_tenant.admin.headers).status_code
        == 404
    )
    kitchen = tenant.staff("inventory")  # no notifications.read
    assert client.get(tenant.url("/notifications"), headers=kitchen.headers).status_code == 403
