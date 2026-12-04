"""menu initial

Revision ID: menu_0001
Revises:
Create Date: 2026-12-04
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "menu_0001"
down_revision = None
branch_labels = ("menu",)
depends_on = None


def _ts() -> list[sa.Column]:
    return [
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    ]


def upgrade() -> None:
    op.create_table(
        "menu_categories",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("location_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("sort", sa.Integer(), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        *_ts(),
    )
    op.create_index("ix_menu_categories_tenant_id", "menu_categories", ["tenant_id"])
    op.create_index("ix_menu_categories_location_id", "menu_categories", ["location_id"])

    op.create_table(
        "menu_items",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("location_id", sa.Uuid(), nullable=False),
        sa.Column(
            "category_id",
            sa.Uuid(),
            sa.ForeignKey("menu_categories.id", name="fk_menu_items_category_id_menu_categories"),
            nullable=False,
        ),
        sa.Column("name", sa.String(160), nullable=False),
        sa.Column("description", sa.String(2000), nullable=False),
        sa.Column("price_minor", sa.BigInteger(), nullable=False),
        sa.Column("tax_category", sa.String(40), nullable=False),
        sa.Column("image_url", sa.String(1000), nullable=True),
        sa.Column("allergens", postgresql.ARRAY(sa.String(40)), nullable=False),
        sa.Column("allergen_info_verified", sa.Boolean(), nullable=False),
        sa.Column("dietary_labels", postgresql.ARRAY(sa.String(40)), nullable=False),
        sa.Column("station_ids", postgresql.ARRAY(sa.Uuid()), nullable=False),
        sa.Column("sort", sa.Integer(), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        *_ts(),
    )
    op.create_index("ix_menu_items_tenant_id", "menu_items", ["tenant_id"])
    op.create_index("ix_menu_items_location_id", "menu_items", ["location_id"])
    op.create_index("ix_menu_items_category_id", "menu_items", ["category_id"])

    op.create_table(
        "menu_modifier_groups",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("location_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("min_select", sa.Integer(), nullable=False),
        sa.Column("max_select", sa.Integer(), nullable=False),
        *_ts(),
    )
    op.create_index("ix_menu_modifier_groups_tenant_id", "menu_modifier_groups", ["tenant_id"])
    op.create_index("ix_menu_modifier_groups_location_id", "menu_modifier_groups", ["location_id"])

    op.create_table(
        "menu_modifier_options",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("location_id", sa.Uuid(), nullable=False),
        sa.Column(
            "group_id",
            sa.Uuid(),
            sa.ForeignKey(
                "menu_modifier_groups.id", name="fk_menu_modifier_options_group_id_menu_modifier_groups"
            ),
            nullable=False,
        ),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("price_delta_minor", sa.BigInteger(), nullable=False),
        sa.Column("sort", sa.Integer(), nullable=False),
        *_ts(),
    )
    op.create_index("ix_menu_modifier_options_tenant_id", "menu_modifier_options", ["tenant_id"])
    op.create_index("ix_menu_modifier_options_group_id", "menu_modifier_options", ["group_id"])

    op.create_table(
        "menu_item_modifier_groups",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column(
            "item_id",
            sa.Uuid(),
            sa.ForeignKey("menu_items.id", name="fk_menu_item_modifier_groups_item_id_menu_items"),
            nullable=False,
        ),
        sa.Column(
            "group_id",
            sa.Uuid(),
            sa.ForeignKey(
                "menu_modifier_groups.id", name="fk_menu_item_modifier_groups_group_id_menu_modifier_groups"
            ),
            nullable=False,
        ),
        sa.Column("sort", sa.Integer(), nullable=False),
        sa.UniqueConstraint("item_id", "group_id", name="uq_menu_item_modifier_groups_item_id_group_id"),
    )
    op.create_index("ix_menu_item_modifier_groups_tenant_id", "menu_item_modifier_groups", ["tenant_id"])
    op.create_index("ix_menu_item_modifier_groups_item_id", "menu_item_modifier_groups", ["item_id"])
    op.create_index("ix_menu_item_modifier_groups_group_id", "menu_item_modifier_groups", ["group_id"])

    op.create_table(
        "menu_versions",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("location_id", sa.Uuid(), nullable=False),
        sa.Column("number", sa.Integer(), nullable=False),
        sa.Column("snapshot", postgresql.JSONB(), nullable=False),
        sa.Column("item_count", sa.Integer(), nullable=False),
        sa.Column("published_by", sa.String(160), nullable=False),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("location_id", "number", name="uq_menu_versions_location_id_number"),
    )
    op.create_index("ix_menu_versions_tenant_id", "menu_versions", ["tenant_id"])

    op.create_table(
        "menu_availability",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("location_id", sa.Uuid(), nullable=False),
        sa.Column("target_kind", sa.String(20), nullable=False),
        sa.Column("target_id", sa.Uuid(), nullable=False),
        sa.Column("is_available", sa.Boolean(), nullable=False),
        sa.Column("updated_by", sa.String(160), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint(
            "location_id",
            "target_kind",
            "target_id",
            name="uq_menu_availability_location_id_target_kind_target_id",
        ),
    )
    op.create_index("ix_menu_availability_tenant_id", "menu_availability", ["tenant_id"])


def downgrade() -> None:
    op.drop_table("menu_availability")
    op.drop_table("menu_versions")
    op.drop_table("menu_item_modifier_groups")
    op.drop_table("menu_modifier_options")
    op.drop_table("menu_modifier_groups")
    op.drop_table("menu_items")
    op.drop_table("menu_categories")
