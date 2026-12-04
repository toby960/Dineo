"""ordering initial

Revision ID: ordering_0001
Revises:
Create Date: 2026-12-04
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "ordering_0001"
down_revision = None
branch_labels = ("ordering",)
depends_on = None


def upgrade() -> None:
    op.create_table(
        "ordering_orders",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("location_id", sa.Uuid(), nullable=False),
        sa.Column("number", sa.String(20), nullable=False),
        sa.Column("business_date", sa.Date(), nullable=False),
        sa.Column("table_session_id", sa.Uuid(), nullable=True),
        sa.Column("table_id", sa.Uuid(), nullable=True),
        sa.Column("table_label", sa.String(40), nullable=True),
        sa.Column("source", sa.String(20), nullable=False),
        sa.Column("status", sa.String(30), nullable=False),
        sa.Column("menu_version_id", sa.Uuid(), nullable=False),
        sa.Column("currency", sa.String(3), nullable=False),
        sa.Column("subtotal_minor", sa.BigInteger(), nullable=False),
        sa.Column("requires_acceptance", sa.Boolean(), nullable=False),
        sa.Column("placed_by_type", sa.String(20), nullable=False),
        sa.Column("placed_by_id", sa.String(160), nullable=False),
        sa.Column("status_reason", sa.String(200), nullable=True),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("submitted_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("accepted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("rejected_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("preparation_started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("ready_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("served_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("cancelled_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint(
            "location_id",
            "business_date",
            "number",
            name="uq_ordering_orders_location_id_business_date_number",
        ),
    )
    op.create_index("ix_ordering_orders_tenant_id", "ordering_orders", ["tenant_id"])
    op.create_index("ix_ordering_orders_table_session_id", "ordering_orders", ["table_session_id"])
    op.create_index("ix_ordering_orders_location_status", "ordering_orders", ["location_id", "status"])

    op.create_table(
        "ordering_order_items",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column(
            "order_id",
            sa.Uuid(),
            sa.ForeignKey("ordering_orders.id", name="fk_ordering_order_items_order_id_ordering_orders"),
            nullable=False,
        ),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("menu_item_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("quantity", sa.Integer(), nullable=False),
        sa.Column("base_price_minor", sa.BigInteger(), nullable=False),
        sa.Column("unit_price_minor", sa.BigInteger(), nullable=False),
        sa.Column("line_total_minor", sa.BigInteger(), nullable=False),
        sa.Column("tax_category", sa.String(40), nullable=False),
        sa.Column("station_ids", postgresql.JSONB(), nullable=False),
        sa.Column("special_instructions", sa.String(200), nullable=True),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("preparing_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("ready_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("cancelled_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_ordering_order_items_tenant_id", "ordering_order_items", ["tenant_id"])
    op.create_index("ix_ordering_order_items_order_id", "ordering_order_items", ["order_id"])

    op.create_table(
        "ordering_item_modifiers",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column(
            "order_item_id",
            sa.Uuid(),
            sa.ForeignKey(
                "ordering_order_items.id",
                name="fk_ordering_item_modifiers_order_item_id_ordering_order_items",
            ),
            nullable=False,
        ),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("modifier_group_id", sa.Uuid(), nullable=False),
        sa.Column("group_name", sa.String(200), nullable=False),
        sa.Column("modifier_option_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("price_delta_minor", sa.BigInteger(), nullable=False),
    )
    op.create_index("ix_ordering_item_modifiers_tenant_id", "ordering_item_modifiers", ["tenant_id"])
    op.create_index("ix_ordering_item_modifiers_order_item_id", "ordering_item_modifiers", ["order_item_id"])

    op.create_table(
        "ordering_status_history",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column(
            "order_id",
            sa.Uuid(),
            sa.ForeignKey("ordering_orders.id", name="fk_ordering_status_history_order_id_ordering_orders"),
            nullable=False,
        ),
        sa.Column("from_status", sa.String(30), nullable=True),
        sa.Column("to_status", sa.String(30), nullable=False),
        sa.Column("actor_type", sa.String(20), nullable=False),
        sa.Column("actor_id", sa.String(160), nullable=False),
        sa.Column("reason", sa.String(200), nullable=True),
        sa.Column("details", postgresql.JSONB(), nullable=False),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_ordering_status_history_tenant_id", "ordering_status_history", ["tenant_id"])
    op.create_index("ix_ordering_status_history_order_id", "ordering_status_history", ["order_id"])

    op.create_table(
        "ordering_counters",
        sa.Column("location_id", sa.Uuid(), nullable=False),
        sa.Column("business_date", sa.Date(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("last_value", sa.Integer(), nullable=False),
        sa.PrimaryKeyConstraint("location_id", "business_date", name="pk_ordering_counters"),
    )
    op.create_index("ix_ordering_counters_tenant_id", "ordering_counters", ["tenant_id"])


def downgrade() -> None:
    op.drop_table("ordering_counters")
    op.drop_table("ordering_status_history")
    op.drop_table("ordering_item_modifiers")
    op.drop_table("ordering_order_items")
    op.drop_table("ordering_orders")
