"""Implementations behind modules.ordering.public (read-only)."""

from __future__ import annotations

import uuid

from sqlalchemy import exists, select
from sqlalchemy.orm import Session

from modules.ordering.application.services import billable_orders
from modules.ordering.domain.model import UNFINISHED, ItemStatus
from modules.ordering.infrastructure.models import OrderModel
from modules.ordering.public import BillableLine, BillableModifier, BillableOrder


def list_billable_orders(
    session: Session, tenant_id: uuid.UUID, table_session_id: uuid.UUID
) -> list[BillableOrder]:
    out: list[BillableOrder] = []
    for o in billable_orders(session, tenant_id, table_session_id):
        lines = tuple(
            BillableLine(
                order_item_id=i.id,
                menu_item_id=i.menu_item_id,
                name=i.name,
                quantity=i.quantity,
                unit_price_minor=i.unit_price_minor,
                line_total_minor=i.line_total_minor,
                tax_category=i.tax_category,
                modifiers=tuple(BillableModifier(m.name, m.price_delta_minor) for m in i.modifiers),
            )
            for i in o.items
            if i.status != ItemStatus.CANCELLED
        )
        out.append(BillableOrder(o.id, o.number, o.status, o.currency, lines))
    return out


def has_unfinished_orders(session: Session, tenant_id: uuid.UUID, table_session_id: uuid.UUID) -> bool:
    return bool(
        session.execute(
            select(
                exists().where(
                    OrderModel.tenant_id == tenant_id,
                    OrderModel.table_session_id == table_session_id,
                    OrderModel.status.in_([s.value for s in UNFINISHED]),
                )
            )
        ).scalar()
    )
