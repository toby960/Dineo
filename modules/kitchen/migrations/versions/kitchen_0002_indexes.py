"""partial indexes for the KDS active and recent views

Revision ID: kitchen_0002
Revises: kitchen_0001
Create Date: 2026-12-04
"""

import sqlalchemy as sa
from alembic import op

revision = "kitchen_0002"
down_revision = "kitchen_0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_index(
        "ix_kitchen_tickets_active",
        "kitchen_tickets",
        ["tenant_id", "location_id", "priority", "queued_at"],
        postgresql_where=sa.text(
            "(status)::text = ANY (ARRAY['QUEUED'::text, 'IN_PROGRESS'::text, 'READY'::text])"
        ),
    )
    op.create_index(
        "ix_kitchen_tickets_recent",
        "kitchen_tickets",
        ["tenant_id", "location_id", "updated_at"],
        postgresql_where=sa.text("(status)::text = ANY (ARRAY['BUMPED'::text, 'VOID'::text])"),
    )


def downgrade() -> None:
    op.drop_index("ix_kitchen_tickets_recent", table_name="kitchen_tickets")
    op.drop_index("ix_kitchen_tickets_active", table_name="kitchen_tickets")
