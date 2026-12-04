"""location index for item facts

Revision ID: analytics_0002
Revises: analytics_0001
Create Date: 2026-12-04
"""

from alembic import op

revision = "analytics_0002"
down_revision = "analytics_0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_index(
        "ix_analytics_order_item_facts_location",
        "analytics_order_item_facts",
        ["tenant_id", "location_id", "order_id"],
    )


def downgrade() -> None:
    op.drop_index("ix_analytics_order_item_facts_location", table_name="analytics_order_item_facts")
