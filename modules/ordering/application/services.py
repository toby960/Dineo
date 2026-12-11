"""Ordering use cases. Every state change goes through `_transition` (history + events)."""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date

from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from contracts.events import (
    OrderAcceptedV1,
    OrderCancelledV1,
    OrderItemModifierV1,
    OrderItemV1,
    OrderReadyV1,
    OrderRejectedV1,
    OrderServedV1,
    OrderStatusChangedV1,
    OrderSubmittedV1,
)
from modules.menu.public import OrderableItem, get_orderable_items
from modules.ordering.domain.model import (
    CUSTOMER_CANCELLABLE,
    ITEM_CANCELLABLE_ORDER_STATES,
    MAX_REASON,
    NOT_BILLABLE,
    ORDER_LIFECYCLE,
    SERVABLE,
    SERVED_STATES,
    ChosenModifier,
    GroupSpec,
    ItemStatus,
    LinePrice,
    OptionSpec,
    OrderSource,
    OrderStatus,
    business_date,
    format_order_number,
    price_line,
    ready_when_all_items_ready,
    sanitize_text,
    validate_modifiers,
    within_cancel_window,
)
from modules.ordering.infrastructure.counters import allocate_order_number
from modules.ordering.infrastructure.models import (
    OrderItemModel,
    OrderItemModifierModel,
    OrderModel,
    OrderStatusHistoryModel,
)
from modules.restaurants.public import get_location_settings
from modules.tables.public import assert_session_accepts_orders
from shared_kernel.audit import record_audit
from shared_kernel.clock import utcnow
from shared_kernel.errors import Conflict, NotFound, ValidationFailed
from shared_kernel.events import Actor, emit
from shared_kernel.logging import get_logger

log = get_logger("smartserve.ordering")
S = OrderStatus

_TIMESTAMP_FIELD: dict[OrderStatus, str] = {
    S.ACCEPTED: "accepted_at",
    S.REJECTED: "rejected_at",
    S.IN_PREPARATION: "preparation_started_at",
    S.READY: "ready_at",
    S.SERVED: "served_at",
    S.PARTIALLY_FULFILLED: "served_at",
    S.COMPLETED: "completed_at",
    S.CANCELLED: "cancelled_at",
}


@dataclass(frozen=True)
class CartLine:
    menu_item_id: uuid.UUID
    quantity: int
    modifier_option_ids: tuple[uuid.UUID, ...]
    special_instructions: str | None


@dataclass(frozen=True)
class _PricedLine:
    line: CartLine
    item: OrderableItem
    modifiers: list[ChosenModifier]
    price: LinePrice


# ------------------------------------------------------------------ locking / loading
def lock_table_session(db: Session, table_session_id: uuid.UUID) -> None:
    """Transaction-scoped advisory lock shared with billing's bill creation, so an order and
    the session's bill are never created concurrently (no order can be missed by a bill)."""
    db.execute(
        select(func.pg_advisory_xact_lock(func.hashtextextended(f"table_session:{table_session_id}", 0)))
    )


def get_order(
    db: Session,
    tenant_id: uuid.UUID,
    order_id: uuid.UUID,
    *,
    location_id: uuid.UUID | None = None,
    table_session_id: uuid.UUID | None = None,
    lock: bool = False,
) -> OrderModel:
    q = select(OrderModel).where(OrderModel.id == order_id, OrderModel.tenant_id == tenant_id)
    if location_id is not None:
        q = q.where(OrderModel.location_id == location_id)
    if table_session_id is not None:
        q = q.where(OrderModel.table_session_id == table_session_id)
    if lock:
        q = q.with_for_update().execution_options(populate_existing=True)
    order = db.execute(q).scalar_one_or_none()
    if order is None:
        raise NotFound("Order not found", code="ORDER_NOT_FOUND")
    return order


def list_orders(
    db: Session,
    tenant_id: uuid.UUID,
    *,
    location_id: uuid.UUID | None = None,
    table_session_id: uuid.UUID | None = None,
    statuses: Sequence[str] | None = None,
    limit: int = 100,
    offset: int = 0,
) -> tuple[list[OrderModel], int]:
    q = select(OrderModel).where(OrderModel.tenant_id == tenant_id)
    if location_id is not None:
        q = q.where(OrderModel.location_id == location_id)
    if table_session_id is not None:
        q = q.where(OrderModel.table_session_id == table_session_id)
    if statuses:
        q = q.where(OrderModel.status.in_(list(statuses)))
    total = db.execute(select(func.count()).select_from(q.subquery())).scalar_one()
    rows = db.execute(q.order_by(OrderModel.submitted_at.desc()).limit(limit).offset(offset)).scalars()
    return list(rows), int(total)


def history_of(db: Session, tenant_id: uuid.UUID, order_id: uuid.UUID) -> list[OrderStatusHistoryModel]:
    return list(
        db.execute(
            select(OrderStatusHistoryModel)
            .where(
                OrderStatusHistoryModel.tenant_id == tenant_id, OrderStatusHistoryModel.order_id == order_id
            )
            .order_by(OrderStatusHistoryModel.occurred_at, OrderStatusHistoryModel.id)
        ).scalars()
    )


# ------------------------------------------------------------------ transitions & events
def _history(
    db: Session,
    order: OrderModel,
    from_status: str | None,
    to_status: str,
    actor: Actor,
    reason: str | None,
    details: dict[str, object] | None = None,
) -> None:
    db.add(
        OrderStatusHistoryModel(
            tenant_id=order.tenant_id,
            order_id=order.id,
            from_status=from_status,
            to_status=to_status,
            actor_type=actor.type,
            actor_id=actor.id,
            reason=reason,
            details=details or {},
            occurred_at=utcnow(),
        )
    )


def _emit(db: Session, order: OrderModel, event_type: str, payload: BaseModel, actor: Actor) -> None:
    emit(
        db,
        event_type,
        tenant_id=order.tenant_id,
        location_id=order.location_id,
        aggregate_id=order.id,
        payload=payload,
        actor=actor,
        aggregate_version=order.version,
    )


def _transition(
    db: Session, order: OrderModel, target: OrderStatus, actor: Actor, reason: str | None
) -> None:
    current = OrderStatus(order.status)
    ORDER_LIFECYCLE.check(current, target)
    order.status = target
    order.version += 1
    field = _TIMESTAMP_FIELD.get(target)
    if field is not None and getattr(order, field) is None:
        setattr(order, field, utcnow())
    if reason is not None:
        order.status_reason = reason
    _history(db, order, current, target, actor, reason)
    _emit(
        db,
        order,
        "order.status_changed.v1",
        OrderStatusChangedV1(
            order_id=order.id, table_session_id=order.table_session_id, from_status=current, status=target
        ),
        actor,
    )


def _items_payload(order: OrderModel) -> list[OrderItemV1]:
    return [
        OrderItemV1(
            order_item_id=i.id,
            menu_item_id=i.menu_item_id,
            name=i.name,
            quantity=i.quantity,
            unit_price_minor=i.unit_price_minor,
            line_total_minor=i.line_total_minor,
            modifiers=[
                OrderItemModifierV1(
                    modifier_option_id=m.modifier_option_id,
                    name=m.name,
                    price_delta_minor=m.price_delta_minor,
                )
                for m in i.modifiers
            ],
            special_instructions=i.special_instructions,
            station_ids=[uuid.UUID(s) for s in i.station_ids],
            tax_category=i.tax_category,
        )
        for i in order.items
        if i.status != ItemStatus.CANCELLED
    ]


def _emit_accepted(db: Session, order: OrderModel, actor: Actor) -> None:
    _emit(
        db,
        order,
        "order.accepted.v1",
        OrderAcceptedV1(
            order_id=order.id, order_number=order.number, table_session_id=order.table_session_id
        ),
        actor,
    )


def _emit_ready(db: Session, order: OrderModel, actor: Actor) -> None:
    _emit(
        db,
        order,
        "order.ready.v1",
        OrderReadyV1(
            order_id=order.id,
            order_number=order.number,
            table_session_id=order.table_session_id,
            table_id=order.table_id,
            table_label=order.table_label,
        ),
        actor,
    )


def _recompute_subtotal(order: OrderModel) -> None:
    order.subtotal_minor = sum(i.line_total_minor for i in order.items if i.status != ItemStatus.CANCELLED)


def _maybe_ready(db: Session, order: OrderModel, actor: Actor) -> None:
    """ACCEPTED/IN_PREPARATION ⇒ READY once every non-cancelled item is READY (emits order.ready
    exactly once because the transition itself is guarded)."""
    if not ready_when_all_items_ready([ItemStatus(i.status) for i in order.items]):
        return
    if order.status == S.ACCEPTED:
        _transition(db, order, S.IN_PREPARATION, actor, None)
    if order.status == S.IN_PREPARATION:
        _transition(db, order, S.READY, actor, None)
        _emit_ready(db, order, actor)


# ------------------------------------------------------------------ submit
def _next_number(tenant_id: uuid.UUID, location_id: uuid.UUID, timezone: str) -> tuple[str, date]:
    """Allocated in its own autocommit statement (see infrastructure/counters.py), so submits of
    one location are not serialized on the counter row until commit."""
    day = business_date(utcnow(), timezone)
    return format_order_number(allocate_order_number(tenant_id, location_id, day)), day


def submit_order(
    db: Session,
    *,
    tenant_id: uuid.UUID,
    location_id: uuid.UUID,
    table_session_id: uuid.UUID,
    source: OrderSource,
    actor: Actor,
    lines: Sequence[CartLine],
) -> OrderModel:
    if not lines:
        raise ValidationFailed("The order has no items", code="ORDER_EMPTY")
    settings = get_location_settings(db, tenant_id, location_id).data
    if settings.payment_timing == "before_preparation":
        raise Conflict(
            "Pay-before-preparation ordering is not supported yet; please ask staff",
            code="PAYMENT_TIMING_UNSUPPORTED",
        )

    lock_table_session(db, table_session_id)
    info = assert_session_accepts_orders(db, tenant_id, table_session_id)
    if info.location_id != location_id:
        raise NotFound("Table session not found", code="TABLE_SESSION_NOT_FOUND")

    snapshot = get_orderable_items(db, tenant_id, location_id, [ln.menu_item_id for ln in lines])
    unavailable: list[dict[str, str]] = []
    for ln in lines:
        item = snapshot.items.get(ln.menu_item_id)
        if item is None:
            unavailable.append({"menu_item_id": str(ln.menu_item_id), "reason": "not_on_menu"})
        elif not item.is_available:
            unavailable.append({"menu_item_id": str(ln.menu_item_id), "reason": "unavailable"})
    if unavailable:
        raise Conflict(
            "One or more selected items are no longer available.",
            code="ORDER_ITEM_UNAVAILABLE",
            details=unavailable,
        )

    priced: list[_PricedLine] = []
    modifier_problems: list[dict[str, str]] = []
    for idx, ln in enumerate(lines):
        item = snapshot.items[ln.menu_item_id]
        if item.currency != settings.currency:
            raise Conflict(
                "Menu currency does not match the location currency; please ask staff",
                code="CURRENCY_MISMATCH",
            )
        groups = [
            GroupSpec(
                g.id,
                g.name,
                g.min_select,
                g.max_select,
                tuple(OptionSpec(o.id, o.name, o.price_delta_minor, o.is_available) for o in g.options),
            )
            for g in item.modifier_groups
        ]
        chosen, problems = validate_modifiers(groups, ln.modifier_option_ids)
        for p in problems:
            modifier_problems.append({"line": str(idx), "menu_item_id": str(item.id), **p})
        priced.append(_PricedLine(ln, item, chosen, price_line(item.price_minor, chosen, ln.quantity)))
    if modifier_problems:
        raise ValidationFailed(
            "The selected options are not valid for this item.",
            code="INVALID_MODIFIERS",
            details=modifier_problems,
        )

    number, day = _next_number(tenant_id, location_id, settings.timezone)
    requires_acceptance = settings.order_acceptance == "manual"
    now = utcnow()
    order = OrderModel(
        id=uuid.uuid4(),
        tenant_id=tenant_id,
        location_id=location_id,
        number=number,
        business_date=day,
        table_session_id=info.table_session_id,
        table_id=info.table_id,
        table_label=info.table_label,
        source=source,
        status=S.SUBMITTED,
        menu_version_id=snapshot.menu_version_id,
        currency=settings.currency,
        subtotal_minor=0,
        requires_acceptance=requires_acceptance,
        placed_by_type=actor.type,
        placed_by_id=actor.id,
        version=1,
        submitted_at=now,
    )
    db.add(order)
    for pos, pl in enumerate(priced):
        oi = OrderItemModel(
            id=uuid.uuid4(),
            tenant_id=tenant_id,
            order_id=order.id,
            position=pos,
            menu_item_id=pl.item.id,
            name=pl.item.name,
            quantity=pl.line.quantity,
            base_price_minor=pl.item.price_minor,
            unit_price_minor=pl.price.unit_price_minor,
            line_total_minor=pl.price.line_total_minor,
            tax_category=pl.item.tax_category,
            station_ids=[str(s) for s in pl.item.station_ids],
            special_instructions=sanitize_text(pl.line.special_instructions),
            status=ItemStatus.QUEUED,
        )
        oi.modifiers = [
            OrderItemModifierModel(
                id=uuid.uuid4(),
                tenant_id=tenant_id,
                order_item_id=oi.id,
                position=mpos,
                modifier_group_id=m.group_id,
                group_name=m.group_name,
                modifier_option_id=m.option_id,
                name=m.name,
                price_delta_minor=m.price_delta_minor,
            )
            for mpos, m in enumerate(pl.modifiers)
        ]
        order.items.append(oi)
    _recompute_subtotal(order)
    db.flush()

    _history(db, order, None, S.SUBMITTED, actor, None, {"source": str(source)})
    _emit(
        db,
        order,
        "order.submitted.v1",
        OrderSubmittedV1(
            order_id=order.id,
            order_number=order.number,
            table_session_id=order.table_session_id,
            table_id=order.table_id,
            table_label=order.table_label,
            source=source.value,
            menu_version_id=order.menu_version_id,
            currency=order.currency,
            subtotal_minor=order.subtotal_minor,
            items=_items_payload(order),
            requires_acceptance=requires_acceptance,
        ),
        actor,
    )
    if not requires_acceptance:
        _transition(db, order, S.ACCEPTED, Actor.system("ordering.auto_accept"), None)
        _emit_accepted(db, order, Actor.system("ordering.auto_accept"))
    db.flush()
    return order


# ------------------------------------------------------------------ staff / customer actions
def accept_order(db: Session, order: OrderModel, actor: Actor) -> OrderModel:
    if order.status == S.ACCEPTED:
        return order  # idempotent repeat
    _transition(db, order, S.ACCEPTED, actor, None)
    _emit_accepted(db, order, actor)
    return order


def reject_order(db: Session, order: OrderModel, actor: Actor, reason: str) -> OrderModel:
    if order.status == S.REJECTED:
        return order
    clean = sanitize_text(reason, MAX_REASON) or "rejected"
    _transition(db, order, S.REJECTED, actor, clean)
    _emit(
        db,
        order,
        "order.rejected.v1",
        OrderRejectedV1(order_id=order.id, table_session_id=order.table_session_id, reason=clean),
        actor,
    )
    record_audit(
        db,
        tenant_id=order.tenant_id,
        location_id=order.location_id,
        actor=actor,
        action="order.rejected",
        resource_type="order",
        resource_id=order.id,
        details={"reason": clean, "order_number": order.number},
    )
    return order


def _cancel_whole(db: Session, order: OrderModel, actor: Actor, reason: str) -> None:
    item_ids = [i.id for i in order.items if i.status != ItemStatus.CANCELLED]
    now = utcnow()
    for i in order.items:
        if i.status != ItemStatus.CANCELLED:
            i.status = ItemStatus.CANCELLED
            i.cancelled_at = now
    _recompute_subtotal(order)  # subtotal covers non-cancelled items only (0 once cancelled)
    _transition(db, order, S.CANCELLED, actor, reason)
    _emit(
        db,
        order,
        "order.cancelled.v1",
        OrderCancelledV1(
            order_id=order.id,
            table_session_id=order.table_session_id,
            reason=reason,
            order_item_ids=item_ids,
            whole_order=True,
        ),
        actor,
    )


def customer_cancel(db: Session, order: OrderModel, actor: Actor, window_seconds: int) -> OrderModel:
    if order.status == S.CANCELLED:
        return order
    if order.status not in CUSTOMER_CANCELLABLE or not within_cancel_window(
        order.submitted_at, utcnow(), window_seconds
    ):
        raise Conflict(
            "This order can no longer be cancelled here; please ask staff",
            code="CANCEL_WINDOW_CLOSED",
            details=[{"status": order.status}],
        )
    _cancel_whole(db, order, actor, "cancelled_by_customer")
    return order


def staff_cancel(
    db: Session,
    order: OrderModel,
    actor: Actor,
    reason: str,
    order_item_ids: Sequence[uuid.UUID] | None,
) -> OrderModel:
    clean = sanitize_text(reason, MAX_REASON) or "cancelled"
    if not order_item_ids:
        if order.status == S.CANCELLED:
            return order
        if not ORDER_LIFECYCLE.can(S(order.status), S.CANCELLED):
            raise Conflict(
                f"An order in status {order.status} cannot be cancelled",
                code="ORDER_NOT_CANCELLABLE",
                details=[{"status": order.status}],
            )
        _cancel_whole(db, order, actor, clean)
        audit_details: dict[str, object] = {"reason": clean, "whole_order": True}
    else:
        if order.status not in ITEM_CANCELLABLE_ORDER_STATES:
            raise Conflict(
                f"Items of an order in status {order.status} cannot be cancelled",
                code="ORDER_NOT_CANCELLABLE",
                details=[{"status": order.status}],
            )
        by_id = {i.id: i for i in order.items}
        wanted = list(dict.fromkeys(order_item_ids))
        unknown = [str(i) for i in wanted if i not in by_id]
        if unknown:
            raise NotFound("Order item not found", code="ORDER_ITEM_NOT_FOUND", details=[{"ids": unknown}])
        to_cancel = [by_id[i] for i in wanted if by_id[i].status != ItemStatus.CANCELLED]
        if not to_cancel:
            return order  # idempotent repeat
        remaining = [i for i in order.items if i.status != ItemStatus.CANCELLED and i not in to_cancel]
        if not remaining:
            _cancel_whole(db, order, actor, clean)
        else:
            now = utcnow()
            for i in to_cancel:
                i.status = ItemStatus.CANCELLED
                i.cancelled_at = now
            _recompute_subtotal(order)
            order.version += 1
            _history(
                db,
                order,
                order.status,
                order.status,
                actor,
                clean,
                {"cancelled_item_ids": [str(i.id) for i in to_cancel]},
            )
            _emit(
                db,
                order,
                "order.cancelled.v1",
                OrderCancelledV1(
                    order_id=order.id,
                    table_session_id=order.table_session_id,
                    reason=clean,
                    order_item_ids=[i.id for i in to_cancel],
                    whole_order=False,
                ),
                actor,
            )
            # the cancelled item may have been the last one the kitchen was waiting for
            _maybe_ready(db, order, Actor.system("ordering"))
        audit_details = {
            "reason": clean,
            "whole_order": order.status == S.CANCELLED,
            "order_item_ids": [str(i.id) for i in to_cancel],
        }
    record_audit(
        db,
        tenant_id=order.tenant_id,
        location_id=order.location_id,
        actor=actor,
        action="order.cancelled",
        resource_type="order",
        resource_id=order.id,
        details={**audit_details, "order_number": order.number},
    )
    return order


def serve_order(db: Session, order: OrderModel, actor: Actor) -> OrderModel:
    status = S(order.status)
    if status in SERVED_STATES:
        return order
    if status not in SERVABLE:
        raise Conflict(
            f"An order in status {order.status} cannot be served",
            code="ORDER_NOT_SERVABLE",
            details=[{"status": order.status}],
        )
    any_cancelled = any(i.status == ItemStatus.CANCELLED for i in order.items)
    target = (
        S.PARTIALLY_FULFILLED
        if any_cancelled and order.preparation_started_at is not None and status is not S.ACCEPTED
        else S.SERVED
    )
    reason = None if status is S.READY else "served_before_ready"
    _transition(db, order, target, actor, reason)
    _emit(
        db,
        order,
        "order.served.v1",
        OrderServedV1(
            order_id=order.id,
            order_number=order.number,
            table_session_id=order.table_session_id,
            table_id=order.table_id,
        ),
        actor,
    )
    return order


# ------------------------------------------------------------------ event-driven changes
# Kitchen progress is meaningless for orders that will never be cooked or billed: a late or
# duplicate kitchen event must not flip their items back to PREPARING/READY.
_KITCHEN_EVENTS_IGNORED: frozenset[OrderStatus] = frozenset({S.DRAFT, S.REJECTED, S.CANCELLED})


def _locked_order_for_event(db: Session, tenant_id: uuid.UUID, order_id: uuid.UUID) -> OrderModel | None:
    try:
        order = get_order(db, tenant_id, order_id, lock=True)
    except NotFound:
        log.warning("ordering: event for unknown order ignored", extra={"ctx": {"order_id": str(order_id)}})
        return None
    if S(order.status) in _KITCHEN_EVENTS_IGNORED:
        log.info(
            "ordering: kitchen event for a closed order ignored",
            extra={"ctx": {"order_id": str(order_id), "status": order.status}},
        )
        return None
    return order


def apply_serve_task_completed(db: Session, tenant_id: uuid.UUID, order_id: uuid.UUID, actor: Actor) -> None:
    """A staff member completed the "Serve order" task: the food reached the table, so the
    order is served. Only READY orders are served this way (the task exists only once the
    order is ready); served, cancelled or otherwise changed orders are left alone, which
    also makes duplicate or late task events harmless."""
    order = _locked_order_for_event(db, tenant_id, order_id)
    if order is None or S(order.status) is not S.READY:
        return
    serve_order(db, order, actor)


def apply_item_preparation_started(
    db: Session, tenant_id: uuid.UUID, order_id: uuid.UUID, order_item_id: uuid.UUID, actor: Actor
) -> None:
    order = _locked_order_for_event(db, tenant_id, order_id)
    if order is None:
        return
    item = next((i for i in order.items if i.id == order_item_id), None)
    if item is None:
        log.warning("ordering: preparation event for unknown item ignored")
        return
    if item.status == ItemStatus.QUEUED:
        item.status = ItemStatus.PREPARING
        item.preparing_at = item.preparing_at or utcnow()
    if order.status == S.ACCEPTED:
        _transition(db, order, S.IN_PREPARATION, actor, None)


def apply_item_ready(
    db: Session, tenant_id: uuid.UUID, order_id: uuid.UUID, order_item_id: uuid.UUID, actor: Actor
) -> None:
    order = _locked_order_for_event(db, tenant_id, order_id)
    if order is None:
        return
    item = next((i for i in order.items if i.id == order_item_id), None)
    if item is None:
        log.warning("ordering: ready event for unknown item ignored")
        return
    if item.status in (ItemStatus.QUEUED, ItemStatus.PREPARING):
        now = utcnow()
        item.preparing_at = item.preparing_at or now
        item.status = ItemStatus.READY
        item.ready_at = now
    # item_ready may arrive before item_preparation_started: ACCEPTED ⇒ IN_PREPARATION implied
    if order.status == S.ACCEPTED:
        _transition(db, order, S.IN_PREPARATION, actor, None)
    _maybe_ready(db, order, actor)


def complete_served_orders(
    db: Session, tenant_id: uuid.UUID, table_session_id: uuid.UUID, actor: Actor
) -> int:
    orders = list(
        db.execute(
            select(OrderModel)
            .where(
                OrderModel.tenant_id == tenant_id,
                OrderModel.table_session_id == table_session_id,
                OrderModel.status.in_([S.SERVED, S.PARTIALLY_FULFILLED]),
            )
            .order_by(OrderModel.submitted_at)
            .with_for_update()
        ).scalars()
    )
    for order in orders:
        _transition(db, order, S.COMPLETED, actor, "bill_settled")
    return len(orders)


# ------------------------------------------------------------------ public read helpers
def billable_orders(db: Session, tenant_id: uuid.UUID, table_session_id: uuid.UUID) -> list[OrderModel]:
    return list(
        db.execute(
            select(OrderModel)
            .where(
                OrderModel.tenant_id == tenant_id,
                OrderModel.table_session_id == table_session_id,
                OrderModel.status.not_in([s.value for s in NOT_BILLABLE]),
            )
            .order_by(OrderModel.submitted_at, OrderModel.id)
        ).scalars()
    )
