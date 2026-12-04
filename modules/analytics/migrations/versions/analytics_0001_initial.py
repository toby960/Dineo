"""analytics initial

Revision ID: analytics_0001
Revises:
Create Date: 2026-12-04
"""

import sqlalchemy as sa
from alembic import op

revision = "analytics_0001"
down_revision = None
branch_labels = ("analytics",)
depends_on = None


def _ts(name: str, nullable: bool = True) -> sa.Column:
    return sa.Column(name, sa.DateTime(timezone=True), nullable=nullable)


def upgrade() -> None:
    op.create_table(
        "analytics_order_facts",
        sa.Column("tenant_id", sa.Uuid(), primary_key=True),
        sa.Column("order_id", sa.Uuid(), primary_key=True),
        sa.Column("location_id", sa.Uuid(), nullable=False),
        sa.Column("order_number", sa.String(40), nullable=True),
        sa.Column("table_session_id", sa.Uuid(), nullable=True),
        sa.Column("source", sa.String(20), nullable=True),
        sa.Column("currency", sa.String(3), nullable=True),
        sa.Column("subtotal_minor", sa.BigInteger(), nullable=True),
        sa.Column("business_date", sa.Date(), nullable=True),
        _ts("submitted_at"),
        _ts("ready_at"),
        _ts("served_at"),
        _ts("rejected_at"),
        _ts("cancelled_at"),
        sa.Column("whole_order_cancelled", sa.Boolean(), nullable=False),
        _ts("updated_at", nullable=False),
    )
    op.create_index(
        "ix_analytics_order_facts_report",
        "analytics_order_facts",
        ["tenant_id", "location_id", "business_date"],
    )
    op.create_table(
        "analytics_order_item_facts",
        sa.Column("tenant_id", sa.Uuid(), primary_key=True),
        sa.Column("order_item_id", sa.Uuid(), primary_key=True),
        sa.Column("order_id", sa.Uuid(), nullable=False),
        sa.Column("location_id", sa.Uuid(), nullable=False),
        sa.Column("menu_item_id", sa.Uuid(), nullable=True),
        sa.Column("name", sa.String(200), nullable=True),
        sa.Column("quantity", sa.Integer(), nullable=True),
        sa.Column("line_total_minor", sa.BigInteger(), nullable=True),
        sa.Column("cancelled", sa.Boolean(), nullable=False),
        _ts("updated_at", nullable=False),
    )
    op.create_index(
        "ix_analytics_order_item_facts_order", "analytics_order_item_facts", ["tenant_id", "order_id"]
    )
    op.create_table(
        "analytics_payment_facts",
        sa.Column("tenant_id", sa.Uuid(), primary_key=True),
        sa.Column("payment_id", sa.Uuid(), primary_key=True),
        sa.Column("location_id", sa.Uuid(), nullable=False),
        sa.Column("bill_id", sa.Uuid(), nullable=True),
        sa.Column("table_session_id", sa.Uuid(), nullable=True),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("amount_minor", sa.BigInteger(), nullable=True),
        sa.Column("tip_minor", sa.BigInteger(), nullable=True),
        sa.Column("currency", sa.String(3), nullable=True),
        sa.Column("method", sa.String(30), nullable=True),
        sa.Column("provider", sa.String(60), nullable=True),
        sa.Column("business_date", sa.Date(), nullable=True),
        _ts("initiated_at"),
        _ts("succeeded_at"),
        _ts("failed_at"),
        _ts("updated_at", nullable=False),
    )
    op.create_index(
        "ix_analytics_payment_facts_report",
        "analytics_payment_facts",
        ["tenant_id", "location_id", "business_date"],
    )
    op.create_table(
        "analytics_refund_facts",
        sa.Column("tenant_id", sa.Uuid(), primary_key=True),
        sa.Column("refund_id", sa.Uuid(), primary_key=True),
        sa.Column("location_id", sa.Uuid(), nullable=False),
        sa.Column("payment_id", sa.Uuid(), nullable=False),
        sa.Column("bill_id", sa.Uuid(), nullable=False),
        sa.Column("amount_minor", sa.BigInteger(), nullable=False),
        sa.Column("currency", sa.String(3), nullable=False),
        _ts("refunded_at", nullable=False),
        sa.Column("business_date", sa.Date(), nullable=False),
    )
    op.create_index(
        "ix_analytics_refund_facts_report",
        "analytics_refund_facts",
        ["tenant_id", "location_id", "business_date"],
    )
    op.create_table(
        "analytics_bill_facts",
        sa.Column("tenant_id", sa.Uuid(), primary_key=True),
        sa.Column("bill_id", sa.Uuid(), primary_key=True),
        sa.Column("location_id", sa.Uuid(), nullable=False),
        sa.Column("table_session_id", sa.Uuid(), nullable=False),
        sa.Column("currency", sa.String(3), nullable=False),
        sa.Column("total_minor", sa.BigInteger(), nullable=False),
        sa.Column("paid_minor", sa.BigInteger(), nullable=False),
        sa.Column("tip_minor", sa.BigInteger(), nullable=False),
        _ts("settled_at", nullable=False),
        sa.Column("business_date", sa.Date(), nullable=False),
    )
    op.create_index(
        "ix_analytics_bill_facts_report",
        "analytics_bill_facts",
        ["tenant_id", "location_id", "business_date"],
    )
    op.create_table(
        "analytics_table_session_facts",
        sa.Column("tenant_id", sa.Uuid(), primary_key=True),
        sa.Column("table_session_id", sa.Uuid(), primary_key=True),
        sa.Column("location_id", sa.Uuid(), nullable=False),
        sa.Column("table_id", sa.Uuid(), nullable=True),
        sa.Column("table_label", sa.String(60), nullable=True),
        sa.Column("business_date", sa.Date(), nullable=True),
        _ts("opened_at"),
        _ts("closed_at"),
        sa.Column("close_reason", sa.String(60), nullable=True),
        _ts("updated_at", nullable=False),
    )
    op.create_index(
        "ix_analytics_table_session_facts_report",
        "analytics_table_session_facts",
        ["tenant_id", "location_id", "business_date"],
    )


def downgrade() -> None:
    for table in (
        "analytics_table_session_facts",
        "analytics_bill_facts",
        "analytics_refund_facts",
        "analytics_payment_facts",
        "analytics_order_item_facts",
        "analytics_order_facts",
    ):
        op.drop_table(table)
