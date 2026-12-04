from __future__ import annotations

import uuid
from collections.abc import Callable
from datetime import datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Header
from fastapi.responses import JSONResponse
from pydantic import Field, field_validator
from sqlalchemy.orm import Session

from contracts.permissions import Permission
from modules.identity.public import StaffContext, require_location_staff
from modules.tasks.application import services as svc
from modules.tasks.domain.model import TaskKind
from modules.tasks.infrastructure.models import TaskModel
from shared_kernel.clock import utcnow
from shared_kernel.db import DbSession
from shared_kernel.errors import Conflict
from shared_kernel.idempotency import fingerprint, run_idempotent
from shared_kernel.ids import new_id
from shared_kernel.schemas import ApiModel, ApiResponse

router = APIRouter(prefix="/api/v1/locations/{location_id}/tasks", tags=["tasks"])

Operator = Annotated[StaffContext, Depends(require_location_staff(Permission.TASKS_OPERATE))]
Manager = Annotated[StaffContext, Depends(require_location_staff(Permission.TASKS_MANAGE))]


class TaskOut(ApiResponse):
    id: uuid.UUID
    kind: str
    status: str
    title: str
    notes: str
    table_id: uuid.UUID | None
    table_label: str | None
    table_session_id: uuid.UUID | None
    order_id: uuid.UUID | None
    assigned_to: uuid.UUID | None
    created_by: str
    completed_by: str | None
    created_at: datetime
    acknowledged_at: datetime | None
    started_at: datetime | None
    completed_at: datetime | None
    cancelled_at: datetime | None


class TaskEventOut(ApiResponse):
    action: str
    actor: str
    from_status: str | None
    to_status: str | None
    assigned_to: uuid.UUID | None
    details: dict[str, Any]
    occurred_at: datetime


class TaskDetail(TaskOut):
    history: list[TaskEventOut]


class TaskList(ApiResponse):
    server_time: datetime
    tasks: list[TaskOut]


class _Input(ApiModel):
    """Request body base: rejects NUL characters (PostgreSQL text columns cannot store them,
    so they would otherwise surface as a 500). Candidate for shared_kernel.schemas.ApiModel."""

    @field_validator("*", mode="before")
    @classmethod
    def _reject_nul(cls, value: Any) -> Any:
        if isinstance(value, str) and "\x00" in value:
            raise ValueError("must not contain NUL characters")
        return value


class TaskIn(_Input):
    title: str = Field(min_length=1, max_length=200)
    notes: str = Field("", max_length=500)
    table_id: uuid.UUID | None = None
    table_label: str | None = Field(None, max_length=60)


class ReassignIn(_Input):
    user_id: uuid.UUID


class CancelIn(_Input):
    reason: str = Field(min_length=1, max_length=200)


def _who(ctx: StaffContext) -> svc.StaffActor:
    return svc.StaffActor(
        tenant_id=ctx.tenant_id,
        location_id=ctx.location_id,
        user_id=ctx.principal.user_id,
        actor=ctx.actor,
        is_manager=ctx.has(Permission.TASKS_MANAGE),
    )


def _out(task: TaskModel) -> TaskOut:
    return TaskOut.model_validate(task)


@router.get("", response_model=TaskList)
def list_tasks(
    location_id: uuid.UUID,
    ctx: Operator,
    db: DbSession,
    status: Literal["open", "mine", "all"] = "open",
    kind: TaskKind | None = None,
) -> TaskList:
    rows = svc.list_tasks(
        db, ctx.tenant_id, ctx.location_id, scope=status, user_id=ctx.principal.user_id, kind=kind
    )
    return TaskList(server_time=utcnow(), tasks=[_out(t) for t in rows])


@router.post("", response_model=TaskOut, status_code=201)
def create_task(
    location_id: uuid.UUID,
    body: TaskIn,
    ctx: Manager,
    db: DbSession,
    idempotency_key: Annotated[str | None, Header()] = None,
) -> JSONResponse:
    def compute() -> dict[str, Any]:
        task = svc.create_task(
            db,
            tenant_id=ctx.tenant_id,
            location_id=ctx.location_id,
            kind=TaskKind.OTHER,
            title=body.title,
            notes=body.notes,
            dedup_key=f"other:{new_id()}",
            actor=ctx.actor,
            table_id=body.table_id,
            table_label=body.table_label,
        )
        if task is None:  # only if the fresh random dedup key already existed
            raise Conflict("Task could not be created; retry", code="TASK_CREATE_CONFLICT")
        db.flush()
        return _out(task).model_dump(mode="json")

    result = run_idempotent(
        db,
        scope=f"tasks.create:{ctx.tenant_id}:{ctx.location_id}:{ctx.principal.user_id}",
        key=idempotency_key or "",
        request_fingerprint=fingerprint(body.model_dump_json()),
        compute=compute,
    )
    return JSONResponse(result.body, status_code=result.status_code)


@router.get("/{task_id}", response_model=TaskDetail)
def get_task(location_id: uuid.UUID, task_id: uuid.UUID, ctx: Operator, db: DbSession) -> TaskDetail:
    task = svc.get_task(db, ctx.tenant_id, ctx.location_id, task_id)
    return TaskDetail(
        **_out(task).model_dump(),
        history=[TaskEventOut.model_validate(e) for e in svc.history(db, task)],
    )


def _act(
    db: Session,
    ctx: StaffContext,
    fn: Callable[[Session, svc.StaffActor, uuid.UUID], TaskModel],
    task_id: uuid.UUID,
) -> TaskOut:
    task = fn(db, _who(ctx), task_id)
    db.flush()
    return _out(task)


@router.post("/{task_id}/claim", response_model=TaskOut)
def claim(location_id: uuid.UUID, task_id: uuid.UUID, ctx: Operator, db: DbSession) -> TaskOut:
    return _act(db, ctx, svc.claim, task_id)


@router.post("/{task_id}/start", response_model=TaskOut)
def start(location_id: uuid.UUID, task_id: uuid.UUID, ctx: Operator, db: DbSession) -> TaskOut:
    return _act(db, ctx, svc.start, task_id)


@router.post("/{task_id}/complete", response_model=TaskOut)
def complete(location_id: uuid.UUID, task_id: uuid.UUID, ctx: Operator, db: DbSession) -> TaskOut:
    return _act(db, ctx, svc.complete, task_id)


@router.post("/{task_id}/release", response_model=TaskOut)
def release(location_id: uuid.UUID, task_id: uuid.UUID, ctx: Operator, db: DbSession) -> TaskOut:
    return _act(db, ctx, svc.release, task_id)


@router.post("/{task_id}/reassign", response_model=TaskOut)
def reassign(
    location_id: uuid.UUID, task_id: uuid.UUID, body: ReassignIn, ctx: Manager, db: DbSession
) -> TaskOut:
    task = svc.reassign(db, _who(ctx), task_id, body.user_id)
    db.flush()
    return _out(task)


@router.post("/{task_id}/cancel", response_model=TaskOut)
def cancel(
    location_id: uuid.UUID, task_id: uuid.UUID, body: CancelIn, ctx: Manager, db: DbSession
) -> TaskOut:
    task = svc.cancel(db, _who(ctx), task_id, body.reason)
    db.flush()
    return _out(task)
