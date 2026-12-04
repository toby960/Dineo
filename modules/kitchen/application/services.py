"""Kitchen application services: stations, ticket projection from order events, KDS actions."""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from contracts.events import (
    KitchenTicketUpdatedV1,
    OrderItemPreparationStartedV1,
    OrderItemReadyV1,
    OrderItemV1,
)
from modules.kitchen.domain.model import (
    ACTIVE_VIEW_STATUSES,
    DEFAULT_STATION_NAME,
    ITEM_MACHINE,
    ITEM_NAME_MAX,
    SPECIAL_INSTRUCTIONS_MAX,
    TICKET_MACHINE,
    ItemStatus,
    TicketStatus,
    next_ticket_status,
    order_item_fully_ready,
    route_item,
    sanitize_text,
)
from modules.kitchen.infrastructure.models import (
    KitchenOrderModel,
    StationModel,
    TicketItemModel,
    TicketModel,
)
from shared_kernel.audit import record_audit
from shared_kernel.clock import utcnow
from shared_kernel.errors import Conflict, NotFound
from shared_kernel.events import Actor, emit
from shared_kernel.ids import new_id
from shared_kernel.logging import get_logger

log = get_logger("smartserve.kitchen")

RECENT_WINDOW = timedelta(hours=12)
RECENT_LIMIT = 50


# ------------------------------------------------------------------------------ stations
def ensure_default_station(session: Session, tenant_id: uuid.UUID, location_id: uuid.UUID) -> StationModel:
    """Every location has exactly one default station; created lazily ("Kitchen")."""
    existing = _default_station(session, tenant_id, location_id)
    if existing is not None:
        return existing
    now = utcnow()
    session.execute(
        pg_insert(StationModel)
        .values(
            id=new_id(),
            tenant_id=tenant_id,
            location_id=location_id,
            name=DEFAULT_STATION_NAME,
            is_default=True,
            sort=0,
            is_active=True,
            created_at=now,
            updated_at=now,
        )
        .on_conflict_do_nothing()
    )
    created = _default_station(session, tenant_id, location_id)
    if created is None:  # a non-default station already uses the name; fall back to a unique one
        session.execute(
            pg_insert(StationModel)
            .values(
                id=new_id(),
                tenant_id=tenant_id,
                location_id=location_id,
                name=f"{DEFAULT_STATION_NAME} (default)",
                is_default=True,
                sort=0,
                is_active=True,
                created_at=now,
                updated_at=now,
            )
            .on_conflict_do_nothing()
        )
        created = _default_station(session, tenant_id, location_id)
    if created is None:  # pragma: no cover - concurrent writer; dispatcher/request retry
        raise Conflict("Could not create default station", code="DEFAULT_STATION_CONFLICT")
    return created


def _default_station(session: Session, tenant_id: uuid.UUID, location_id: uuid.UUID) -> StationModel | None:
    return session.execute(
        select(StationModel).where(
            StationModel.tenant_id == tenant_id,
            StationModel.location_id == location_id,
            StationModel.is_default.is_(True),
        )
    ).scalar_one_or_none()


def list_stations(session: Session, tenant_id: uuid.UUID, location_id: uuid.UUID) -> list[StationModel]:
    ensure_default_station(session, tenant_id, location_id)
    return list(
        session.execute(
            select(StationModel)
            .where(StationModel.tenant_id == tenant_id, StationModel.location_id == location_id)
            .order_by(StationModel.sort, StationModel.name)
        ).scalars()
    )


def get_station(
    session: Session, tenant_id: uuid.UUID, location_id: uuid.UUID, station_id: uuid.UUID
) -> StationModel:
    row = session.get(StationModel, station_id)
    if row is None or row.tenant_id != tenant_id or row.location_id != location_id:
        raise NotFound("Station not found", code="STATION_NOT_FOUND")
    return row


def _name_taken(
    session: Session, location_id: uuid.UUID, name: str, exclude: uuid.UUID | None = None
) -> bool:
    q = select(StationModel.id).where(StationModel.location_id == location_id, StationModel.name == name)
    if exclude is not None:
        q = q.where(StationModel.id != exclude)
    return session.execute(q).first() is not None


def create_station(
    session: Session,
    tenant_id: uuid.UUID,
    location_id: uuid.UUID,
    *,
    name: str,
    sort: int,
    is_default: bool,
    actor: Actor,
) -> StationModel:
    current_default = ensure_default_station(session, tenant_id, location_id)
    if _name_taken(session, location_id, name):
        raise Conflict("A station with this name already exists", code="STATION_NAME_TAKEN")
    row = StationModel(
        id=new_id(),
        tenant_id=tenant_id,
        location_id=location_id,
        name=name,
        sort=sort,
        is_default=False,
        is_active=True,
    )
    _flush_station(session, row)
    if is_default:
        _move_default(session, current_default, row)
    record_audit(
        session,
        tenant_id=tenant_id,
        location_id=location_id,
        actor=actor,
        action="kitchen.station_created",
        resource_type="kitchen_station",
        resource_id=row.id,
        details={"name": name, "is_default": is_default},
    )
    return row


def _flush_station(session: Session, row: StationModel) -> None:
    """Flush a new/renamed station; a concurrent writer taking the same name is a 409, not a 500."""
    try:
        with session.begin_nested():
            session.add(row)
            session.flush()
    except IntegrityError as exc:
        raise Conflict("A station with this name already exists", code="STATION_NAME_TAKEN") from exc


def _move_default(session: Session, old: StationModel, new: StationModel) -> None:
    if old.id == new.id:
        return
    old.is_default = False
    session.flush()  # partial unique index: at most one default per location
    new.is_default = True
    new.is_active = True
    session.flush()


def update_station(
    session: Session,
    tenant_id: uuid.UUID,
    location_id: uuid.UUID,
    station_id: uuid.UUID,
    changes: dict[str, Any],
    actor: Actor,
) -> StationModel:
    current_default = ensure_default_station(session, tenant_id, location_id)
    row = get_station(session, tenant_id, location_id, station_id)
    if "is_default" in changes:
        if changes["is_default"] is False and row.is_default:
            raise Conflict("Make another station the default instead", code="DEFAULT_STATION_REQUIRED")
        if changes["is_default"] is True:
            _move_default(session, current_default, row)
    if changes.get("is_active") is False and row.is_default:
        raise Conflict("The default station cannot be deactivated", code="DEFAULT_STATION_REQUIRED")
    if "name" in changes and changes["name"] != row.name:
        if _name_taken(session, location_id, changes["name"], exclude=row.id):
            raise Conflict("A station with this name already exists", code="STATION_NAME_TAKEN")
        row.name = changes["name"]
        _flush_station(session, row)
    if "sort" in changes:
        row.sort = changes["sort"]
    if "is_active" in changes:
        row.is_active = changes["is_active"]
    record_audit(
        session,
        tenant_id=tenant_id,
        location_id=location_id,
        actor=actor,
        action="kitchen.station_updated",
        resource_type="kitchen_station",
        resource_id=row.id,
        details={k: v for k, v in changes.items()},
    )
    return row


# ------------------------------------------------------------------------------ order projection
def _lock_order(
    session: Session, tenant_id: uuid.UUID, location_id: uuid.UUID, order_id: uuid.UUID
) -> KitchenOrderModel | None:
    """Get-or-create the order row and lock it. None if the id belongs to another tenant/location."""
    now = utcnow()
    session.execute(
        pg_insert(KitchenOrderModel)
        .values(
            order_id=order_id,
            tenant_id=tenant_id,
            location_id=location_id,
            requires_acceptance=False,
            cancelled_item_ids=[],
            created_at=now,
            updated_at=now,
        )
        .on_conflict_do_nothing(index_elements=["order_id"])
    )
    row = session.execute(
        select(KitchenOrderModel)
        .where(KitchenOrderModel.order_id == order_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    ).scalar_one()
    if row.tenant_id != tenant_id or row.location_id != location_id:
        log.warning("kitchen: order id owned by another tenant/location; ignoring event")
        return None
    return row


def _order_tickets(session: Session, tenant_id: uuid.UUID, order_id: uuid.UUID) -> list[TicketModel]:
    return list(
        session.execute(
            select(TicketModel)
            .where(TicketModel.tenant_id == tenant_id, TicketModel.order_id == order_id)
            .order_by(TicketModel.created_at, TicketModel.id)
            .execution_options(populate_existing=True)
        ).scalars()
    )


def _ticket_lines(session: Session, ticket_id: uuid.UUID) -> list[TicketItemModel]:
    return list(
        session.execute(
            select(TicketItemModel)
            .where(TicketItemModel.ticket_id == ticket_id)
            .order_by(TicketItemModel.position, TicketItemModel.id)
            .execution_options(populate_existing=True)
        ).scalars()
    )


def _set_ticket_status(ticket: TicketModel, target: TicketStatus, now: datetime) -> None:
    current = TicketStatus(ticket.status)
    if current == target:
        return
    TICKET_MACHINE.check(current, target)
    ticket.status = target
    if target == TicketStatus.IN_PROGRESS and ticket.started_at is None:
        ticket.started_at = now
    elif target == TicketStatus.READY:
        ticket.started_at = ticket.started_at or now
        ticket.ready_at = ticket.ready_at or now
    elif target == TicketStatus.BUMPED:
        ticket.bumped_at = now
    elif target == TicketStatus.VOID:
        ticket.voided_at = now


def _refresh_ticket(session: Session, ticket: TicketModel, now: datetime) -> None:
    lines = _ticket_lines(session, ticket.id)
    target = next_ticket_status(TicketStatus(ticket.status), [ItemStatus(x.status) for x in lines])
    _set_ticket_status(ticket, target, now)


def _void_line(line: TicketItemModel, now: datetime) -> None:
    if line.status == ItemStatus.VOID:
        return
    line.status = ItemStatus.VOID
    line.voided_at = now


def project_order_submitted(
    session: Session,
    *,
    tenant_id: uuid.UUID,
    location_id: uuid.UUID,
    order_id: uuid.UUID,
    order_number: str,
    table_label: str | None,
    table_session_id: uuid.UUID | None,
    requires_acceptance: bool,
    items: Sequence[OrderItemV1],
) -> list[TicketModel]:
    order = _lock_order(session, tenant_id, location_id, order_id)
    if order is None:
        return []
    if order.submitted_at is not None:
        return []  # duplicate submitted event
    now = utcnow()
    order.order_number = order_number[:40]
    order.table_label = table_label[:60] if table_label else None
    order.table_session_id = table_session_id
    order.requires_acceptance = requires_acceptance
    order.submitted_at = now

    default = ensure_default_station(session, tenant_id, location_id)
    valid = set(
        session.execute(
            select(StationModel.id).where(
                StationModel.tenant_id == tenant_id,
                StationModel.location_id == location_id,
                StationModel.is_active.is_(True),
            )
        ).scalars()
    )
    by_station: dict[uuid.UUID, list[tuple[int, OrderItemV1]]] = {}
    for pos, item in enumerate(items):
        for sid in route_item(item.station_ids, valid, default.id):
            by_station.setdefault(sid, []).append((pos, item))

    visible = order.accepted_at is not None or not requires_acceptance
    cancelled = {str(x) for x in order.cancelled_item_ids or []}
    tickets: list[TicketModel] = []
    for station_id, entries in by_station.items():
        ticket = TicketModel(
            id=new_id(),
            tenant_id=tenant_id,
            location_id=location_id,
            order_id=order_id,
            order_number=order.order_number,
            table_label=order.table_label,
            station_id=station_id,
            status=TicketStatus.QUEUED if visible else TicketStatus.PENDING_ACCEPTANCE,
            priority=0,
            queued_at=now if visible else None,
            accepted_at=(order.accepted_at or now) if visible else None,
        )
        session.add(ticket)
        session.flush()
        for pos, item in entries:
            line = TicketItemModel(
                id=new_id(),
                tenant_id=tenant_id,
                ticket_id=ticket.id,
                order_id=order_id,
                order_item_id=item.order_item_id,
                position=pos,
                name=sanitize_text(item.name, ITEM_NAME_MAX) or "(item)",
                quantity=item.quantity,
                modifiers=[sanitize_text(m.name, 100) or "" for m in item.modifiers],
                special_instructions=sanitize_text(item.special_instructions, SPECIAL_INSTRUCTIONS_MAX),
                status=ItemStatus.QUEUED,
            )
            if order.rejected_at or order.cancelled_at or str(item.order_item_id) in cancelled:
                _void_line(line, now)
            session.add(line)
        session.flush()
        _refresh_ticket(session, ticket, now)
        if order.served_at is not None:
            _mark_served(ticket, now)
        tickets.append(ticket)
    return tickets


def project_order_accepted(
    session: Session, *, tenant_id: uuid.UUID, location_id: uuid.UUID, order_id: uuid.UUID
) -> None:
    order = _lock_order(session, tenant_id, location_id, order_id)
    if order is None or order.accepted_at is not None:
        return
    now = utcnow()
    order.accepted_at = now
    for ticket in _order_tickets(session, tenant_id, order_id):
        if ticket.status == TicketStatus.PENDING_ACCEPTANCE:
            _set_ticket_status(ticket, TicketStatus.QUEUED, now)
            ticket.queued_at = now
            ticket.accepted_at = now


def project_order_voided(
    session: Session,
    *,
    tenant_id: uuid.UUID,
    location_id: uuid.UUID,
    order_id: uuid.UUID,
    rejected: bool = False,
    whole_order: bool = False,
    order_item_ids: Sequence[uuid.UUID] = (),
) -> None:
    """order.rejected (rejected=True) or order.cancelled (whole or some items)."""
    order = _lock_order(session, tenant_id, location_id, order_id)
    if order is None:
        return
    now = utcnow()
    void_all = rejected or whole_order
    if rejected:
        order.rejected_at = order.rejected_at or now
    elif whole_order:
        order.cancelled_at = order.cancelled_at or now
    ids = {str(x) for x in order_item_ids}
    if ids:
        order.cancelled_item_ids = sorted({*(order.cancelled_item_ids or []), *ids})
    for ticket in _order_tickets(session, tenant_id, order_id):
        for line in _ticket_lines(session, ticket.id):
            if void_all or str(line.order_item_id) in ids:
                _void_line(line, now)
        session.flush()
        _refresh_ticket(session, ticket, now)


def _mark_served(ticket: TicketModel, now: datetime) -> None:
    if ticket.status == TicketStatus.VOID:
        return
    ticket.served_at = ticket.served_at or now
    if ticket.status == TicketStatus.READY:
        _set_ticket_status(ticket, TicketStatus.BUMPED, now)


def project_order_served(
    session: Session, *, tenant_id: uuid.UUID, location_id: uuid.UUID, order_id: uuid.UUID
) -> None:
    order = _lock_order(session, tenant_id, location_id, order_id)
    if order is None or order.served_at is not None:
        return
    now = utcnow()
    order.served_at = now
    for ticket in _order_tickets(session, tenant_id, order_id):
        _mark_served(ticket, now)


# ------------------------------------------------------------------------------ KDS actions
@dataclass(frozen=True)
class ActionContext:
    tenant_id: uuid.UUID
    location_id: uuid.UUID
    actor: Actor


def _load_ticket_locked(session: Session, ctx: ActionContext, ticket_id: uuid.UUID) -> TicketModel:
    ticket = session.get(TicketModel, ticket_id)
    if ticket is None or ticket.tenant_id != ctx.tenant_id or ticket.location_id != ctx.location_id:
        raise NotFound("Ticket not found", code="TICKET_NOT_FOUND")
    _lock_order(session, ctx.tenant_id, ctx.location_id, ticket.order_id)
    session.refresh(ticket)
    return ticket


def _assert_actionable(ticket: TicketModel) -> None:
    if ticket.status == TicketStatus.VOID:
        raise Conflict("Ticket is void", code="TICKET_VOID")
    if ticket.status == TicketStatus.PENDING_ACCEPTANCE:
        raise Conflict("Order has not been accepted yet", code="TICKET_NOT_ACCEPTED")


def _start_line(session: Session, ctx: ActionContext, ticket: TicketModel, line: TicketItemModel) -> None:
    if line.status != ItemStatus.QUEUED:
        return  # idempotent: already started/ready; VOID lines are skipped by callers
    now = utcnow()
    first = _first_start(session, line)
    ITEM_MACHINE.check(ItemStatus.QUEUED, ItemStatus.PREPARING)
    line.status = ItemStatus.PREPARING
    line.started_at = now
    if first:
        _emit_started(session, ctx, ticket, line)


def _ready_line(session: Session, ctx: ActionContext, ticket: TicketModel, line: TicketItemModel) -> None:
    if line.status in (ItemStatus.READY, ItemStatus.VOID):
        return  # idempotent
    now = utcnow()
    if line.started_at is None and _first_start(session, line):
        _emit_started(session, ctx, ticket, line)
    ITEM_MACHINE.check(ItemStatus(line.status), ItemStatus.READY)
    line.status = ItemStatus.READY
    line.started_at = line.started_at or now
    line.ready_at = now
    session.flush()
    statuses = session.execute(
        select(TicketItemModel.status).where(
            TicketItemModel.tenant_id == ctx.tenant_id,
            TicketItemModel.order_item_id == line.order_item_id,
        )
    ).scalars()
    if order_item_fully_ready(ItemStatus(s) for s in statuses):
        emit(
            session,
            "order.item_ready.v1",
            tenant_id=ctx.tenant_id,
            location_id=ctx.location_id,
            aggregate_id=ticket.order_id,
            payload=OrderItemReadyV1(
                order_id=ticket.order_id,
                order_item_id=line.order_item_id,
                ticket_id=ticket.id,
                station_id=ticket.station_id,
            ),
            actor=ctx.actor,
        )


def _first_start(session: Session, line: TicketItemModel) -> bool:
    """True if no line of this order item (on any station) has started yet."""
    other = session.execute(
        select(TicketItemModel.id).where(
            TicketItemModel.tenant_id == line.tenant_id,
            TicketItemModel.order_item_id == line.order_item_id,
            TicketItemModel.id != line.id,
            TicketItemModel.started_at.is_not(None),
        )
    ).first()
    return other is None


def _emit_started(session: Session, ctx: ActionContext, ticket: TicketModel, line: TicketItemModel) -> None:
    emit(
        session,
        "order.item_preparation_started.v1",
        tenant_id=ctx.tenant_id,
        location_id=ctx.location_id,
        aggregate_id=ticket.order_id,
        payload=OrderItemPreparationStartedV1(
            order_id=ticket.order_id,
            order_item_id=line.order_item_id,
            ticket_id=ticket.id,
            station_id=ticket.station_id,
        ),
        actor=ctx.actor,
    )


def _state(session: Session, ticket: TicketModel) -> tuple[str, tuple[str, ...]]:
    return str(ticket.status), tuple(str(x.status) for x in _ticket_lines(session, ticket.id))


def _hint_if_changed(
    session: Session, ctx: ActionContext, ticket: TicketModel, before: tuple[str, tuple[str, ...]]
) -> None:
    """Realtime hint so every KDS screen refetches; emitted only for real changes."""
    session.flush()
    if _state(session, ticket) == before:
        return
    emit(
        session,
        "kitchen.ticket_updated.v1",
        tenant_id=ctx.tenant_id,
        location_id=ctx.location_id,
        aggregate_id=ticket.id,
        payload=KitchenTicketUpdatedV1(
            ticket_id=ticket.id,
            order_id=ticket.order_id,
            station_id=ticket.station_id,
            status=str(ticket.status),
        ),
        actor=ctx.actor,
    )


def start_ticket(session: Session, ctx: ActionContext, ticket_id: uuid.UUID) -> TicketModel:
    ticket = _load_ticket_locked(session, ctx, ticket_id)
    before = _state(session, ticket)
    _assert_actionable(ticket)
    for line in _ticket_lines(session, ticket.id):
        _start_line(session, ctx, ticket, line)
    session.flush()
    _refresh_ticket(session, ticket, utcnow())
    _hint_if_changed(session, ctx, ticket, before)
    return ticket


def ready_ticket(session: Session, ctx: ActionContext, ticket_id: uuid.UUID) -> TicketModel:
    ticket = _load_ticket_locked(session, ctx, ticket_id)
    before = _state(session, ticket)
    _assert_actionable(ticket)
    for line in _ticket_lines(session, ticket.id):
        _ready_line(session, ctx, ticket, line)
    session.flush()
    _refresh_ticket(session, ticket, utcnow())
    _hint_if_changed(session, ctx, ticket, before)
    return ticket


def _load_line_locked(
    session: Session, ctx: ActionContext, line_id: uuid.UUID
) -> tuple[TicketModel, TicketItemModel]:
    line = session.get(TicketItemModel, line_id)
    if line is None or line.tenant_id != ctx.tenant_id:
        raise NotFound("Ticket item not found", code="TICKET_ITEM_NOT_FOUND")
    ticket = session.get(TicketModel, line.ticket_id)
    if ticket is None or ticket.location_id != ctx.location_id:
        raise NotFound("Ticket item not found", code="TICKET_ITEM_NOT_FOUND")
    ticket = _load_ticket_locked(session, ctx, ticket.id)
    session.refresh(line)
    _assert_actionable(ticket)
    if line.status == ItemStatus.VOID:
        raise Conflict("Item was cancelled", code="TICKET_ITEM_VOID")
    return ticket, line


def start_line(session: Session, ctx: ActionContext, line_id: uuid.UUID) -> TicketModel:
    ticket, line = _load_line_locked(session, ctx, line_id)
    before = _state(session, ticket)
    _start_line(session, ctx, ticket, line)
    session.flush()
    _refresh_ticket(session, ticket, utcnow())
    _hint_if_changed(session, ctx, ticket, before)
    return ticket


def ready_line(session: Session, ctx: ActionContext, line_id: uuid.UUID) -> TicketModel:
    ticket, line = _load_line_locked(session, ctx, line_id)
    before = _state(session, ticket)
    _ready_line(session, ctx, ticket, line)
    session.flush()
    _refresh_ticket(session, ticket, utcnow())
    _hint_if_changed(session, ctx, ticket, before)
    return ticket


def bump_ticket(session: Session, ctx: ActionContext, ticket_id: uuid.UUID) -> TicketModel:
    ticket = _load_ticket_locked(session, ctx, ticket_id)
    before = _state(session, ticket)
    _assert_actionable(ticket)
    if ticket.status == TicketStatus.BUMPED:
        return ticket
    if ticket.status != TicketStatus.READY:
        raise Conflict("Only ready tickets can be bumped", code="TICKET_NOT_READY")
    _set_ticket_status(ticket, TicketStatus.BUMPED, utcnow())
    _hint_if_changed(session, ctx, ticket, before)
    return ticket


def recall_ticket(session: Session, ctx: ActionContext, ticket_id: uuid.UUID) -> TicketModel:
    ticket = _load_ticket_locked(session, ctx, ticket_id)
    before = _state(session, ticket)
    _assert_actionable(ticket)
    if ticket.status == TicketStatus.READY:
        return ticket
    if ticket.status != TicketStatus.BUMPED:
        raise Conflict("Only bumped tickets can be recalled", code="TICKET_NOT_BUMPED")
    now = utcnow()
    _set_ticket_status(ticket, TicketStatus.READY, now)
    ticket.recalled_at = now
    _hint_if_changed(session, ctx, ticket, before)
    return ticket


# ------------------------------------------------------------------------------ queries
def snapshot(
    session: Session,
    tenant_id: uuid.UUID,
    location_id: uuid.UUID,
    *,
    station_id: uuid.UUID | None,
    view: str,
) -> list[tuple[TicketModel, list[TicketItemModel]]]:
    q = select(TicketModel).where(TicketModel.tenant_id == tenant_id, TicketModel.location_id == location_id)
    if station_id is not None:
        get_station(session, tenant_id, location_id, station_id)
        q = q.where(TicketModel.station_id == station_id)
    if view == "active":
        q = q.where(TicketModel.status.in_([str(s) for s in ACTIVE_VIEW_STATUSES])).order_by(
            TicketModel.priority.desc(), TicketModel.queued_at, TicketModel.id
        )
    else:
        q = (
            q.where(
                TicketModel.status.in_([TicketStatus.BUMPED, TicketStatus.VOID]),
                TicketModel.queued_at.is_not(None),
                TicketModel.updated_at >= utcnow() - RECENT_WINDOW,
            )
            .order_by(TicketModel.updated_at.desc(), TicketModel.id)
            .limit(RECENT_LIMIT)
        )
    tickets = list(session.execute(q).scalars())
    if not tickets:
        return []
    lines = session.execute(
        select(TicketItemModel)
        .where(TicketItemModel.ticket_id.in_([t.id for t in tickets]))
        .order_by(TicketItemModel.position, TicketItemModel.id)
    ).scalars()
    by_ticket: dict[uuid.UUID, list[TicketItemModel]] = {t.id: [] for t in tickets}
    for line in lines:
        by_ticket[line.ticket_id].append(line)
    return [(t, by_ticket[t.id]) for t in tickets]


def ticket_with_lines(session: Session, ticket: TicketModel) -> tuple[TicketModel, list[TicketItemModel]]:
    session.flush()
    return ticket, _ticket_lines(session, ticket.id)
