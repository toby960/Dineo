"""Implementations behind modules.menu.public (read-only, published version + live overlay)."""

from __future__ import annotations

import uuid

from sqlalchemy.orm import Session

from modules.menu.application.services import availability_map, require_current_snapshot
from modules.menu.domain.rules import effectively_available
from modules.menu.public import MenuSnapshot, ModifierGroupInfo, ModifierOptionInfo, OrderableItem


def get_orderable_items(
    session: Session, tenant_id: uuid.UUID, location_id: uuid.UUID, item_ids: list[uuid.UUID]
) -> MenuSnapshot:
    version, doc = require_current_snapshot(session, tenant_id, location_id)
    index = doc.item_index()
    found = [index[i] for i in dict.fromkeys(item_ids) if i in index]
    item_avail = availability_map(session, location_id, "item", [i.id for i in found])
    option_ids = [o.id for i in found for g in i.modifier_groups for o in g.options]
    option_avail = availability_map(session, location_id, "option", option_ids)
    items: dict[uuid.UUID, OrderableItem] = {}
    for i in found:
        items[i.id] = OrderableItem(
            id=i.id,
            name=i.name,
            price_minor=i.price_minor,
            currency=doc.currency,
            tax_category=i.tax_category,
            station_ids=tuple(i.station_ids),
            is_available=effectively_available(
                item_avail.get(i.id, True),
                [
                    (g.min_select, [option_avail.get(o.id, True) for o in g.options])
                    for g in i.modifier_groups
                ],
            ),
            modifier_groups=tuple(
                ModifierGroupInfo(
                    id=g.id,
                    name=g.name,
                    min_select=g.min_select,
                    max_select=g.max_select,
                    options=tuple(
                        ModifierOptionInfo(
                            id=o.id,
                            name=o.name,
                            price_delta_minor=o.price_delta_minor,
                            is_available=option_avail.get(o.id, True),
                        )
                        for o in g.options
                    ),
                )
                for g in i.modifier_groups
            ),
        )
    return MenuSnapshot(menu_version_id=version.id, items=items)
