"""platform: partial index for the dispatcher's backoff check (live failures by event_id)

The outbox poll skips events whose failed consumer is still backing off; that NOT EXISTS
probe looks up platform_delivery_failures by event_id, which is not the PK's leading column.

Revision ID: platform_0002
Revises: platform_0001
Create Date: 2026-12-04
"""

import sqlalchemy as sa
from alembic import op

revision = "platform_0002"
down_revision = "platform_0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_index(
        "ix_platform_delivery_failures_live",
        "platform_delivery_failures",
        ["event_id"],
        postgresql_where=sa.text("dead_lettered_at IS NULL"),
    )


def downgrade() -> None:
    op.drop_index("ix_platform_delivery_failures_live", table_name="platform_delivery_failures")
