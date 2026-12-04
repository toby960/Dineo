"""partial index for the open task queue

Revision ID: tasks_0002
Revises: tasks_0001
Create Date: 2026-12-04
"""

import sqlalchemy as sa
from alembic import op

revision = "tasks_0002"
down_revision = "tasks_0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_index(
        "ix_tasks_tasks_open",
        "tasks_tasks",
        ["tenant_id", "location_id", "created_at"],
        postgresql_where=sa.text(
            "(status)::text = ANY (ARRAY['OPEN'::text, 'ACKNOWLEDGED'::text, 'IN_PROGRESS'::text])"
        ),
    )


def downgrade() -> None:
    op.drop_index("ix_tasks_tasks_open", table_name="tasks_tasks")
