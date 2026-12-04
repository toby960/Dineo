"""kitchen initial

Revision ID: kitchen_0001
Revises:
Create Date: 2026-12-04
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "kitchen_0001"
down_revision = None
branch_labels = ("kitchen",)
depends_on = None


def _ts() -> list[sa.Column]:
    return [
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    ]


def upgrade() -> None:
    op.create_table(
        "kitchen_stations",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("location_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(100), nullable=False),
        sa.Column("is_default", sa.Boolean(), nullable=False),
        sa.Column("sort", sa.Integer(), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        *_ts(),
        sa.UniqueConstraint("location_id", "name", name="uq_kitchen_stations_location_id_name"),
    )
    op.create_index("ix_kitchen_stations_tenant_id", "kitchen_stations", ["tenant_id"])
    op.create_index("ix_kitchen_stations_location_id", "kitchen_stations", ["location_id"])
    op.create_index(
        "ix_kitchen_stations_one_default",
        "kitchen_stations",
        ["location_id"],
        unique=True,
        postgresql_where=sa.text("is_default"),
    )

    op.create_table(
        "kitchen_orders",
        sa.Column("order_id", sa.Uuid(), primary_key=True),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("location_id", sa.Uuid(), nullable=False),
        sa.Column("order_number", sa.String(40), nullable=True),
        sa.Column("table_label", sa.String(60), nullable=True),
        sa.Column("table_session_id", sa.Uuid(), nullable=True),
        sa.Column("requires_acceptance", sa.Boolean(), nullable=False),
        sa.Column("submitted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("accepted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("rejected_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("cancelled_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("cancelled_item_ids", postgresql.JSONB(), nullable=False),
        sa.Column("served_at", sa.DateTime(timezone=True), nullable=True),
        *_ts(),
    )
    op.create_index("ix_kitchen_orders_tenant_id", "kitchen_orders", ["tenant_id"])

    op.create_table(
        "kitchen_tickets",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("location_id", sa.Uuid(), nullable=False),
        sa.Column("order_id", sa.Uuid(), nullable=False),
        sa.Column("order_number", sa.String(40), nullable=False),
        sa.Column("table_label", sa.String(60), nullable=True),
        sa.Column(
            "station_id",
            sa.Uuid(),
            sa.ForeignKey("kitchen_stations.id", name="fk_kitchen_tickets_station_id_kitchen_stations"),
            nullable=False,
        ),
        sa.Column("status", sa.String(30), nullable=False),
        sa.Column("priority", sa.Integer(), nullable=False),
        sa.Column("queued_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("accepted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("ready_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("bumped_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("recalled_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("served_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("voided_at", sa.DateTime(timezone=True), nullable=True),
        *_ts(),
        sa.UniqueConstraint("order_id", "station_id", name="uq_kitchen_tickets_order_id_station_id"),
    )
    op.create_index("ix_kitchen_tickets_tenant_id", "kitchen_tickets", ["tenant_id"])
    op.create_index("ix_kitchen_tickets_location_id", "kitchen_tickets", ["location_id"])
    op.create_index("ix_kitchen_tickets_order_id", "kitchen_tickets", ["order_id"])
    op.create_index("ix_kitchen_tickets_station_id", "kitchen_tickets", ["station_id"])

    op.create_table(
        "kitchen_ticket_items",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column(
            "ticket_id",
            sa.Uuid(),
            sa.ForeignKey("kitchen_tickets.id", name="fk_kitchen_ticket_items_ticket_id_kitchen_tickets"),
            nullable=False,
        ),
        sa.Column("order_id", sa.Uuid(), nullable=False),
        sa.Column("order_item_id", sa.Uuid(), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("quantity", sa.Integer(), nullable=False),
        sa.Column("modifiers", postgresql.JSONB(), nullable=False),
        sa.Column("special_instructions", sa.String(200), nullable=True),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("ready_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("voided_at", sa.DateTime(timezone=True), nullable=True),
        *_ts(),
        sa.UniqueConstraint(
            "ticket_id", "order_item_id", name="uq_kitchen_ticket_items_ticket_id_order_item_id"
        ),
    )
    op.create_index("ix_kitchen_ticket_items_tenant_id", "kitchen_ticket_items", ["tenant_id"])
    op.create_index("ix_kitchen_ticket_items_ticket_id", "kitchen_ticket_items", ["ticket_id"])
    op.create_index("ix_kitchen_ticket_items_order_item_id", "kitchen_ticket_items", ["order_item_id"])


def downgrade() -> None:
    op.drop_table("kitchen_ticket_items")
    op.drop_table("kitchen_tickets")
    op.drop_table("kitchen_orders")
    op.drop_table("kitchen_stations")
