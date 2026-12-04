"""payments initial

Revision ID: payments_0001
Revises:
Create Date: 2026-12-04
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "payments_0001"
down_revision = None
branch_labels = ("payments",)
depends_on = None


def upgrade() -> None:
    op.create_table(
        "payments_payments",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("location_id", sa.Uuid(), nullable=False),
        sa.Column("bill_id", sa.Uuid(), nullable=False),
        sa.Column("table_session_id", sa.Uuid(), nullable=False),
        sa.Column("amount_minor", sa.BigInteger(), nullable=False),
        sa.Column("tip_minor", sa.BigInteger(), nullable=False),
        sa.Column("refunded_minor", sa.BigInteger(), nullable=False),
        sa.Column("currency", sa.String(3), nullable=False),
        sa.Column("provider", sa.String(40), nullable=False),
        sa.Column("provider_reference", sa.String(200), nullable=True),
        sa.Column("method", sa.String(30), nullable=False),
        sa.Column("status", sa.String(30), nullable=False),
        sa.Column("failure_reason", sa.String(80), nullable=True),
        sa.Column("initiated_by_type", sa.String(20), nullable=False),
        sa.Column("initiated_by_id", sa.String(160), nullable=False),
        sa.Column("succeeded_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("failed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint(
            "provider", "provider_reference", name="uq_payments_payments_provider_provider_reference"
        ),
    )
    for col in ("tenant_id", "location_id", "bill_id", "table_session_id", "status"):
        op.create_index(f"ix_payments_payments_{col}", "payments_payments", [col])

    op.create_table(
        "payments_refunds",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("location_id", sa.Uuid(), nullable=False),
        sa.Column(
            "payment_id",
            sa.Uuid(),
            sa.ForeignKey("payments_payments.id", name="fk_payments_refunds_payment_id_payments_payments"),
            nullable=False,
        ),
        sa.Column("amount_minor", sa.BigInteger(), nullable=False),
        sa.Column("reason", sa.String(500), nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("provider_refund_reference", sa.String(200), nullable=True),
        sa.Column("failure_reason", sa.String(80), nullable=True),
        sa.Column("requested_by_type", sa.String(20), nullable=False),
        sa.Column("requested_by_id", sa.String(160), nullable=False),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint(
            "provider_refund_reference", name="uq_payments_refunds_provider_refund_reference"
        ),
    )
    op.create_index("ix_payments_refunds_tenant_id", "payments_refunds", ["tenant_id"])
    op.create_index("ix_payments_refunds_payment_id", "payments_refunds", ["payment_id"])

    op.create_table(
        "payments_webhook_events",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column("provider", sa.String(40), nullable=False),
        sa.Column("provider_event_id", sa.String(200), nullable=False),
        sa.Column("event_type", sa.String(40), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=True),
        sa.Column("payment_id", sa.Uuid(), nullable=True),
        sa.Column("received_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("processed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("outcome", sa.String(40), nullable=False),
        sa.UniqueConstraint(
            "provider", "provider_event_id", name="uq_payments_webhook_events_provider_provider_event_id"
        ),
    )
    op.create_index("ix_payments_webhook_events_tenant_id", "payments_webhook_events", ["tenant_id"])
    op.create_index("ix_payments_webhook_events_payment_id", "payments_webhook_events", ["payment_id"])

    op.create_table(
        "payments_reconciliation_runs",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("location_id", sa.Uuid(), nullable=False),
        sa.Column("business_date", sa.Date(), nullable=False),
        sa.Column("provider", sa.String(40), nullable=False),
        sa.Column("run_by", sa.String(160), nullable=False),
        sa.Column("summary", postgresql.JSONB(), nullable=False),
        sa.Column("mismatches", postgresql.JSONB(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index(
        "ix_payments_reconciliation_runs_tenant_id", "payments_reconciliation_runs", ["tenant_id"]
    )
    op.create_index(
        "ix_payments_reconciliation_runs_location_id", "payments_reconciliation_runs", ["location_id"]
    )

    op.create_table(
        "payments_fake_checkouts",
        sa.Column("provider_reference", sa.String(100), primary_key=True),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("location_id", sa.Uuid(), nullable=False),
        sa.Column("merchant_reference", sa.String(100), nullable=False),
        sa.Column("amount_minor", sa.BigInteger(), nullable=False),
        sa.Column("currency", sa.String(3), nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("refunded_minor", sa.BigInteger(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_payments_fake_checkouts_tenant_id", "payments_fake_checkouts", ["tenant_id"])

    op.create_table(
        "payments_fake_refunds",
        sa.Column("provider_refund_reference", sa.String(100), primary_key=True),
        sa.Column("provider_reference", sa.String(100), nullable=False),
        sa.Column("idempotency_key", sa.String(200), nullable=False),
        sa.Column("amount_minor", sa.BigInteger(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("idempotency_key", name="uq_payments_fake_refunds_idempotency_key"),
    )
    op.create_index(
        "ix_payments_fake_refunds_provider_reference", "payments_fake_refunds", ["provider_reference"]
    )


def downgrade() -> None:
    op.drop_table("payments_fake_refunds")
    op.drop_table("payments_fake_checkouts")
    op.drop_table("payments_reconciliation_runs")
    op.drop_table("payments_webhook_events")
    op.drop_table("payments_refunds")
    op.drop_table("payments_payments")
