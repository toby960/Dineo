"""Implementations behind modules.billing.public (read-only)."""

from __future__ import annotations

import uuid

from sqlalchemy.orm import Session

from modules.billing.application.services import get_bill
from modules.billing.domain.model import balance_due
from modules.billing.public import PayableBill


def get_payable_bill(session: Session, tenant_id: uuid.UUID, bill_id: uuid.UUID) -> PayableBill:
    bill = get_bill(session, tenant_id, bill_id)
    return PayableBill(
        bill_id=bill.id,
        tenant_id=bill.tenant_id,
        location_id=bill.location_id,
        table_session_id=bill.table_session_id,
        table_id=bill.table_id,
        currency=bill.currency,
        total_minor=bill.total_minor,
        paid_minor=bill.paid_minor,
        balance_due_minor=balance_due(bill.total_minor, bill.paid_minor),
        status=bill.status,
        allow_tips=bill.allow_tips,
        tip_options_percent=tuple(bill.tip_options_percent),
    )
