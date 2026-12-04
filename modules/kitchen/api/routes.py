from __future__ import annotations

import uuid
from collections.abc import Callable
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from contracts.permissions import Permission
from modules.identity.public import StaffContext, require_location_staff
from modules.kitchen.api.schemas import (
    StationIn,
    StationList,
    StationOut,
    StationPatch,
    TicketItemOut,
    TicketOut,
    TicketSnapshot,
)
from modules.kitchen.application import services as svc
from modules.kitchen.infrastructure.models import TicketItemModel, TicketModel
from shared_kernel.clock import utcnow
from shared_kernel.db import DbSession

router = APIRouter(prefix="/api/v1/locations/{location_id}/kitchen", tags=["kitchen"])

Operator = Annotated[StaffContext, Depends(require_location_staff(Permission.KITCHEN_OPERATE))]
Manager = Annotated[StaffContext, Depends(require_location_staff(Permission.SETTINGS_MANAGE))]


def _ticket_out(ticket: TicketModel, lines: list[TicketItemModel]) -> TicketOut:
    return TicketOut(
        id=ticket.id,
        order_id=ticket.order_id,
        order_number=ticket.order_number,
        table_label=ticket.table_label,
        station_id=ticket.station_id,
        status=ticket.status,
        priority=ticket.priority,
        queued_at=ticket.queued_at,
        accepted_at=ticket.accepted_at,
        started_at=ticket.started_at,
        ready_at=ticket.ready_at,
        bumped_at=ticket.bumped_at,
        recalled_at=ticket.recalled_at,
        served_at=ticket.served_at,
        voided_at=ticket.voided_at,
        items=[TicketItemOut.model_validate(x) for x in lines],
    )


def _ctx(ctx: StaffContext) -> svc.ActionContext:
    return svc.ActionContext(ctx.tenant_id, ctx.location_id, ctx.actor)


# ------------------------------------------------------------------ stations
@router.get("/stations", response_model=StationList)
def list_stations(location_id: uuid.UUID, ctx: Operator, db: DbSession) -> StationList:
    rows = svc.list_stations(db, ctx.tenant_id, ctx.location_id)
    return StationList(stations=[StationOut.model_validate(r) for r in rows])


@router.post("/stations", response_model=StationOut, status_code=201)
def create_station(location_id: uuid.UUID, body: StationIn, ctx: Manager, db: DbSession) -> StationOut:
    row = svc.create_station(
        db,
        ctx.tenant_id,
        ctx.location_id,
        name=body.name,
        sort=body.sort,
        is_default=body.is_default,
        actor=ctx.actor,
    )
    return StationOut.model_validate(row)


@router.patch("/stations/{station_id}", response_model=StationOut)
def update_station(
    location_id: uuid.UUID, station_id: uuid.UUID, body: StationPatch, ctx: Manager, db: DbSession
) -> StationOut:
    changes = body.model_dump(exclude_unset=True)
    changes = {k: v for k, v in changes.items() if v is not None}
    row = svc.update_station(db, ctx.tenant_id, ctx.location_id, station_id, changes, ctx.actor)
    return StationOut.model_validate(row)


# ------------------------------------------------------------------ tickets
@router.get("/tickets", response_model=TicketSnapshot)
def ticket_snapshot(
    location_id: uuid.UUID,
    ctx: Operator,
    db: DbSession,
    station_id: uuid.UUID | None = None,
    view: Annotated[Literal["active", "recent"], Query()] = "active",
) -> TicketSnapshot:
    server_time = utcnow()
    rows = svc.snapshot(db, ctx.tenant_id, ctx.location_id, station_id=station_id, view=view)
    return TicketSnapshot(
        server_time=server_time,
        view=view,
        station_id=station_id,
        tickets=[_ticket_out(t, lines) for t, lines in rows],
    )


def _act(
    db: Session,
    ctx: StaffContext,
    fn: Callable[[Session, svc.ActionContext, uuid.UUID], TicketModel],
    id_: uuid.UUID,
) -> TicketOut:
    ticket = fn(db, _ctx(ctx), id_)
    return _ticket_out(*svc.ticket_with_lines(db, ticket))


@router.post("/tickets/{ticket_id}/start", response_model=TicketOut)
def start_ticket(location_id: uuid.UUID, ticket_id: uuid.UUID, ctx: Operator, db: DbSession) -> TicketOut:
    return _act(db, ctx, svc.start_ticket, ticket_id)


@router.post("/tickets/{ticket_id}/ready", response_model=TicketOut)
def ready_ticket(location_id: uuid.UUID, ticket_id: uuid.UUID, ctx: Operator, db: DbSession) -> TicketOut:
    return _act(db, ctx, svc.ready_ticket, ticket_id)


@router.post("/tickets/{ticket_id}/bump", response_model=TicketOut)
def bump_ticket(location_id: uuid.UUID, ticket_id: uuid.UUID, ctx: Operator, db: DbSession) -> TicketOut:
    return _act(db, ctx, svc.bump_ticket, ticket_id)


@router.post("/tickets/{ticket_id}/recall", response_model=TicketOut)
def recall_ticket(location_id: uuid.UUID, ticket_id: uuid.UUID, ctx: Operator, db: DbSession) -> TicketOut:
    return _act(db, ctx, svc.recall_ticket, ticket_id)


@router.post("/ticket-items/{item_id}/start", response_model=TicketOut)
def start_item(location_id: uuid.UUID, item_id: uuid.UUID, ctx: Operator, db: DbSession) -> TicketOut:
    return _act(db, ctx, svc.start_line, item_id)


@router.post("/ticket-items/{item_id}/ready", response_model=TicketOut)
def ready_item(location_id: uuid.UUID, item_id: uuid.UUID, ctx: Operator, db: DbSession) -> TicketOut:
    return _act(db, ctx, svc.ready_line, item_id)
