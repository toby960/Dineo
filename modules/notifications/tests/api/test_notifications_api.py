from __future__ import annotations

import uuid
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session
from test_fixtures.plugin import TenantFixture

from contracts.events import (
    OrderReadyV1,
    OrderSubmittedV1,
    PaymentSucceededV1,
    TableAssistanceRequestedV1,
)
from modules.notifications.api import routes as notification_routes
from modules.notifications.domain.policies import Audience
from modules.notifications.infrastructure.channels import FakeExternalChannel, channel_config
from modules.notifications.infrastructure.models import DeliveryModel, NotificationModel
from modules.tables.public import TableSessionContext
from shared_kernel.clock import FixedClock, set_clock
from shared_kernel.db import session_factory
from shared_kernel.events import Actor, emit

pytestmark = pytest.mark.integration


def _emit(
    db: Session, t: TenantFixture, event_type: str, aggregate_id: uuid.UUID, payload: BaseModel
) -> None:
    emit(
        db,
        event_type,
        tenant_id=t.tenant_id,
        location_id=t.location_id,
        aggregate_id=aggregate_id,
        payload=payload,
        actor=Actor.system(),
    )
    db.commit()


def _submitted(session_id: uuid.UUID | None, order_id: uuid.UUID | None = None) -> OrderSubmittedV1:
    return OrderSubmittedV1(
        order_id=order_id or uuid.uuid4(),
        order_number="A1",
        table_session_id=session_id,
        table_id=uuid.uuid4(),
        table_label="5",
        source="customer_qr",
        menu_version_id=uuid.uuid4(),
        currency="USD",
        subtotal_minor=1800,
        items=[],
        requires_acceptance=False,
    )


def _ready(session_id: uuid.UUID | None, order_id: uuid.UUID | None = None) -> OrderReadyV1:
    return OrderReadyV1(
        order_id=order_id or uuid.uuid4(),
        order_number="A2",
        table_session_id=session_id,
        table_id=uuid.uuid4(),
        table_label="5",
    )


def _deliveries(notification_kind: str, tenant_id: uuid.UUID, channel: str) -> list[DeliveryModel]:
    with session_factory()() as s:
        return list(
            s.execute(
                select(DeliveryModel)
                .join(NotificationModel, NotificationModel.id == DeliveryModel.notification_id)
                .where(
                    NotificationModel.tenant_id == tenant_id,
                    NotificationModel.kind == notification_kind,
                    DeliveryModel.channel == channel,
                )
            )
            .scalars()
            .all()
        )


@contextmanager
def _customer(app: FastAPI, t: TenantFixture, session_id: uuid.UUID) -> Iterator[None]:
    ctx = TableSessionContext(t.tenant_id, t.location_id, uuid.uuid4(), "5", session_id, "dev-1")
    dependency = notification_routes.customer_session_dependency  # the object the route uses
    app.dependency_overrides[dependency] = lambda: ctx
    try:
        yield
    finally:
        app.dependency_overrides.pop(dependency, None)


@contextmanager
def _external(max_attempts: int = 5) -> Iterator[FakeExternalChannel]:
    ch = FakeExternalChannel(name=f"fake_{uuid.uuid4().hex[:8]}")  # unique: no cross-test leakage
    channel_config.configure(ch, [Audience.TABLE_SESSION], max_attempts=max_attempts)
    try:
        yield ch
    finally:
        channel_config.reset()


# ---------------------------------------------------------------- staff feed
def test_staff_feed_dedup_read_and_ordering(
    client: TestClient, tenant: TenantFixture, db: Session, dispatch: Callable[[], Any]
) -> None:
    order_id = uuid.uuid4()
    sid = uuid.uuid4()
    # two distinct events describing the same fact -> one notification per audience
    _emit(db, tenant, "order.submitted.v1", order_id, _submitted(sid, order_id))
    _emit(db, tenant, "order.submitted.v1", order_id, _submitted(sid, order_id))
    _emit(
        db,
        tenant,
        "table.assistance_requested.v1",
        uuid.uuid4(),
        TableAssistanceRequestedV1(
            table_id=uuid.uuid4(), table_session_id=sid, table_label="5", reason="allergy_question"
        ),
    )
    dispatch()
    dispatch()  # redelivery is a no-op

    r = client.get(tenant.url("/notifications"), headers=tenant.admin.headers)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["total"] == 2
    kinds = [n["kind"] for n in body["items"]]
    assert sorted(kinds) == ["ASSISTANCE_REQUESTED", "ORDER_SUBMITTED"]
    assert all(n["read"] is False for n in body["items"])
    # newest first among unread
    assert kinds[0] == "ASSISTANCE_REQUESTED"

    first = body["items"][0]["id"]
    r = client.post(tenant.url(f"/notifications/{first}/read"), headers=tenant.admin.headers)
    assert r.status_code == 200 and r.json()["read"] is True
    again = client.post(tenant.url(f"/notifications/{first}/read"), headers=tenant.admin.headers)
    assert again.status_code == 200  # idempotent

    items = client.get(tenant.url("/notifications"), headers=tenant.admin.headers).json()["items"]
    assert [n["read"] for n in items] == [False, True]  # unread first
    unread = client.get(tenant.url("/notifications?unread_only=true"), headers=tenant.admin.headers).json()
    assert unread["total"] == 1 and unread["items"][0]["kind"] == "ORDER_SUBMITTED"

    # read state is per user
    kitchen = tenant.staff("kitchen")
    kitems = client.get(tenant.url("/notifications"), headers=kitchen.headers).json()["items"]
    assert all(n["read"] is False for n in kitems)

    # customer notifications are not in the staff feed
    with session_factory()() as s:
        n = s.execute(
            select(NotificationModel).where(
                NotificationModel.tenant_id == tenant.tenant_id,
                NotificationModel.audience == "table_session",
            )
        ).scalar_one()
    r = client.post(tenant.url(f"/notifications/{n.id}/read"), headers=tenant.admin.headers)
    assert r.status_code == 404


def test_staff_feed_auth_permissions_and_validation(
    client: TestClient, tenant: TenantFixture, other_tenant: TenantFixture, db: Session, dispatch: Any
) -> None:
    _emit(db, tenant, "order.ready.v1", uuid.uuid4(), _ready(None))
    dispatch()
    assert client.get(tenant.url("/notifications")).status_code == 401
    inventory = tenant.staff("inventory")  # no NOTIFICATIONS_READ
    assert client.get(tenant.url("/notifications"), headers=inventory.headers).status_code == 403
    assert client.get(tenant.url("/notifications"), headers=tenant.staff("server").headers).status_code == 200
    assert client.get(tenant.url("/notifications?limit=0"), headers=tenant.admin.headers).status_code == 422
    missing = client.post(tenant.url(f"/notifications/{uuid.uuid4()}/read"), headers=tenant.admin.headers)
    assert missing.status_code == 404
    bad_id = client.post(tenant.url("/notifications/not-a-uuid/read"), headers=tenant.admin.headers)
    assert bad_id.status_code == 422

    # cross-tenant: other tenant cannot read this location's feed or mark its notifications
    assert client.get(tenant.url("/notifications"), headers=other_tenant.admin.headers).status_code == 404
    nid = client.get(tenant.url("/notifications"), headers=tenant.admin.headers).json()["items"][0]["id"]
    r = client.post(other_tenant.url(f"/notifications/{nid}/read"), headers=other_tenant.admin.headers)
    assert r.status_code == 404
    assert (
        client.get(other_tenant.url("/notifications"), headers=other_tenant.admin.headers).json()["total"]
        == 0
    )


# ---------------------------------------------------------------- customer feed
def test_customer_sees_only_own_session(
    app: FastAPI, client: TestClient, tenant: TenantFixture, db: Session, dispatch: Any
) -> None:
    mine, theirs = uuid.uuid4(), uuid.uuid4()
    _emit(db, tenant, "order.ready.v1", uuid.uuid4(), _ready(mine))
    _emit(db, tenant, "order.ready.v1", uuid.uuid4(), _ready(theirs))
    pid = uuid.uuid4()
    _emit(
        db,
        tenant,
        "payment.succeeded.v1",
        pid,
        PaymentSucceededV1(
            payment_id=pid,
            bill_id=uuid.uuid4(),
            table_session_id=mine,
            amount_minor=5555,
            tip_minor=777,
            currency="USD",
            provider="fake",
            provider_reference="ref_secret",
            method="card",
        ),
    )
    dispatch()

    assert client.get("/api/v1/customer/notifications").status_code == 401  # no session token

    with _customer(app, tenant, mine):
        r = client.get("/api/v1/customer/notifications")
    assert r.status_code == 200, r.text
    items = r.json()["items"]
    assert sorted(n["kind"] for n in items) == ["ORDER_READY", "PAYMENT_RECEIVED"]
    assert "55.55" not in r.text and "5555" not in r.text and "ref_secret" not in r.text
    assert set(items[0]) == {"id", "kind", "title", "body", "created_at"}

    with _customer(app, tenant, uuid.uuid4()):
        assert client.get("/api/v1/customer/notifications").json()["items"] == []


# ---------------------------------------------------------------- external delivery
def _future(minutes: int) -> None:
    set_clock(FixedClock(datetime.now(UTC) + timedelta(minutes=minutes)))


def test_external_failure_then_success_sends_exactly_once(
    tenant: TenantFixture, db: Session, dispatch: Any, run_jobs: Callable[[], None]
) -> None:
    with _external() as ch:
        ch.fail_next = 1
        _emit(db, tenant, "order.ready.v1", uuid.uuid4(), _ready(uuid.uuid4()))
        dispatch()
        [d] = _deliveries("ORDER_READY", tenant.tenant_id, ch.name)
        assert d.status == "PENDING" and d.attempts == 0
        [inapp] = [
            x
            for x in _deliveries("ORDER_READY", tenant.tenant_id, "in_app")
            if x.notification_id == d.notification_id
        ]
        assert inapp.status == "SENT"

        run_jobs()
        [d] = _deliveries("ORDER_READY", tenant.tenant_id, ch.name)
        assert d.status == "FAILED" and d.attempts == 1 and d.last_error
        assert d.next_attempt_at is not None

        run_jobs()  # not due yet: backoff respected
        assert _deliveries("ORDER_READY", tenant.tenant_id, ch.name)[0].attempts == 1

        _future(30)
        run_jobs()
        [d] = _deliveries("ORDER_READY", tenant.tenant_id, ch.name)
        assert d.status == "SENT" and d.attempts == 2 and d.provider_message_id
        run_jobs()  # SENT is terminal
        assert len(ch.messages) == 1 and ch.calls == 2


def test_ambiguous_failure_retry_does_not_duplicate_customer_message(
    tenant: TenantFixture, db: Session, dispatch: Any, run_jobs: Callable[[], None]
) -> None:
    with _external() as ch:
        ch.fail_after_accept_next = 1  # provider accepted, response lost
        _emit(db, tenant, "order.ready.v1", uuid.uuid4(), _ready(uuid.uuid4()))
        dispatch()
        run_jobs()
        assert _deliveries("ORDER_READY", tenant.tenant_id, ch.name)[0].status == "FAILED"
        _future(30)
        run_jobs()
        [d] = _deliveries("ORDER_READY", tenant.tenant_id, ch.name)
        assert d.status == "SENT"
        assert ch.calls == 2 and len(ch.messages) == 1  # one customer message


def test_dead_letter_after_max_attempts(
    tenant: TenantFixture, db: Session, dispatch: Any, run_jobs: Callable[[], None]
) -> None:
    with _external(max_attempts=3) as ch:
        ch.always_fail = True
        _emit(db, tenant, "order.ready.v1", uuid.uuid4(), _ready(uuid.uuid4()))
        dispatch()
        for i in range(1, 6):
            _future(60 * i)
            run_jobs()
        [d] = _deliveries("ORDER_READY", tenant.tenant_id, ch.name)
        assert d.status == "DEAD" and d.attempts == 3 and d.next_attempt_at is None
        assert ch.calls == 3 and ch.messages == {}


def test_staff_audience_has_no_external_delivery(tenant: TenantFixture, db: Session, dispatch: Any) -> None:
    with _external() as ch:
        _emit(db, tenant, "order.ready.v1", uuid.uuid4(), _ready(None))
        dispatch()
        assert _deliveries("ORDER_READY", tenant.tenant_id, ch.name) == []
        assert [d.status for d in _deliveries("ORDER_READY", tenant.tenant_id, "in_app")] == ["SENT"]


def test_invalid_payload_is_ignored_not_retried(tenant: TenantFixture, db: Session, dispatch: Any) -> None:
    emit(
        db,
        "order.ready.v1",
        tenant_id=tenant.tenant_id,
        location_id=tenant.location_id,
        aggregate_id=uuid.uuid4(),
        payload={"order_id": "nope"},
        actor=Actor.system(),
    )
    db.commit()
    dispatch()
    from shared_kernel.dispatcher import DeliveryFailure

    with session_factory()() as s:
        fails = s.execute(
            select(DeliveryFailure).where(DeliveryFailure.consumer == "notifications.order_ready")
        ).all()
    assert fails == []
