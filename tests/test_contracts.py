from __future__ import annotations

import uuid

import pytest
from pydantic import ValidationError

from contracts.events import EVENT_PRODUCERS, EVENT_SCHEMAS, validate_payload
from contracts.permissions import ROLE_PERMISSIONS, Permission, Role, permissions_for


def test_every_event_has_one_producer_and_versioned_name() -> None:
    assert set(EVENT_PRODUCERS) == set(EVENT_SCHEMAS)
    for name in EVENT_SCHEMAS:
        assert name.rsplit(".", 1)[-1].startswith("v"), name


def test_payloads_ignore_unknown_future_fields() -> None:
    p = validate_payload(
        "order.served.v1",
        {
            "order_id": str(uuid.uuid4()),
            "order_number": "A1",
            "table_session_id": None,
            "table_id": None,
            "future_field": 123,
        },
    )
    assert not hasattr(p, "future_field")


def test_payload_validation_rejects_missing_fields() -> None:
    with pytest.raises(ValidationError):
        validate_payload("payment.succeeded.v1", {"payment_id": str(uuid.uuid4())})


def test_roles_least_privilege() -> None:
    kitchen = permissions_for([Role.KITCHEN])
    assert Permission.PAYMENTS_REFUND not in kitchen
    assert Permission.KITCHEN_OPERATE in kitchen
    assert Permission.USERS_MANAGE not in ROLE_PERMISSIONS[Role.SERVER]
    assert Permission.PAYMENTS_REFUND not in ROLE_PERMISSIONS[Role.CASHIER]
