"""tasks initial

Revision ID: tasks_0001
Revises:
Create Date: 2026-12-04
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "tasks_0001"
down_revision = None
branch_labels = ("tasks",)
depends_on = None


def upgrade() -> None:
    op.create_table(
        "tasks_tasks",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("location_id", sa.Uuid(), nullable=False),
        sa.Column("kind", sa.String(30), nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("title", sa.String(200), nullable=False),
        sa.Column("notes", sa.String(500), nullable=False),
        sa.Column("table_id", sa.Uuid(), nullable=True),
        sa.Column("table_label", sa.String(60), nullable=True),
        sa.Column("table_session_id", sa.Uuid(), nullable=True),
        sa.Column("order_id", sa.Uuid(), nullable=True),
        sa.Column("assigned_to", sa.Uuid(), nullable=True),
        sa.Column("dedup_key", sa.String(200), nullable=False),
        sa.Column("created_by", sa.String(160), nullable=False),
        sa.Column("completed_by", sa.String(160), nullable=True),
        sa.Column("acknowledged_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("cancelled_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("tenant_id", "dedup_key", name="uq_tasks_tasks_tenant_id_dedup_key"),
    )
    op.create_index("ix_tasks_tasks_tenant_id", "tasks_tasks", ["tenant_id"])
    op.create_index("ix_tasks_tasks_location_id", "tasks_tasks", ["location_id"])

    op.create_table(
        "tasks_task_events",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column(
            "task_id",
            sa.Uuid(),
            sa.ForeignKey("tasks_tasks.id", name="fk_tasks_task_events_task_id_tasks_tasks"),
            nullable=False,
        ),
        sa.Column("action", sa.String(40), nullable=False),
        sa.Column("actor", sa.String(160), nullable=False),
        sa.Column("from_status", sa.String(20), nullable=True),
        sa.Column("to_status", sa.String(20), nullable=True),
        sa.Column("assigned_to", sa.Uuid(), nullable=True),
        sa.Column("details", postgresql.JSONB(), nullable=False),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_tasks_task_events_tenant_id", "tasks_task_events", ["tenant_id"])
    op.create_index("ix_tasks_task_events_task_id", "tasks_task_events", ["task_id"])

    op.create_table(
        "tasks_markers",
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("key", sa.String(200), nullable=False),
        sa.Column("reason", sa.String(120), nullable=False),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("tenant_id", "key", name="pk_tasks_markers"),
    )


def downgrade() -> None:
    op.drop_table("tasks_markers")
    op.drop_table("tasks_task_events")
    op.drop_table("tasks_tasks")
