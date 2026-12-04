"""tables initial

Revision ID: tables_0001
Revises:
Create Date: 2026-12-04
"""

import sqlalchemy as sa
from alembic import op

revision = "tables_0001"
down_revision = None
branch_labels = ("tables",)
depends_on = None


def upgrade() -> None:
    op.create_table(
        "tables_tables",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("location_id", sa.Uuid(), nullable=False),
        sa.Column("label", sa.String(40), nullable=False),
        sa.Column("capacity", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(40), nullable=False),
        sa.Column("status_changed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("qr_token", sa.String(100), nullable=False),
        sa.Column("qr_rotated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("assistance_requested_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("assistance_reason", sa.String(40), nullable=True),
        sa.Column("out_of_service_reason", sa.String(200), nullable=True),
        sa.Column("current_session_id", sa.Uuid(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("location_id", "label", name="uq_tables_tables_location_id_label"),
        sa.UniqueConstraint("qr_token", name="uq_tables_tables_qr_token"),
    )
    op.create_index("ix_tables_tables_tenant_id", "tables_tables", ["tenant_id"])
    op.create_index("ix_tables_tables_location_id", "tables_tables", ["location_id"])

    op.create_table(
        "tables_sessions",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("location_id", sa.Uuid(), nullable=False),
        sa.Column(
            "table_id",
            sa.Uuid(),
            sa.ForeignKey("tables_tables.id", name="fk_tables_sessions_table_id_tables_tables"),
            nullable=False,
        ),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("opened_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("closed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("close_reason", sa.String(200), nullable=True),
        sa.Column("closed_by", sa.String(160), nullable=True),
    )
    op.create_index("ix_tables_sessions_tenant_id", "tables_sessions", ["tenant_id"])
    op.create_index("ix_tables_sessions_table_id", "tables_sessions", ["table_id"])
    op.create_index(
        "uq_tables_sessions_open_per_table",
        "tables_sessions",
        ["table_id"],
        unique=True,
        postgresql_where=sa.text("status = 'OPEN'"),
    )

    op.create_table(
        "tables_session_devices",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column(
            "session_id",
            sa.Uuid(),
            sa.ForeignKey("tables_sessions.id", name="fk_tables_session_devices_session_id_tables_sessions"),
            nullable=False,
        ),
        sa.Column("device_id", sa.String(64), nullable=False),
        sa.Column("joined_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("session_id", "device_id", name="uq_tables_session_devices_session_id_device_id"),
    )
    op.create_index("ix_tables_session_devices_tenant_id", "tables_session_devices", ["tenant_id"])
    op.create_index("ix_tables_session_devices_session_id", "tables_session_devices", ["session_id"])

    op.create_table(
        "tables_status_history",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column(
            "table_id",
            sa.Uuid(),
            sa.ForeignKey("tables_tables.id", name="fk_tables_status_history_table_id_tables_tables"),
            nullable=False,
        ),
        sa.Column("session_id", sa.Uuid(), nullable=True),
        sa.Column("from_status", sa.String(40), nullable=False),
        sa.Column("to_status", sa.String(40), nullable=False),
        sa.Column("actor_type", sa.String(20), nullable=False),
        sa.Column("actor_id", sa.String(160), nullable=False),
        sa.Column("reason", sa.String(200), nullable=True),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_tables_status_history_tenant_id", "tables_status_history", ["tenant_id"])
    op.create_index("ix_tables_status_history_table_id", "tables_status_history", ["table_id"])


def downgrade() -> None:
    op.drop_table("tables_status_history")
    op.drop_table("tables_session_devices")
    op.drop_table("tables_sessions")
    op.drop_table("tables_tables")
