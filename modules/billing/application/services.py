"""Billing use cases: preview/create bills, discounts, recalculation, payments & refunds."""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from contracts.events import BillCreatedV1, BillSettledV1, PaymentRefundedV1, PaymentSucceededV1
from modules.billing.domain.calculation import (
    BillCalculation,
    CalcSettings,
    DiscountInput,
    DiscountKind,
    LineInput,
    TaxRule,
    calculate_bill,
    split_equal,
)
from modules.billing.domain.model import (
    ACTIVE,
    BILL_LIFECYCLE,
    MAX_SPLIT_PARTS,
    MIN_SPLIT_PARTS,
    BillStatus,
    balance_due,
    overpaid,
    status_for,
)
from modules.billing.infrastructure.models import (
    BillDiscountModel,
    BillLineModel,
    BillModel,
    BillPaymentModel,
    BillRefundModel,
)
from modules.ordering.public import BillableLine, BillableOrder, list_billable_orders
from modules.restaurants.public import (
    LocationSettingsData,
    get_location_settings,
    get_location_settings_version,
)
from modules.tables.public import get_table_session, stop_ordering_for_bill
from shared_kernel.audit import record_audit
from shared_kernel.clock import utcnow
from shared_kernel.errors import Conflict, NotFound, ValidationFailed
from shared_kernel.events import Actor, emit
from shared_kernel.logging import get_logger

log = get_logger("smartserve.billing")
B = BillStatus


# ------------------------------------------------------------------ settings & calculation
def calc_settings(data: LocationSettingsData) -> CalcSettings:
    return CalcSettings(
        prices_include_tax=data.prices_include_tax,
        tax_rules={t.category: TaxRule(t.category, t.name, t.percent) for t in data.tax_rates},
        service_charge_percent=data.service_charge_percent,
        service_charge_taxable=data.service_charge_taxable,
    )


def settings_for_version(
    db: Session, tenant_id: uuid.UUID, location_id: uuid.UUID, version: int
) -> LocationSettingsData:
    """The exact settings a bill was calculated with (version 0 = defaults, never configured)."""
    if version == 0:
        return LocationSettingsData()
    data = get_location_settings_version(db, tenant_id, location_id, version)
    if data is None:  # should not happen; fall back to current and log
        log.error("billing: settings version %s missing; using current", version)
        return get_location_settings(db, tenant_id, location_id).data
    return data


def _discount_inputs(discounts: Sequence[BillDiscountModel]) -> list[DiscountInput]:
    return [DiscountInput(DiscountKind(d.kind), d.percent, d.amount_minor) for d in discounts]


@dataclass(frozen=True)
class Computed:
    orders: list[BillableOrder]
    pairs: list[tuple[BillableOrder, BillableLine]]
    calc: BillCalculation


def compute(
    db: Session,
    tenant_id: uuid.UUID,
    table_session_id: uuid.UUID,
    settings: LocationSettingsData,
    discounts: Sequence[DiscountInput] = (),
) -> Computed:
    orders = list_billable_orders(db, tenant_id, table_session_id)
    pairs = [(o, ln) for o in orders for ln in o.lines]
    calc = calculate_bill(
        [LineInput(str(ln.order_item_id), ln.line_total_minor, ln.tax_category) for _, ln in pairs],
        calc_settings(settings),
        discounts,
    )
    return Computed(orders, pairs, calc)


def _lines_from(bill: BillModel, c: Computed) -> list[BillLineModel]:
    out: list[BillLineModel] = []
    for pos, ((order, ln), res) in enumerate(zip(c.pairs, c.calc.lines, strict=True)):
        out.append(
            BillLineModel(
                id=uuid.uuid4(),
                tenant_id=bill.tenant_id,
                bill_id=bill.id,
                position=pos,
                order_id=order.order_id,
                order_number=order.order_number,
                order_item_id=ln.order_item_id,
                menu_item_id=ln.menu_item_id,
                name=ln.name,
                quantity=ln.quantity,
                unit_price_minor=ln.unit_price_minor,
                line_total_minor=ln.line_total_minor,
                discount_minor=res.discount_minor,
                tax_category=res.tax_category,
                tax_percent=res.tax_percent,
                tax_minor=res.tax_minor,
                modifiers=[{"name": m.name, "price_delta_minor": m.price_delta_minor} for m in ln.modifiers],
            )
        )
    return out


def taxes_json(calc: BillCalculation) -> list[dict[str, object]]:
    return [
        {
            "category": t.category,
            "name": t.name,
            "percent": str(t.percent),
            "taxable_minor": t.taxable_minor,
            "tax_minor": t.tax_minor,
        }
        for t in calc.taxes
    ]


def _apply_calc(bill: BillModel, c: Computed) -> None:
    calc = c.calc
    bill.lines = _lines_from(bill, c)
    bill.subtotal_minor = calc.subtotal_minor
    bill.discount_minor = calc.discount_minor
    bill.service_charge_minor = calc.service_charge_minor
    bill.tax_minor = calc.tax_minor
    bill.tax_included = calc.tax_included
    bill.total_minor = calc.total_minor
    bill.taxes = taxes_json(calc)


def allow_tips(data: LocationSettingsData) -> bool:
    return bool(data.tip_options_percent) or data.allow_custom_tip


# ------------------------------------------------------------------ locking / loading
def lock_table_session(db: Session, table_session_id: uuid.UUID) -> None:
    """Same advisory lock key as ordering's submit: bills and orders of one session never race."""
    db.execute(
        select(func.pg_advisory_xact_lock(func.hashtextextended(f"table_session:{table_session_id}", 0)))
    )


def get_bill(
    db: Session,
    tenant_id: uuid.UUID,
    bill_id: uuid.UUID,
    *,
    location_id: uuid.UUID | None = None,
    lock: bool = False,
) -> BillModel:
    q = select(BillModel).where(BillModel.id == bill_id, BillModel.tenant_id == tenant_id)
    if location_id is not None:
        q = q.where(BillModel.location_id == location_id)
    if lock:
        q = q.with_for_update().execution_options(populate_existing=True)
    bill = db.execute(q).scalar_one_or_none()
    if bill is None:
        raise NotFound("Bill not found", code="BILL_NOT_FOUND")
    return bill


def session_bill(
    db: Session, tenant_id: uuid.UUID, table_session_id: uuid.UUID, *, lock: bool = False
) -> BillModel | None:
    """The session's non-void bill, if any."""
    q = select(BillModel).where(
        BillModel.tenant_id == tenant_id,
        BillModel.table_session_id == table_session_id,
        BillModel.status != B.VOID,
    )
    if lock:
        q = q.with_for_update().execution_options(populate_existing=True)
    return db.execute(q).scalar_one_or_none()


def list_bills(
    db: Session,
    tenant_id: uuid.UUID,
    location_id: uuid.UUID,
    statuses: Sequence[str] = (),
    limit: int = 50,
    offset: int = 0,
) -> tuple[list[BillModel], int]:
    q = select(BillModel).where(BillModel.tenant_id == tenant_id, BillModel.location_id == location_id)
    if statuses:
        q = q.where(BillModel.status.in_(list(statuses)))
    total = db.execute(select(func.count()).select_from(q.subquery())).scalar_one()
    rows = db.execute(q.order_by(BillModel.created_at.desc()).limit(limit).offset(offset)).scalars()
    return list(rows), int(total)


# ------------------------------------------------------------------ status & events
def _emit(
    db: Session, bill: BillModel, event_type: str, payload: BillCreatedV1 | BillSettledV1, actor: Actor
) -> None:
    emit(
        db,
        event_type,
        tenant_id=bill.tenant_id,
        location_id=bill.location_id,
        aggregate_id=bill.id,
        payload=payload,
        actor=actor,
        aggregate_version=bill.version,
    )


def _sync_status(db: Session, bill: BillModel, actor: Actor) -> None:
    """Move an active bill to the status its money implies; emit bill.settled exactly once."""
    current = B(bill.status)
    if current not in ACTIVE:
        return
    target = status_for(bill.total_minor, bill.paid_minor, bool(bill.lines))
    if target is current:
        return
    BILL_LIFECYCLE.check(current, target)
    bill.status = target
    bill.version += 1
    if target is B.SETTLED:
        bill.settled_at = utcnow()
        _emit(
            db,
            bill,
            "bill.settled.v1",
            BillSettledV1(
                bill_id=bill.id,
                table_session_id=bill.table_session_id,
                table_id=bill.table_id,
                currency=bill.currency,
                total_minor=bill.total_minor,
                paid_minor=bill.paid_minor,
                tip_minor=bill.tip_minor,
            ),
            actor,
        )


# ------------------------------------------------------------------ use cases
def preview(
    db: Session, tenant_id: uuid.UUID, location_id: uuid.UUID, table_session_id: uuid.UUID
) -> tuple[LocationSettingsData, int, Computed]:
    """What the bill would be now (current settings, no discounts). Never persists or emits."""
    vs = get_location_settings(db, tenant_id, location_id)
    return vs.data, vs.version, compute(db, tenant_id, table_session_id, vs.data)


def create_or_get_bill(
    db: Session,
    *,
    tenant_id: uuid.UUID,
    location_id: uuid.UUID,
    table_session_id: uuid.UUID,
    actor: Actor,
) -> tuple[BillModel, bool]:
    """Return the session's bill, creating it (and emitting bill.created) if none exists."""
    info = get_table_session(db, tenant_id, table_session_id)
    if info.location_id != location_id:
        raise NotFound("Table session not found", code="TABLE_SESSION_NOT_FOUND")
    lock_table_session(db, table_session_id)
    existing = session_bill(db, tenant_id, table_session_id)
    if existing is not None:
        return existing, False
    if info.status != "OPEN":
        raise Conflict("The table session is closed", code="TABLE_SESSION_CLOSED")

    vs = get_location_settings(db, tenant_id, location_id)
    c = compute(db, tenant_id, table_session_id, vs.data)
    if not c.pairs:
        raise Conflict("There is nothing to bill yet", code="NOTHING_TO_BILL")
    currencies = {o.currency for o in c.orders}
    if currencies != {vs.data.currency}:
        raise Conflict("Orders and location use different currencies", code="CURRENCY_MISMATCH")
    bill = BillModel(
        id=uuid.uuid4(),
        tenant_id=tenant_id,
        location_id=location_id,
        table_session_id=table_session_id,
        table_id=info.table_id,
        table_label=info.table_label,
        currency=vs.data.currency,
        settings_version=vs.version,
        status=B.OPEN,
        paid_minor=0,
        tip_minor=0,
        refunded_minor=0,
        allow_tips=allow_tips(vs.data),
        allow_custom_tip=vs.data.allow_custom_tip,
        tip_options_percent=list(vs.data.tip_options_percent),
        version=1,
        opened_by_type=actor.type,
        opened_by_id=actor.id,
    )
    _apply_calc(bill, c)
    db.add(bill)
    db.flush()
    _emit(
        db,
        bill,
        "bill.created.v1",
        BillCreatedV1(
            bill_id=bill.id,
            table_session_id=bill.table_session_id,
            table_id=bill.table_id,
            currency=bill.currency,
            total_minor=bill.total_minor,
        ),
        actor,
    )
    # close the table to new orders now, not when bill.created is consumed: an order accepted in
    # that gap could be left unbilled if the bill is settled before billing sees the order
    stop_ordering_for_bill(db, tenant_id, table_session_id, bill.id, actor)
    _sync_status(db, bill, actor)  # e.g. a bill of zero-priced items is settled at once
    db.flush()
    return bill, True


def recalculate(db: Session, bill: BillModel, actor: Actor, reason: str) -> bool:
    """Re-derive lines/totals of an ACTIVE bill from current orders + its discounts, using the
    settings version stored on the bill. Returns True if the total changed."""
    if B(bill.status) not in ACTIVE:
        return False
    data = settings_for_version(db, bill.tenant_id, bill.location_id, bill.settings_version)
    c = compute(db, bill.tenant_id, bill.table_session_id, data, _discount_inputs(bill.discounts))
    before = bill.total_minor
    _apply_calc(bill, c)
    bill.version += 1
    changed = before != bill.total_minor
    if changed:
        record_audit(
            db,
            tenant_id=bill.tenant_id,
            location_id=bill.location_id,
            actor=actor,
            action="bill.recalculated",
            resource_type="bill",
            resource_id=bill.id,
            details={"reason": reason, "total_before_minor": before, "total_after_minor": bill.total_minor},
        )
        extra = overpaid(bill.total_minor, bill.paid_minor)
        if extra > 0 and overpaid(before, bill.paid_minor) < extra:
            # e.g. an item was cancelled after a partial payment: money must go back to a guest
            record_audit(
                db,
                tenant_id=bill.tenant_id,
                location_id=bill.location_id,
                actor=actor,
                action="bill.overpayment",
                resource_type="bill",
                resource_id=bill.id,
                details={
                    "reason": reason,
                    "overpaid_minor": extra,
                    "total_before_minor": before,
                    "total_after_minor": bill.total_minor,
                    "paid_minor": bill.paid_minor,
                },
            )
    db.flush()
    _sync_status(db, bill, actor)
    return changed


def add_discount(
    db: Session,
    bill: BillModel,
    *,
    kind: DiscountKind,
    percent: Decimal | None,
    amount_minor: int | None,
    reason: str,
    actor: Actor,
) -> BillModel:
    if B(bill.status) is not B.OPEN or bill.paid_minor != 0:
        raise Conflict(
            "Discounts can only be added before any payment is applied",
            code="BILL_HAS_PAYMENTS" if bill.paid_minor else "BILL_NOT_OPEN",
            details=[{"status": bill.status, "paid_minor": bill.paid_minor}],
        )
    before = bill.total_minor
    discount = BillDiscountModel(
        id=uuid.uuid4(),
        tenant_id=bill.tenant_id,
        bill_id=bill.id,
        kind=kind,
        percent=percent if kind is DiscountKind.PERCENT else None,
        amount_minor=amount_minor if kind is DiscountKind.AMOUNT else None,
        reason=reason,
        created_by_type=actor.type,
        created_by_id=actor.id,
        created_at=utcnow(),
    )
    db.add(discount)
    bill.discounts.append(discount)
    db.flush()
    recalculate(db, bill, actor, "discount_added")
    record_audit(
        db,
        tenant_id=bill.tenant_id,
        location_id=bill.location_id,
        actor=actor,
        action="bill.discount_applied",
        resource_type="bill",
        resource_id=bill.id,
        details={
            "discount_id": str(discount.id),
            "kind": str(kind),
            "percent": str(percent) if percent is not None else None,
            "amount_minor": amount_minor,
            "reason": reason,
            "total_before_minor": before,
            "total_after_minor": bill.total_minor,
            "discount_total_minor": bill.discount_minor,
        },
    )
    return bill


def on_orders_changed(
    db: Session,
    tenant_id: uuid.UUID,
    table_session_id: uuid.UUID,
    actor: Actor,
    why: str,
    order_id: uuid.UUID | None = None,
) -> None:
    """An order of the session was submitted/cancelled/rejected: keep an active bill in sync.

    A SETTLED bill is an immutable snapshot and is never recalculated. A change to its orders
    means money is now wrong (an unbilled order, or a paid order that was cancelled/rejected),
    so it is logged and audited for a human to charge or refund."""
    bill = session_bill(db, tenant_id, table_session_id, lock=True)
    if bill is None:
        return
    if B(bill.status) in ACTIVE:
        recalculate(db, bill, actor, why)
        return
    action = (
        "bill.order_after_settlement" if why == "order.submitted" else "bill.order_changed_after_settlement"
    )
    log.warning(
        "billing: order changed after the bill was settled",
        extra={"ctx": {"bill_id": str(bill.id), "change": why}},
    )
    record_audit(
        db,
        tenant_id=bill.tenant_id,
        location_id=bill.location_id,
        actor=actor,
        action=action,
        resource_type="bill",
        resource_id=bill.id,
        details={
            "status": bill.status,
            "change": why,
            "order_id": str(order_id) if order_id else None,
            "total_minor": bill.total_minor,
            "paid_minor": bill.paid_minor,
        },
    )


def apply_payment(db: Session, tenant_id: uuid.UUID, p: PaymentSucceededV1, actor: Actor) -> None:
    """Apply a verified payment once per payment_id. Never raises for money problems: mismatches
    and overpayments are recorded and audited for humans to resolve."""
    try:
        bill = get_bill(db, tenant_id, p.bill_id, lock=True)
    except NotFound:
        log.error(
            "billing: payment for unknown bill ignored", extra={"ctx": {"payment_id": str(p.payment_id)}}
        )
        return
    seen = db.execute(
        select(BillPaymentModel.id).where(BillPaymentModel.payment_id == p.payment_id)
    ).scalar_one_or_none()
    if seen is not None:
        return  # duplicate (different event id, same payment)
    currency_ok = p.currency == bill.currency
    applicable = currency_ok and B(bill.status) is not B.VOID and p.amount_minor >= 0 and p.tip_minor >= 0
    db.add(
        BillPaymentModel(
            id=uuid.uuid4(),
            tenant_id=tenant_id,
            bill_id=bill.id,
            payment_id=p.payment_id,
            amount_minor=p.amount_minor,
            tip_minor=p.tip_minor,
            currency=p.currency,
            method=p.method,
            provider=p.provider,
            applied=applicable,
            applied_at=utcnow(),
        )
    )
    audit_base = {"payment_id": str(p.payment_id), "amount_minor": p.amount_minor, "currency": p.currency}
    if not applicable:
        record_audit(
            db,
            tenant_id=tenant_id,
            location_id=bill.location_id,
            actor=actor,
            action="bill.payment_not_applied",
            resource_type="bill",
            resource_id=bill.id,
            details={**audit_base, "bill_currency": bill.currency, "bill_status": bill.status},
        )
        return
    was_settled = B(bill.status) is B.SETTLED
    bill.paid_minor += p.amount_minor
    bill.tip_minor += p.tip_minor
    bill.version += 1
    extra = overpaid(bill.total_minor, bill.paid_minor)
    if extra > 0:
        record_audit(
            db,
            tenant_id=tenant_id,
            location_id=bill.location_id,
            actor=actor,
            action="bill.overpayment",
            resource_type="bill",
            resource_id=bill.id,
            details={**audit_base, "overpaid_minor": extra, "after_settlement": was_settled},
        )
    db.flush()
    _sync_status(db, bill, actor)


def record_refund(db: Session, tenant_id: uuid.UUID, p: PaymentRefundedV1, actor: Actor) -> None:
    """Record once per refund_id. Refunds never reopen a bill or change its balance."""
    try:
        bill = get_bill(db, tenant_id, p.bill_id, lock=True)
    except NotFound:
        log.error("billing: refund for unknown bill ignored", extra={"ctx": {"refund_id": str(p.refund_id)}})
        return
    seen = db.execute(
        select(BillRefundModel.id).where(BillRefundModel.refund_id == p.refund_id)
    ).scalar_one_or_none()
    if seen is not None:
        return
    db.add(
        BillRefundModel(
            id=uuid.uuid4(),
            tenant_id=tenant_id,
            bill_id=bill.id,
            refund_id=p.refund_id,
            payment_id=p.payment_id,
            amount_minor=p.amount_minor,
            currency=p.currency,
            recorded_at=utcnow(),
        )
    )
    bill.refunded_minor += p.amount_minor
    bill.version += 1
    record_audit(
        db,
        tenant_id=tenant_id,
        location_id=bill.location_id,
        actor=actor,
        action="bill.refund_recorded",
        resource_type="bill",
        resource_id=bill.id,
        details={
            "refund_id": str(p.refund_id),
            "payment_id": str(p.payment_id),
            "amount_minor": p.amount_minor,
            "refunded_total_minor": bill.refunded_minor,
        },
    )


def split_bill_equal(db: Session, bill: BillModel, parts: int) -> list[int]:
    """Equal split of the balance due (remainder to the first parts). Nothing is persisted:
    each guest then pays their allocation through payments."""
    policy = get_location_settings(db, bill.tenant_id, bill.location_id).data.split_bill_policy
    if policy == "disabled":
        raise ValidationFailed(
            "Splitting the bill is not enabled here; please ask staff", code="SPLIT_DISABLED"
        )
    if not MIN_SPLIT_PARTS <= parts <= MAX_SPLIT_PARTS:
        raise ValidationFailed(
            f"parts must be between {MIN_SPLIT_PARTS} and {MAX_SPLIT_PARTS}", code="INVALID_SPLIT_PARTS"
        )
    due = balance_due(bill.total_minor, bill.paid_minor)
    if due == 0:
        raise Conflict("Nothing is left to pay on this bill", code="BILL_NOTHING_DUE")
    return split_equal(due, parts)
