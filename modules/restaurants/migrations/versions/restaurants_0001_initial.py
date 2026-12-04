"""restaurants initial

Revision ID: restaurants_0001
Revises:
Create Date: 2026-12-04
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "restaurants_0001"
down_revision = None
branch_labels = ("restaurants",)
depends_on = None


def upgrade() -> None:
    op.create_table(
        "restaurants_location_settings",
        sa.Column("location_id", sa.Uuid(), primary_key=True),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("data", postgresql.JSONB(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index(
        "ix_restaurants_location_settings_tenant_id", "restaurants_location_settings", ["tenant_id"]
    )
    op.create_table(
        "restaurants_location_settings_versions",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("location_id", sa.Uuid(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("data", postgresql.JSONB(), nullable=False),
        sa.Column("changed_by", sa.String(120), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint(
            "location_id", "version", name="uq_restaurants_location_settings_versions_location_id_version"
        ),
    )
    op.create_index(
        "ix_restaurants_location_settings_versions_tenant_id",
        "restaurants_location_settings_versions",
        ["tenant_id"],
    )
    op.create_table(
        "restaurants_profiles",
        sa.Column("tenant_id", sa.Uuid(), primary_key=True),
        sa.Column("display_name", sa.String(200), nullable=False),
        sa.Column("description", sa.String(2000), nullable=False),
        sa.Column("contact_phone", sa.String(40), nullable=False),
        sa.Column("contact_email", sa.String(320), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("restaurants_profiles")
    op.drop_table("restaurants_location_settings_versions")
    op.drop_table("restaurants_location_settings")
