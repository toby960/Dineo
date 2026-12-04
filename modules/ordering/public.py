"""Public interface of the ordering module.  CONTRACT — signatures fixed by the lead."""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from sqlalchemy.orm import Session

from shared_kernel.registry import ModuleRegistry


@dataclass(frozen=True)
class BillableModifier:
    name: str
    price_delta_minor: int


@dataclass(frozen=True)
class BillableLine:
    order_item_id: uuid.UUID
    menu_item_id: uuid.UUID
    name: str
    quantity: int
    unit_price_minor: int  # includes modifier deltas
    line_total_minor: int
    tax_category: str
    modifiers: tuple[BillableModifier, ...]


@dataclass(frozen=True)
class BillableOrder:
    order_id: uuid.UUID
    order_number: str
    status: str
    currency: str
    lines: tuple[BillableLine, ...]  # cancelled items excluded


def list_billable_orders(
    session: Session, tenant_id: uuid.UUID, table_session_id: uuid.UUID
) -> list[BillableOrder]:
    """All orders of the table session that are billable (not DRAFT/REJECTED/CANCELLED),
    oldest first, with cancelled items removed. Empty list if none."""
    from modules.ordering.application.public_queries import list_billable_orders as impl

    return impl(session, tenant_id, table_session_id)


def has_unfinished_orders(session: Session, tenant_id: uuid.UUID, table_session_id: uuid.UUID) -> bool:
    """True if any order is SUBMITTED/ACCEPTED/IN_PREPARATION/READY (not yet served/closed)."""
    from modules.ordering.application.public_queries import has_unfinished_orders as impl

    return impl(session, tenant_id, table_session_id)


def register(registry: ModuleRegistry) -> None:
    from modules.ordering.api.routes import router
    from modules.ordering.application.consumers import subscribe

    registry.add_router(router)
    subscribe(registry)
