"""billing initial

Revision ID: billing_0001
Revises:
Create Date: 2026-12-04
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "billing_0001"
down_revision = None
branch_labels = ("billing",)
depends_on = None


def upgrade() -> None:
    op.create_table(
        "billing_bills",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("location_id", sa.Uuid(), nullable=False),
        sa.Column("table_session_id", sa.Uuid(), nullable=False),
        sa.Column("table_id", sa.Uuid(), nullable=False),
        sa.Column("table_label", sa.String(40), nullable=False),
        sa.Column("currency", sa.String(3), nullable=False),
        sa.Column("settings_version", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("subtotal_minor", sa.BigInteger(), nullable=False),
        sa.Column("discount_minor", sa.BigInteger(), nullable=False),
        sa.Column("service_charge_minor", sa.BigInteger(), nullable=False),
        sa.Column("tax_minor", sa.BigInteger(), nullable=False),
        sa.Column("tax_included", sa.Boolean(), nullable=False),
        sa.Column("total_minor", sa.BigInteger(), nullable=False),
        sa.Column("paid_minor", sa.BigInteger(), nullable=False),
        sa.Column("tip_minor", sa.BigInteger(), nullable=False),
        sa.Column("refunded_minor", sa.BigInteger(), nullable=False),
        sa.Column("taxes", postgresql.JSONB(), nullable=False),
        sa.Column("allow_tips", sa.Boolean(), nullable=False),
        sa.Column("allow_custom_tip", sa.Boolean(), nullable=False),
        sa.Column("tip_options_percent", postgresql.JSONB(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("opened_by_type", sa.String(20), nullable=False),
        sa.Column("opened_by_id", sa.String(160), nullable=False),
        sa.Column("settled_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_billing_bills_tenant_id", "billing_bills", ["tenant_id"])
    op.create_index("ix_billing_bills_location_status", "billing_bills", ["location_id", "status"])
    op.create_index(
        "uq_billing_bills_active_per_session",
        "billing_bills",
        ["table_session_id"],
        unique=True,
        postgresql_where=sa.text("status <> 'VOID'"),
    )

    op.create_table(
        "billing_bill_lines",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column(
            "bill_id",
            sa.Uuid(),
            sa.ForeignKey("billing_bills.id", name="fk_billing_bill_lines_bill_id_billing_bills"),
            nullable=False,
        ),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("order_id", sa.Uuid(), nullable=False),
        sa.Column("order_number", sa.String(20), nullable=False),
        sa.Column("order_item_id", sa.Uuid(), nullable=False),
        sa.Column("menu_item_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("quantity", sa.Integer(), nullable=False),
        sa.Column("unit_price_minor", sa.BigInteger(), nullable=False),
        sa.Column("line_total_minor", sa.BigInteger(), nullable=False),
        sa.Column("discount_minor", sa.BigInteger(), nullable=False),
        sa.Column("tax_category", sa.String(40), nullable=False),
        sa.Column("tax_percent", sa.Numeric(7, 4), nullable=False),
        sa.Column("tax_minor", sa.BigInteger(), nullable=False),
        sa.Column("modifiers", postgresql.JSONB(), nullable=False),
    )
    op.create_index("ix_billing_bill_lines_tenant_id", "billing_bill_lines", ["tenant_id"])
    op.create_index("ix_billing_bill_lines_bill_id", "billing_bill_lines", ["bill_id"])

    op.create_table(
        "billing_bill_discounts",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column(
            "bill_id",
            sa.Uuid(),
            sa.ForeignKey("billing_bills.id", name="fk_billing_bill_discounts_bill_id_billing_bills"),
            nullable=False,
        ),
        sa.Column("kind", sa.String(20), nullable=False),
        sa.Column("percent", sa.Numeric(7, 4), nullable=True),
        sa.Column("amount_minor", sa.BigInteger(), nullable=True),
        sa.Column("reason", sa.String(200), nullable=False),
        sa.Column("created_by_type", sa.String(20), nullable=False),
        sa.Column("created_by_id", sa.String(160), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_billing_bill_discounts_tenant_id", "billing_bill_discounts", ["tenant_id"])
    op.create_index("ix_billing_bill_discounts_bill_id", "billing_bill_discounts", ["bill_id"])

    op.create_table(
        "billing_bill_payments",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column(
            "bill_id",
            sa.Uuid(),
            sa.ForeignKey("billing_bills.id", name="fk_billing_bill_payments_bill_id_billing_bills"),
            nullable=False,
        ),
        sa.Column("payment_id", sa.Uuid(), nullable=False),
        sa.Column("amount_minor", sa.BigInteger(), nullable=False),
        sa.Column("tip_minor", sa.BigInteger(), nullable=False),
        sa.Column("currency", sa.String(3), nullable=False),
        sa.Column("method", sa.String(30), nullable=False),
        sa.Column("provider", sa.String(40), nullable=False),
        sa.Column("applied", sa.Boolean(), nullable=False),
        sa.Column("applied_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("payment_id", name="uq_billing_bill_payments_payment_id"),
    )
    op.create_index("ix_billing_bill_payments_tenant_id", "billing_bill_payments", ["tenant_id"])
    op.create_index("ix_billing_bill_payments_bill_id", "billing_bill_payments", ["bill_id"])

    op.create_table(
        "billing_bill_refunds",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column(
            "bill_id",
            sa.Uuid(),
            sa.ForeignKey("billing_bills.id", name="fk_billing_bill_refunds_bill_id_billing_bills"),
            nullable=False,
        ),
        sa.Column("refund_id", sa.Uuid(), nullable=False),
        sa.Column("payment_id", sa.Uuid(), nullable=False),
        sa.Column("amount_minor", sa.BigInteger(), nullable=False),
        sa.Column("currency", sa.String(3), nullable=False),
        sa.Column("recorded_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("refund_id", name="uq_billing_bill_refunds_refund_id"),
    )
    op.create_index("ix_billing_bill_refunds_tenant_id", "billing_bill_refunds", ["tenant_id"])
    op.create_index("ix_billing_bill_refunds_bill_id", "billing_bill_refunds", ["bill_id"])


def downgrade() -> None:
    op.drop_table("billing_bill_refunds")
    op.drop_table("billing_bill_payments")
    op.drop_table("billing_bill_discounts")
    op.drop_table("billing_bill_lines")
    op.drop_table("billing_bills")
