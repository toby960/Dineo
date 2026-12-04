"""Public interface of the billing module.  CONTRACT — signatures fixed by the lead."""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from sqlalchemy.orm import Session

from shared_kernel.registry import ModuleRegistry


@dataclass(frozen=True)
class PayableBill:
    bill_id: uuid.UUID
    tenant_id: uuid.UUID
    location_id: uuid.UUID
    table_session_id: uuid.UUID
    table_id: uuid.UUID
    currency: str
    total_minor: int
    paid_minor: int
    balance_due_minor: int
    status: str  # "OPEN" | "PARTIALLY_PAID" | "SETTLED" | "VOID"
    allow_tips: bool
    tip_options_percent: tuple[int, ...]


def get_payable_bill(session: Session, tenant_id: uuid.UUID, bill_id: uuid.UUID) -> PayableBill:
    """Raises NotFound for unknown/other-tenant bills. Read-only."""
    from modules.billing.application.public_queries import get_payable_bill as impl

    return impl(session, tenant_id, bill_id)


def register(registry: ModuleRegistry) -> None:
    from modules.billing.api.routes import router
    from modules.billing.application.consumers import subscribe

    registry.add_router(router)
    subscribe(registry)
