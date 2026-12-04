"""Immutable published-menu snapshot (stored as JSON in menu_versions.snapshot).

A snapshot is built from the draft at publish time and never modified afterwards. Orders
reference the MenuVersion id so the exact prices/items offered are reproducible.
Live availability (86'ing) is NOT part of the snapshot; it is an overlay applied at read time.
"""

from __future__ import annotations

import uuid

from pydantic import BaseModel, ConfigDict


class _Frozen(BaseModel):
    model_config = ConfigDict(frozen=True, extra="ignore")


class SnapshotOption(_Frozen):
    id: uuid.UUID
    name: str
    price_delta_minor: int
    sort: int


class SnapshotGroup(_Frozen):
    id: uuid.UUID
    name: str
    min_select: int
    max_select: int
    options: tuple[SnapshotOption, ...]


class SnapshotItem(_Frozen):
    id: uuid.UUID
    category_id: uuid.UUID
    name: str
    description: str
    price_minor: int
    tax_category: str
    image_url: str | None
    allergens: tuple[str, ...]
    allergen_info_verified: bool
    dietary_labels: tuple[str, ...]
    station_ids: tuple[uuid.UUID, ...]
    sort: int
    modifier_groups: tuple[SnapshotGroup, ...]


class SnapshotCategory(_Frozen):
    id: uuid.UUID
    name: str
    sort: int
    items: tuple[SnapshotItem, ...]


class MenuSnapshotDoc(_Frozen):
    currency: str
    categories: tuple[SnapshotCategory, ...]

    def item_index(self) -> dict[uuid.UUID, SnapshotItem]:
        return {i.id: i for c in self.categories for i in c.items}

    def option_ids(self) -> set[uuid.UUID]:
        return {o.id for c in self.categories for i in c.items for g in i.modifier_groups for o in g.options}

    @property
    def item_count(self) -> int:
        return sum(len(c.items) for c in self.categories)
