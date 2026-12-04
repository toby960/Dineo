"""notifications initial

Revision ID: notifications_0001
Revises:
Create Date: 2026-12-04
"""

import sqlalchemy as sa
from alembic import op

revision = "notifications_0001"
down_revision = None
branch_labels = ("notifications",)
depends_on = None


def upgrade() -> None:
    op.create_table(
        "notifications_notifications",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("location_id", sa.Uuid(), nullable=False),
        sa.Column("audience", sa.String(20), nullable=False),
        sa.Column("table_session_id", sa.Uuid(), nullable=True),
        sa.Column("kind", sa.String(60), nullable=False),
        sa.Column("title", sa.String(200), nullable=False),
        sa.Column("body", sa.String(1000), nullable=False),
        sa.Column("dedup_key", sa.String(255), nullable=False),
        sa.Column("source_event_id", sa.Uuid(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint(
            "tenant_id", "dedup_key", name="uq_notifications_notifications_tenant_id_dedup_key"
        ),
    )
    op.create_index(
        "ix_notifications_notifications_feed",
        "notifications_notifications",
        ["tenant_id", "location_id", "audience", "created_at"],
    )
    op.create_index(
        "ix_notifications_notifications_table_session_id",
        "notifications_notifications",
        ["table_session_id"],
    )
    op.create_table(
        "notifications_reads",
        sa.Column("notification_id", sa.Uuid(), primary_key=True),
        sa.Column("user_id", sa.Uuid(), primary_key=True),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("read_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_notifications_reads_tenant_id", "notifications_reads", ["tenant_id"])
    op.create_table(
        "notifications_deliveries",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("notification_id", sa.Uuid(), nullable=False),
        sa.Column("channel", sa.String(40), nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("next_attempt_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("provider_message_id", sa.String(200), nullable=True),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("sent_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint(
            "notification_id", "channel", name="uq_notifications_deliveries_notification_id_channel"
        ),
    )
    op.create_index("ix_notifications_deliveries_tenant_id", "notifications_deliveries", ["tenant_id"])
    op.create_index(
        "ix_notifications_deliveries_due", "notifications_deliveries", ["status", "next_attempt_at"]
    )


def downgrade() -> None:
    op.drop_table("notifications_deliveries")
    op.drop_table("notifications_reads")
    op.drop_table("notifications_notifications")
