"""platform: widen platform_audit_log.actor_id to 160 (module actor ids allow 160 characters)

Revision ID: platform_0003
Revises: platform_0002
Create Date: 2026-12-04
"""

import sqlalchemy as sa
from alembic import op

revision = "platform_0003"
down_revision = "platform_0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.alter_column("platform_audit_log", "actor_id", type_=sa.String(160), existing_nullable=False)


def downgrade() -> None:
    # values longer than 120 would not fit back; truncate rather than fail a rollback
    op.execute("UPDATE platform_audit_log SET actor_id = left(actor_id, 120) WHERE length(actor_id) > 120")
    op.alter_column("platform_audit_log", "actor_id", type_=sa.String(120), existing_nullable=False)
