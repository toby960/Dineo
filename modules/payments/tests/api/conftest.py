"""Fixtures for payments API tests.

- `bills`: in-memory stand-in for `billing.public.get_payable_bill` (billing is built by another
  module; we only depend on its published contract).
- `customers`: overrides the payments customer-session dependency (the exact object routes use)
  so tests do not depend on the tables module. Always removed after the test.
- `provider`: fake provider controls, reset after each test.
"""

from __future__ import annotations

import dataclasses
import uuid
from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import Any

import pytest
from fastapi import FastAPI, Request
from sqlalchemy.orm import Session
from test_fixtures.plugin import TenantFixture

from modules.billing import public as billing_public
from modules.payments.api.dependencies import customer_session_dependency
from modules.payments.infrastructure.adapters import fake_gateway
from modules.tables.public import TableSessionContext
from shared_kernel.errors import NotFound, Unauthenticated


@dataclass
class FakeBills:
    store: dict[uuid.UUID, billing_public.PayableBill] = field(default_factory=dict)

    def add(
        self,
        tenant: TenantFixture,
        *,
        table_session_id: uuid.UUID | None = None,
        total_minor: int = 5000,
        paid_minor: int = 0,
        status: str = "OPEN",
        allow_tips: bool = True,
        currency: str = "USD",
        location_id: uuid.UUID | None = None,
    ) -> billing_public.PayableBill:
        bill = billing_public.PayableBill(
            bill_id=uuid.uuid4(),
            tenant_id=tenant.tenant_id,
            location_id=location_id or tenant.location_id,
            table_session_id=table_session_id or uuid.uuid4(),
            table_id=uuid.uuid4(),
            currency=currency,
            total_minor=total_minor,
            paid_minor=paid_minor,
            balance_due_minor=total_minor - paid_minor,
            status=status,
            allow_tips=allow_tips,
            tip_options_percent=(10, 15, 20),
        )
        self.store[bill.bill_id] = bill
        return bill

    def update(self, bill_id: uuid.UUID, **changes: Any) -> None:
        self.store[bill_id] = dataclasses.replace(self.store[bill_id], **changes)

    def get(self, _session: Session, tenant_id: uuid.UUID, bill_id: uuid.UUID) -> billing_public.PayableBill:
        bill = self.store.get(bill_id)
        if bill is None or bill.tenant_id != tenant_id:
            raise NotFound("Bill not found", code="BILL_NOT_FOUND")
        return bill


@pytest.fixture
def bills(monkeypatch: pytest.MonkeyPatch) -> FakeBills:
    fake = FakeBills()
    monkeypatch.setattr(billing_public, "get_payable_bill", fake.get)
    return fake


@dataclass
class Customer:
    ctx: TableSessionContext
    token: str

    @property
    def headers(self) -> dict[str, str]:
        return {"X-Table-Session": self.token}

    def with_key(self, key: str) -> dict[str, str]:
        return {**self.headers, "Idempotency-Key": key}


@dataclass
class Customers:
    sessions: dict[str, TableSessionContext] = field(default_factory=dict)

    def open(self, tenant: TenantFixture, table_session_id: uuid.UUID | None = None) -> Customer:
        ctx = TableSessionContext(
            tenant_id=tenant.tenant_id,
            location_id=tenant.location_id,
            table_id=uuid.uuid4(),
            table_label="T1",
            table_session_id=table_session_id or uuid.uuid4(),
            device_id=uuid.uuid4().hex[:8],
        )
        token = f"test-{uuid.uuid4().hex}"
        self.sessions[token] = ctx
        return Customer(ctx, token)


@pytest.fixture
def customers(app: FastAPI) -> Iterator[Customers]:
    reg = Customers()

    def fake_session(request: Request) -> TableSessionContext:
        ctx = reg.sessions.get(request.headers.get("x-table-session", ""))
        if ctx is None:
            raise Unauthenticated("Table session required")
        return ctx

    app.dependency_overrides[customer_session_dependency] = fake_session
    try:
        yield reg
    finally:
        app.dependency_overrides.pop(customer_session_dependency, None)


@pytest.fixture(autouse=True)
def provider() -> Iterator[fake_gateway.FakeProviderControls]:
    fake_gateway.controls.reset()
    try:
        yield fake_gateway.controls
    finally:
        fake_gateway.controls.reset()
