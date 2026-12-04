"""Menu persistence. Tables prefixed `menu_`. Every row carries tenant_id + location_id."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    ARRAY,
    BigInteger,
    Boolean,
    DateTime,
    ForeignKey,
    Integer,
    String,
    UniqueConstraint,
    Uuid,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from shared_kernel.clock import utcnow
from shared_kernel.db import Base, TimestampMixin
from shared_kernel.ids import new_id


class CategoryModel(TimestampMixin, Base):
    __tablename__ = "menu_categories"
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=new_id)
    tenant_id: Mapped[uuid.UUID] = mapped_column(Uuid, index=True)
    location_id: Mapped[uuid.UUID] = mapped_column(Uuid, index=True)
    name: Mapped[str] = mapped_column(String(120))
    sort: Mapped[int] = mapped_column(Integer, default=0)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)


class ItemModel(TimestampMixin, Base):
    __tablename__ = "menu_items"
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=new_id)
    tenant_id: Mapped[uuid.UUID] = mapped_column(Uuid, index=True)
    location_id: Mapped[uuid.UUID] = mapped_column(Uuid, index=True)
    category_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("menu_categories.id"), index=True)
    name: Mapped[str] = mapped_column(String(160))
    description: Mapped[str] = mapped_column(String(2000), default="")
    price_minor: Mapped[int] = mapped_column(BigInteger)
    tax_category: Mapped[str] = mapped_column(String(40), default="standard")
    image_url: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    allergens: Mapped[list[str]] = mapped_column(ARRAY(String(40)), default=list)
    allergen_info_verified: Mapped[bool] = mapped_column(Boolean, default=False)
    dietary_labels: Mapped[list[str]] = mapped_column(ARRAY(String(40)), default=list)
    station_ids: Mapped[list[uuid.UUID]] = mapped_column(ARRAY(Uuid), default=list)
    sort: Mapped[int] = mapped_column(Integer, default=0)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)


class ModifierGroupModel(TimestampMixin, Base):
    __tablename__ = "menu_modifier_groups"
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=new_id)
    tenant_id: Mapped[uuid.UUID] = mapped_column(Uuid, index=True)
    location_id: Mapped[uuid.UUID] = mapped_column(Uuid, index=True)
    name: Mapped[str] = mapped_column(String(120))
    min_select: Mapped[int] = mapped_column(Integer, default=0)
    max_select: Mapped[int] = mapped_column(Integer, default=1)


class ModifierOptionModel(TimestampMixin, Base):
    __tablename__ = "menu_modifier_options"
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=new_id)
    tenant_id: Mapped[uuid.UUID] = mapped_column(Uuid, index=True)
    location_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    group_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("menu_modifier_groups.id"), index=True)
    name: Mapped[str] = mapped_column(String(120))
    price_delta_minor: Mapped[int] = mapped_column(BigInteger, default=0)
    sort: Mapped[int] = mapped_column(Integer, default=0)


class ItemModifierGroupModel(Base):
    """Ordered attachment of modifier groups to an item."""

    __tablename__ = "menu_item_modifier_groups"
    __table_args__ = (UniqueConstraint("item_id", "group_id"),)
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=new_id)
    tenant_id: Mapped[uuid.UUID] = mapped_column(Uuid, index=True)
    item_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("menu_items.id"), index=True)
    group_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("menu_modifier_groups.id"), index=True)
    sort: Mapped[int] = mapped_column(Integer, default=0)


class MenuVersionModel(Base):
    """Immutable published snapshot. Rows are only ever inserted."""

    __tablename__ = "menu_versions"
    __table_args__ = (UniqueConstraint("location_id", "number"),)
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=new_id)
    tenant_id: Mapped[uuid.UUID] = mapped_column(Uuid, index=True)
    location_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    number: Mapped[int] = mapped_column(Integer)
    snapshot: Mapped[dict[str, Any]] = mapped_column(JSONB)
    item_count: Mapped[int] = mapped_column(Integer, default=0)
    published_by: Mapped[str] = mapped_column(String(160))
    published_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class AvailabilityModel(Base):
    """Live availability overlay (86'ing). Absent row == available."""

    __tablename__ = "menu_availability"
    __table_args__ = (UniqueConstraint("location_id", "target_kind", "target_id"),)
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=new_id)
    tenant_id: Mapped[uuid.UUID] = mapped_column(Uuid, index=True)
    location_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    target_kind: Mapped[str] = mapped_column(String(20))  # "item" | "option"
    target_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    is_available: Mapped[bool] = mapped_column(Boolean, default=True)
    updated_by: Mapped[str] = mapped_column(String(160))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
