"""Public interface of the menu module.  CONTRACT — signatures fixed by the lead.

Implementer (Agent B) fills in bodies; other modules import only names listed here.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from sqlalchemy.orm import Session

from shared_kernel.registry import ModuleRegistry


@dataclass(frozen=True)
class ModifierOptionInfo:
    id: uuid.UUID
    name: str
    price_delta_minor: int
    is_available: bool


@dataclass(frozen=True)
class ModifierGroupInfo:
    id: uuid.UUID
    name: str
    min_select: int
    max_select: int
    options: tuple[ModifierOptionInfo, ...]


@dataclass(frozen=True)
class OrderableItem:
    id: uuid.UUID
    name: str
    price_minor: int
    currency: str
    tax_category: str
    station_ids: tuple[uuid.UUID, ...]  # kitchen routing; may be empty
    is_available: bool  # live availability (86'd items => False)
    modifier_groups: tuple[ModifierGroupInfo, ...]


@dataclass(frozen=True)
class MenuSnapshot:
    menu_version_id: uuid.UUID  # the currently PUBLISHED version
    items: dict[uuid.UUID, OrderableItem]  # only requested ids that exist in that version


def get_orderable_items(
    session: Session, tenant_id: uuid.UUID, location_id: uuid.UUID, item_ids: list[uuid.UUID]
) -> MenuSnapshot:
    """Resolve items against the location's currently published menu version.

    Raises shared_kernel.errors.NotFound(code="MENU_NOT_PUBLISHED") if nothing is published.
    Item ids missing from the published version are simply absent from `items`.
    Availability reflects live 86'ing and menu schedules at call time.
    """
    from modules.menu.application.public_queries import get_orderable_items as impl

    return impl(session, tenant_id, location_id, item_ids)


def register(registry: ModuleRegistry) -> None:
    from modules.menu.api.routes import router

    registry.add_router(router)
