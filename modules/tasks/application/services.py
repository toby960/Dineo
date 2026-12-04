"""Task application services: creation (deduplicated), lifecycle actions, queries."""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import ColumnElement, func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from contracts.events import TaskCancelledV1, TaskCompletedV1, TaskCreatedV1
from modules.identity.public import get_staff_member
from modules.tasks.domain.model import (
    OPEN_STATUSES,
    TASK_MACHINE,
    TaskKind,
    TaskStatus,
    is_terminal,
)
from modules.tasks.infrastructure.models import TaskEventModel, TaskMarkerModel, TaskModel
from shared_kernel.audit import record_audit
from shared_kernel.clock import utcnow
from shared_kernel.errors import Conflict, NotFound, ValidationFailed
from shared_kernel.events import Actor, emit
from shared_kernel.ids import new_id

LIST_LIMIT = 200


def actor_ref(actor: Actor) -> str:
    return f"{actor.type}:{actor.id}"


# ------------------------------------------------------------------ markers
def has_marker(session: Session, tenant_id: uuid.UUID, key: str) -> TaskMarkerModel | None:
    return session.get(TaskMarkerModel, (tenant_id, key))


def put_marker(session: Session, tenant_id: uuid.UUID, key: str, reason: str, at: datetime) -> None:
    """Insert, or move occurred_at forward (never backwards)."""
    stmt = pg_insert(TaskMarkerModel).values(tenant_id=tenant_id, key=key, reason=reason, occurred_at=at)
    session.execute(
        stmt.on_conflict_do_update(
            index_elements=["tenant_id", "key"],
            set_={"occurred_at": func.greatest(TaskMarkerModel.occurred_at, stmt.excluded.occurred_at)},
        )
    )


# ------------------------------------------------------------------ history / events
def _history(
    session: Session,
    task: TaskModel,
    action: str,
    actor: str,
    from_status: str | None,
    details: dict[str, Any] | None = None,
) -> None:
    session.add(
        TaskEventModel(
            id=new_id(),
            tenant_id=task.tenant_id,
            task_id=task.id,
            action=action,
            actor=actor,
            from_status=from_status,
            to_status=task.status,
            assigned_to=task.assigned_to,
            details=details or {},
            occurred_at=utcnow(),
        )
    )


def _emit_completed(session: Session, task: TaskModel, actor: Actor) -> None:
    emit(
        session,
        "task.completed.v1",
        tenant_id=task.tenant_id,
        location_id=task.location_id,
        aggregate_id=task.id,
        payload=TaskCompletedV1(
            task_id=task.id,
            kind=task.kind,
            table_id=task.table_id,
            table_session_id=task.table_session_id,
            order_id=task.order_id,
            completed_by=task.completed_by or actor_ref(actor),
        ),
        actor=actor,
    )


# ------------------------------------------------------------------ creation
def create_task(
    session: Session,
    *,
    tenant_id: uuid.UUID,
    location_id: uuid.UUID,
    kind: TaskKind,
    title: str,
    dedup_key: str,
    actor: Actor,
    notes: str = "",
    table_id: uuid.UUID | None = None,
    table_label: str | None = None,
    table_session_id: uuid.UUID | None = None,
    order_id: uuid.UUID | None = None,
) -> TaskModel | None:
    """Create a task once per dedup_key. Returns None if it already exists or was suppressed."""
    if has_marker(session, tenant_id, dedup_key) is not None:
        return None
    now = utcnow()
    inserted = session.execute(
        pg_insert(TaskModel)
        .values(
            id=new_id(),
            tenant_id=tenant_id,
            location_id=location_id,
            kind=kind,
            status=TaskStatus.OPEN,
            title=title[:200],
            notes=notes[:500],
            table_id=table_id,
            table_label=table_label[:60] if table_label else None,
            table_session_id=table_session_id,
            order_id=order_id,
            dedup_key=dedup_key,
            created_by=actor_ref(actor),
            created_at=now,
            updated_at=now,
        )
        .on_conflict_do_nothing(index_elements=["tenant_id", "dedup_key"])
        .returning(TaskModel.id)
    ).first()
    if inserted is None:
        return None
    task = session.get(TaskModel, inserted[0])
    if task is None:  # unreachable: row inserted in this transaction
        raise RuntimeError(f"task {inserted[0]} vanished after insert")
    _history(session, task, "created", actor_ref(actor), None)
    emit(
        session,
        "task.created.v1",
        tenant_id=tenant_id,
        location_id=location_id,
        aggregate_id=task.id,
        payload=TaskCreatedV1(
            task_id=task.id,
            kind=kind.value,
            table_id=table_id,
            table_session_id=table_session_id,
            order_id=order_id,
        ),
        actor=actor,
    )
    return task


# ------------------------------------------------------------------ system completion
def complete_open_tasks(
    session: Session,
    tenant_id: uuid.UUID,
    *where: ColumnElement[bool],
    completed_by: str,
    actor: Actor,
) -> list[TaskModel]:
    tasks = list(
        session.execute(
            select(TaskModel)
            .where(
                TaskModel.tenant_id == tenant_id,
                TaskModel.status.in_([str(s) for s in OPEN_STATUSES]),
                *where,
            )
            .order_by(TaskModel.created_at)
            .with_for_update()
        ).scalars()
    )
    for task in tasks:
        _complete(session, task, completed_by, actor)
    return tasks


def _complete(session: Session, task: TaskModel, completed_by: str, actor: Actor) -> None:
    before = task.status
    TASK_MACHINE.check(TaskStatus(before), TaskStatus.COMPLETED)
    task.status = TaskStatus.COMPLETED
    task.completed_at = utcnow()
    task.completed_by = completed_by[:160]
    _history(session, task, "completed", completed_by, before)
    _emit_completed(session, task, actor)


def find_tasks(session: Session, tenant_id: uuid.UUID, *where: ColumnElement[bool]) -> list[TaskModel]:
    return list(
        session.execute(
            select(TaskModel).where(TaskModel.tenant_id == tenant_id, *where).order_by(TaskModel.created_at)
        ).scalars()
    )


# ------------------------------------------------------------------ staff actions
@dataclass(frozen=True)
class StaffActor:
    tenant_id: uuid.UUID
    location_id: uuid.UUID
    user_id: uuid.UUID
    actor: Actor
    is_manager: bool

    @property
    def ref(self) -> str:
        return actor_ref(self.actor)


def get_task(
    session: Session, tenant_id: uuid.UUID, location_id: uuid.UUID, task_id: uuid.UUID, *, lock: bool = False
) -> TaskModel:
    q = select(TaskModel).where(
        TaskModel.id == task_id, TaskModel.tenant_id == tenant_id, TaskModel.location_id == location_id
    )
    if lock:
        q = q.with_for_update()
    task = session.execute(q).scalar_one_or_none()
    if task is None:
        raise NotFound("Task not found", code="TASK_NOT_FOUND")
    return task


def _assert_open(task: TaskModel) -> None:
    if is_terminal(TaskStatus(task.status)):
        raise Conflict(f"Task is {task.status.lower()}", code="TASK_CLOSED")


def _assert_may_act(task: TaskModel, who: StaffActor) -> None:
    if task.assigned_to not in (None, who.user_id) and not who.is_manager:
        raise Conflict("Task is assigned to someone else", code="TASK_ASSIGNED_TO_OTHER")


def _transition(task: TaskModel, target: TaskStatus) -> str:
    before = task.status
    TASK_MACHINE.check(TaskStatus(before), target)
    task.status = target
    return before


def claim(session: Session, who: StaffActor, task_id: uuid.UUID) -> TaskModel:
    task = get_task(session, who.tenant_id, who.location_id, task_id, lock=True)
    _assert_open(task)
    if task.assigned_to not in (None, who.user_id):
        raise Conflict("Task is assigned to someone else", code="TASK_ASSIGNED_TO_OTHER")
    if task.assigned_to == who.user_id and task.status != TaskStatus.OPEN:
        return task  # idempotent
    task.assigned_to = who.user_id
    task.acknowledged_at = utcnow()
    before = _transition(task, TaskStatus.ACKNOWLEDGED)
    _history(session, task, "claimed", who.ref, before)
    return task


def start(session: Session, who: StaffActor, task_id: uuid.UUID) -> TaskModel:
    task = get_task(session, who.tenant_id, who.location_id, task_id, lock=True)
    _assert_open(task)
    _assert_may_act(task, who)
    if task.status == TaskStatus.IN_PROGRESS:
        return task
    now = utcnow()
    if task.assigned_to is None:
        task.assigned_to = who.user_id
    task.acknowledged_at = task.acknowledged_at or now
    task.started_at = now
    before = _transition(task, TaskStatus.IN_PROGRESS)
    _history(session, task, "started", who.ref, before)
    return task


def complete(session: Session, who: StaffActor, task_id: uuid.UUID) -> TaskModel:
    task = get_task(session, who.tenant_id, who.location_id, task_id, lock=True)
    if task.status == TaskStatus.COMPLETED:
        return task  # idempotent: no second task.completed
    _assert_open(task)
    _assert_may_act(task, who)
    _complete(session, task, who.ref, who.actor)
    return task


def release(session: Session, who: StaffActor, task_id: uuid.UUID) -> TaskModel:
    task = get_task(session, who.tenant_id, who.location_id, task_id, lock=True)
    _assert_open(task)
    if task.assigned_to is None and task.status == TaskStatus.OPEN:
        return task
    _assert_may_act(task, who)
    previous = task.assigned_to
    task.assigned_to = None
    task.acknowledged_at = None
    task.started_at = None
    before = _transition(task, TaskStatus.OPEN)
    _history(
        session, task, "released", who.ref, before, {"previous_assignee": str(previous) if previous else None}
    )
    return task


def reassign(session: Session, who: StaffActor, task_id: uuid.UUID, user_id: uuid.UUID) -> TaskModel:
    """Assign to a user. The task is OPEN until that user claims (acknowledges) it."""
    task = get_task(session, who.tenant_id, who.location_id, task_id, lock=True)
    _assert_open(task)
    previous = task.assigned_to
    if previous == user_id and task.status == TaskStatus.OPEN:
        return task
    if get_staff_member(session, who.tenant_id, who.location_id, user_id) is None:
        raise ValidationFailed("Assignee must be active staff at this location", code="INVALID_ASSIGNEE")
    task.assigned_to = user_id
    task.acknowledged_at = None
    task.started_at = None
    before = _transition(task, TaskStatus.OPEN)
    details = {"previous_assignee": str(previous) if previous else None, "assignee": str(user_id)}
    _history(session, task, "reassigned" if previous else "assigned", who.ref, before, details)
    record_audit(
        session,
        tenant_id=who.tenant_id,
        location_id=who.location_id,
        actor=who.actor,
        action="task.reassigned",
        resource_type="task",
        resource_id=task.id,
        details=details,
    )
    return task


def cancel(session: Session, who: StaffActor, task_id: uuid.UUID, reason: str) -> TaskModel:
    task = get_task(session, who.tenant_id, who.location_id, task_id, lock=True)
    if task.status == TaskStatus.CANCELLED:
        return task
    _assert_open(task)
    task.cancelled_at = utcnow()
    before = _transition(task, TaskStatus.CANCELLED)
    _history(session, task, "cancelled", who.ref, before, {"reason": reason})
    record_audit(
        session,
        tenant_id=who.tenant_id,
        location_id=who.location_id,
        actor=who.actor,
        action="task.cancelled",
        resource_type="task",
        resource_id=task.id,
        details={"reason": reason, "kind": task.kind},
    )
    emit(
        session,
        "task.cancelled.v1",
        tenant_id=task.tenant_id,
        location_id=task.location_id,
        aggregate_id=task.id,
        payload=TaskCancelledV1(
            task_id=task.id,
            kind=task.kind,
            table_id=task.table_id,
            table_session_id=task.table_session_id,
            order_id=task.order_id,
            cancelled_by=who.ref,
            reason=reason[:200],
        ),
        actor=who.actor,
    )
    return task


# ------------------------------------------------------------------ queries
def list_tasks(
    session: Session,
    tenant_id: uuid.UUID,
    location_id: uuid.UUID,
    *,
    scope: str,
    user_id: uuid.UUID,
    kind: TaskKind | None,
) -> Sequence[TaskModel]:
    q = select(TaskModel).where(TaskModel.tenant_id == tenant_id, TaskModel.location_id == location_id)
    if kind is not None:
        q = q.where(TaskModel.kind == kind)
    open_values = [str(s) for s in OPEN_STATUSES]
    if scope == "open":
        q = q.where(TaskModel.status.in_(open_values)).order_by(TaskModel.created_at)
    elif scope == "mine":
        q = q.where(TaskModel.status.in_(open_values), TaskModel.assigned_to == user_id).order_by(
            TaskModel.created_at
        )
    else:
        q = q.order_by(TaskModel.created_at.desc())
    return list(session.execute(q.limit(LIST_LIMIT)).scalars())


def history(session: Session, task: TaskModel) -> list[TaskEventModel]:
    return list(
        session.execute(
            select(TaskEventModel)
            .where(TaskEventModel.task_id == task.id, TaskEventModel.tenant_id == task.tenant_id)
            .order_by(TaskEventModel.occurred_at, TaskEventModel.id)
        ).scalars()
    )


def last_known_table_label(session: Session, tenant_id: uuid.UUID, table_id: uuid.UUID) -> str | None:
    return session.execute(
        select(TaskModel.table_label)
        .where(
            TaskModel.tenant_id == tenant_id,
            TaskModel.table_id == table_id,
            TaskModel.table_label.is_not(None),
        )
        .order_by(TaskModel.created_at.desc())
        .limit(1)
    ).scalar_one_or_none()
