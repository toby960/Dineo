"""index the memberships.location_id foreign key

Revision ID: identity_0002
Revises: identity_0001
Create Date: 2026-12-04
"""

from alembic import op

revision = "identity_0002"
down_revision = "identity_0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_index("ix_identity_memberships_location_id", "identity_memberships", ["location_id"])


def downgrade() -> None:
    op.drop_index("ix_identity_memberships_location_id", table_name="identity_memberships")
