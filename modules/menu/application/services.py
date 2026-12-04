"""Menu application services: draft editing, publication, live availability.

All functions take an explicit tenant_id/location_id and filter by both; resources of
another tenant or location are reported as NotFound. Nothing here commits.
"""

from __future__ import annotations

import threading
import uuid
from collections import OrderedDict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import Any, Literal

from sqlalchemy import delete, func, select, text
from sqlalchemy.orm import Session

from modules.menu.domain.rules import (
    ALLERGEN_CODES,
    DIETARY_LABELS,
    GroupShape,
    group_publication_problems,
    normalize_codes,
    validate_group_bounds,
    validate_price,
)
from modules.menu.domain.snapshot import (
    MenuSnapshotDoc,
    SnapshotCategory,
    SnapshotGroup,
    SnapshotItem,
    SnapshotOption,
)
from modules.menu.infrastructure.models import (
    AvailabilityModel,
    CategoryModel,
    ItemModel,
    ItemModifierGroupModel,
    MenuVersionModel,
    ModifierGroupModel,
    ModifierOptionModel,
)
from modules.restaurants.public import get_location_settings
from shared_kernel.audit import record_audit
from shared_kernel.clock import utcnow
from shared_kernel.errors import Conflict, NotFound, ValidationFailed
from shared_kernel.events import Actor

TargetKind = Literal["item", "option"]


_LABELS: dict[type[Any], str] = {
    CategoryModel: "Category",
    ItemModel: "Menu item",
    ModifierGroupModel: "Modifier group",
    ModifierOptionModel: "Modifier option",
}


def _actor_ref(actor: Actor) -> str:
    return f"{actor.type}:{actor.id}"


def _get_owned[M: (CategoryModel, ItemModel, ModifierGroupModel, ModifierOptionModel)](
    session: Session, model: type[M], tenant_id: uuid.UUID, location_id: uuid.UUID, obj_id: uuid.UUID
) -> M:
    obj = session.get(model, obj_id)
    if obj is None or obj.tenant_id != tenant_id or obj.location_id != location_id:
        raise NotFound(f"{_LABELS[model]} not found")
    return obj


def _assert_name_free(
    session: Session,
    model: type[CategoryModel] | type[ItemModel] | type[ModifierOptionModel],
    name: str,
    *scope: Any,
    exclude_id: uuid.UUID | None = None,
) -> None:
    """Names are unique (case-insensitive) within their parent: categories per location,
    items per category, options per modifier group. Duplicates confuse guests and staff."""
    q = select(model.id).where(*scope, func.lower(model.name) == name.lower())
    if exclude_id is not None:
        q = q.where(model.id != exclude_id)
    if session.execute(q.limit(1)).first() is not None:
        raise Conflict(
            f"{_LABELS[model]} named {name!r} already exists here",
            code="DUPLICATE_NAME",
            details=[{"field": "name"}],
        )


# ---------------------------------------------------------------- categories
def list_categories(session: Session, tenant_id: uuid.UUID, location_id: uuid.UUID) -> list[CategoryModel]:
    return list(
        session.execute(
            select(CategoryModel)
            .where(CategoryModel.tenant_id == tenant_id, CategoryModel.location_id == location_id)
            .order_by(CategoryModel.sort, CategoryModel.name, CategoryModel.id)
        ).scalars()
    )


def create_category(
    session: Session, tenant_id: uuid.UUID, location_id: uuid.UUID, *, name: str, sort: int, is_active: bool
) -> CategoryModel:
    _assert_name_free(
        session,
        CategoryModel,
        name,
        CategoryModel.tenant_id == tenant_id,
        CategoryModel.location_id == location_id,
    )
    row = CategoryModel(
        tenant_id=tenant_id, location_id=location_id, name=name, sort=sort, is_active=is_active
    )
    session.add(row)
    session.flush()
    return row


def update_category(
    session: Session,
    tenant_id: uuid.UUID,
    location_id: uuid.UUID,
    category_id: uuid.UUID,
    changes: dict[str, Any],
) -> CategoryModel:
    row = _get_owned(session, CategoryModel, tenant_id, location_id, category_id)
    if changes.get("name") is not None:
        _assert_name_free(
            session,
            CategoryModel,
            changes["name"],
            CategoryModel.tenant_id == tenant_id,
            CategoryModel.location_id == location_id,
            exclude_id=row.id,
        )
    for key in ("name", "sort", "is_active"):
        if key in changes and changes[key] is not None:
            setattr(row, key, changes[key])
    session.flush()
    return row


def delete_category(
    session: Session, tenant_id: uuid.UUID, location_id: uuid.UUID, category_id: uuid.UUID
) -> None:
    row = _get_owned(session, CategoryModel, tenant_id, location_id, category_id)
    has_items = session.execute(
        select(func.count()).select_from(ItemModel).where(ItemModel.category_id == row.id)
    ).scalar_one()
    if has_items:
        raise Conflict("Category still has items; move or delete them first", code="CATEGORY_NOT_EMPTY")
    session.delete(row)
    session.flush()


# ---------------------------------------------------------------- items
def list_items(
    session: Session, tenant_id: uuid.UUID, location_id: uuid.UUID, category_id: uuid.UUID | None = None
) -> list[ItemModel]:
    q = select(ItemModel).where(ItemModel.tenant_id == tenant_id, ItemModel.location_id == location_id)
    if category_id is not None:
        q = q.where(ItemModel.category_id == category_id)
    return list(session.execute(q.order_by(ItemModel.sort, ItemModel.name, ItemModel.id)).scalars())


def get_item(session: Session, tenant_id: uuid.UUID, location_id: uuid.UUID, item_id: uuid.UUID) -> ItemModel:
    return _get_owned(session, ItemModel, tenant_id, location_id, item_id)


def _apply_item_fields(
    session: Session, row: ItemModel, tenant_id: uuid.UUID, location_id: uuid.UUID, data: dict[str, Any]
) -> None:
    if "category_id" in data:
        if data["category_id"] is None:
            raise ValidationFailed("category_id cannot be null")
        _get_owned(session, CategoryModel, tenant_id, location_id, data["category_id"])
        row.category_id = data["category_id"]
    if "price_minor" in data:
        if data["price_minor"] is None:
            raise ValidationFailed("price_minor cannot be null")
        row.price_minor = validate_price(data["price_minor"])
    if "allergens" in data:
        row.allergens = normalize_codes(data["allergens"] or [], ALLERGEN_CODES, "allergens")
    if "dietary_labels" in data:
        row.dietary_labels = normalize_codes(data["dietary_labels"] or [], DIETARY_LABELS, "dietary_labels")
    if "station_ids" in data:
        row.station_ids = list(dict.fromkeys(data["station_ids"] or []))
    if "image_url" in data:
        row.image_url = data["image_url"]
    for key in ("name", "description", "tax_category", "allergen_info_verified", "sort", "is_active"):
        if key in data:
            if data[key] is None:
                raise ValidationFailed(f"{key} cannot be null")
            setattr(row, key, data[key])
    if "name" in data or "category_id" in data:
        _assert_name_free(
            session,
            ItemModel,
            row.name,
            ItemModel.tenant_id == tenant_id,
            ItemModel.category_id == row.category_id,
            exclude_id=row.id,
        )


def create_item(
    session: Session, tenant_id: uuid.UUID, location_id: uuid.UUID, data: dict[str, Any]
) -> ItemModel:
    row = ItemModel(tenant_id=tenant_id, location_id=location_id)
    _apply_item_fields(session, row, tenant_id, location_id, data)
    session.add(row)
    session.flush()
    return row


def update_item(
    session: Session,
    tenant_id: uuid.UUID,
    location_id: uuid.UUID,
    item_id: uuid.UUID,
    changes: dict[str, Any],
    actor: Actor,
) -> ItemModel:
    row = get_item(session, tenant_id, location_id, item_id)
    old_price = row.price_minor
    _apply_item_fields(session, row, tenant_id, location_id, changes)
    if row.price_minor != old_price:
        record_audit(
            session,
            tenant_id=tenant_id,
            location_id=location_id,
            actor=actor,
            action="menu.item_price_changed",
            resource_type="menu_item",
            resource_id=row.id,
            details={"from": old_price, "to": row.price_minor, "draft": True},
        )
    session.flush()
    return row


def delete_item(session: Session, tenant_id: uuid.UUID, location_id: uuid.UUID, item_id: uuid.UUID) -> None:
    row = get_item(session, tenant_id, location_id, item_id)
    session.execute(delete(ItemModifierGroupModel).where(ItemModifierGroupModel.item_id == row.id))
    session.delete(row)
    session.flush()


def item_group_ids(session: Session, item_ids: Sequence[uuid.UUID]) -> dict[uuid.UUID, list[uuid.UUID]]:
    out: dict[uuid.UUID, list[uuid.UUID]] = {i: [] for i in item_ids}
    if not item_ids:
        return out
    rows = session.execute(
        select(ItemModifierGroupModel)
        .where(ItemModifierGroupModel.item_id.in_(list(item_ids)))
        .order_by(ItemModifierGroupModel.sort, ItemModifierGroupModel.id)
    ).scalars()
    for r in rows:
        out[r.item_id].append(r.group_id)
    return out


def set_item_groups(
    session: Session,
    tenant_id: uuid.UUID,
    location_id: uuid.UUID,
    item_id: uuid.UUID,
    group_ids: list[uuid.UUID],
) -> ItemModel:
    item = get_item(session, tenant_id, location_id, item_id)
    if len(set(group_ids)) != len(group_ids):
        raise ValidationFailed("group_ids must be unique", code="DUPLICATE_GROUP")
    for gid in group_ids:
        _get_owned(session, ModifierGroupModel, tenant_id, location_id, gid)
    session.execute(delete(ItemModifierGroupModel).where(ItemModifierGroupModel.item_id == item.id))
    for pos, gid in enumerate(group_ids):
        session.add(ItemModifierGroupModel(tenant_id=tenant_id, item_id=item.id, group_id=gid, sort=pos))
    session.flush()
    return item


# ---------------------------------------------------------------- modifier groups/options
def list_groups(session: Session, tenant_id: uuid.UUID, location_id: uuid.UUID) -> list[ModifierGroupModel]:
    return list(
        session.execute(
            select(ModifierGroupModel)
            .where(ModifierGroupModel.tenant_id == tenant_id, ModifierGroupModel.location_id == location_id)
            .order_by(ModifierGroupModel.name, ModifierGroupModel.id)
        ).scalars()
    )


def get_group(
    session: Session, tenant_id: uuid.UUID, location_id: uuid.UUID, group_id: uuid.UUID
) -> ModifierGroupModel:
    return _get_owned(session, ModifierGroupModel, tenant_id, location_id, group_id)


def options_by_group(
    session: Session, group_ids: Sequence[uuid.UUID]
) -> dict[uuid.UUID, list[ModifierOptionModel]]:
    out: dict[uuid.UUID, list[ModifierOptionModel]] = {g: [] for g in group_ids}
    if not group_ids:
        return out
    rows = session.execute(
        select(ModifierOptionModel)
        .where(ModifierOptionModel.group_id.in_(list(group_ids)))
        .order_by(ModifierOptionModel.sort, ModifierOptionModel.name, ModifierOptionModel.id)
    ).scalars()
    for r in rows:
        out[r.group_id].append(r)
    return out


def create_group(
    session: Session,
    tenant_id: uuid.UUID,
    location_id: uuid.UUID,
    *,
    name: str,
    min_select: int,
    max_select: int,
) -> ModifierGroupModel:
    validate_group_bounds(min_select, max_select)
    row = ModifierGroupModel(
        tenant_id=tenant_id, location_id=location_id, name=name, min_select=min_select, max_select=max_select
    )
    session.add(row)
    session.flush()
    return row


def update_group(
    session: Session,
    tenant_id: uuid.UUID,
    location_id: uuid.UUID,
    group_id: uuid.UUID,
    changes: dict[str, Any],
) -> ModifierGroupModel:
    row = get_group(session, tenant_id, location_id, group_id)
    new_min = changes.get("min_select")
    new_max = changes.get("max_select")
    validate_group_bounds(
        row.min_select if new_min is None else new_min, row.max_select if new_max is None else new_max
    )
    for key in ("name", "min_select", "max_select"):
        if changes.get(key) is not None:
            setattr(row, key, changes[key])
    session.flush()
    return row


def delete_group(session: Session, tenant_id: uuid.UUID, location_id: uuid.UUID, group_id: uuid.UUID) -> None:
    row = get_group(session, tenant_id, location_id, group_id)
    session.execute(delete(ItemModifierGroupModel).where(ItemModifierGroupModel.group_id == row.id))
    session.execute(delete(ModifierOptionModel).where(ModifierOptionModel.group_id == row.id))
    session.delete(row)
    session.flush()


def create_option(
    session: Session,
    tenant_id: uuid.UUID,
    location_id: uuid.UUID,
    group_id: uuid.UUID,
    *,
    name: str,
    price_delta_minor: int,
    sort: int,
) -> ModifierOptionModel:
    group = get_group(session, tenant_id, location_id, group_id)
    _assert_name_free(session, ModifierOptionModel, name, ModifierOptionModel.group_id == group.id)
    row = ModifierOptionModel(
        tenant_id=tenant_id,
        location_id=location_id,
        group_id=group.id,
        name=name,
        price_delta_minor=validate_price(price_delta_minor, "price_delta_minor"),
        sort=sort,
    )
    session.add(row)
    session.flush()
    return row


def get_option(
    session: Session, tenant_id: uuid.UUID, location_id: uuid.UUID, option_id: uuid.UUID
) -> ModifierOptionModel:
    return _get_owned(session, ModifierOptionModel, tenant_id, location_id, option_id)


def update_option(
    session: Session,
    tenant_id: uuid.UUID,
    location_id: uuid.UUID,
    option_id: uuid.UUID,
    changes: dict[str, Any],
) -> ModifierOptionModel:
    row = get_option(session, tenant_id, location_id, option_id)
    if changes.get("name") is not None:
        _assert_name_free(
            session,
            ModifierOptionModel,
            changes["name"],
            ModifierOptionModel.group_id == row.group_id,
            exclude_id=row.id,
        )
    if changes.get("price_delta_minor") is not None:
        row.price_delta_minor = validate_price(changes["price_delta_minor"], "price_delta_minor")
    for key in ("name", "sort"):
        if changes.get(key) is not None:
            setattr(row, key, changes[key])
    session.flush()
    return row


def delete_option(
    session: Session, tenant_id: uuid.UUID, location_id: uuid.UUID, option_id: uuid.UUID
) -> None:
    session.delete(get_option(session, tenant_id, location_id, option_id))
    session.flush()


# ---------------------------------------------------------------- availability overlay
def availability_map(
    session: Session, location_id: uuid.UUID, kind: TargetKind, ids: Iterable[uuid.UUID]
) -> dict[uuid.UUID, bool]:
    """Only rows that exist; callers treat missing ids as available."""
    id_list = list(ids)
    if not id_list:
        return {}
    rows = session.execute(
        select(AvailabilityModel.target_id, AvailabilityModel.is_available).where(
            AvailabilityModel.location_id == location_id,
            AvailabilityModel.target_kind == kind,
            AvailabilityModel.target_id.in_(id_list),
        )
    ).all()
    return {r[0]: r[1] for r in rows}


def set_availability(
    session: Session,
    tenant_id: uuid.UUID,
    location_id: uuid.UUID,
    kind: TargetKind,
    target_id: uuid.UUID,
    is_available: bool,
    actor: Actor,
) -> AvailabilityModel:
    """86 / un-86 an item or option. Applies immediately; no republish needed.

    The target must exist in the draft or in the currently published version (a draft
    deletion must not prevent the kitchen from 86'ing what customers can still order).
    """
    obj: ItemModel | ModifierOptionModel | None = (
        session.get(ItemModel, target_id) if kind == "item" else session.get(ModifierOptionModel, target_id)
    )
    exists = obj is not None and obj.tenant_id == tenant_id and obj.location_id == location_id
    if not exists:
        doc = current_snapshot(session, tenant_id, location_id)
        published_ids = (
            (set(doc[1].item_index()) if kind == "item" else doc[1].option_ids()) if doc else set()
        )
        if target_id not in published_ids:
            raise NotFound(f"Menu {kind} not found")
    row = session.execute(
        select(AvailabilityModel)
        .where(
            AvailabilityModel.location_id == location_id,
            AvailabilityModel.target_kind == kind,
            AvailabilityModel.target_id == target_id,
        )
        .with_for_update()
    ).scalar_one_or_none()
    previous = True if row is None else row.is_available
    if row is None:
        row = AvailabilityModel(
            tenant_id=tenant_id,
            location_id=location_id,
            target_kind=kind,
            target_id=target_id,
            is_available=is_available,
            updated_by=_actor_ref(actor),
            updated_at=utcnow(),
        )
        session.add(row)
    elif row.is_available != is_available:
        row.is_available = is_available
        row.updated_by = _actor_ref(actor)
        row.updated_at = utcnow()
    if previous != is_available:
        record_audit(
            session,
            tenant_id=tenant_id,
            location_id=location_id,
            actor=actor,
            action="menu.availability_changed",
            resource_type=f"menu_{kind}",
            resource_id=target_id,
            details={"is_available": is_available},
        )
    session.flush()
    return row


# ---------------------------------------------------------------- publication
@dataclass(frozen=True)
class DraftMenu:
    categories: list[CategoryModel]
    items: list[ItemModel]
    groups: list[ModifierGroupModel]
    options: dict[uuid.UUID, list[ModifierOptionModel]]
    item_groups: dict[uuid.UUID, list[uuid.UUID]]


def load_draft(session: Session, tenant_id: uuid.UUID, location_id: uuid.UUID) -> DraftMenu:
    items = list_items(session, tenant_id, location_id)
    groups = list_groups(session, tenant_id, location_id)
    return DraftMenu(
        categories=list_categories(session, tenant_id, location_id),
        items=items,
        groups=groups,
        options=options_by_group(session, [g.id for g in groups]),
        item_groups=item_group_ids(session, [i.id for i in items]),
    )


def build_snapshot(draft: DraftMenu, currency: str) -> tuple[MenuSnapshotDoc, list[dict[str, object]]]:
    """Pure: draft rows -> immutable snapshot + list of problems preventing publication.

    Only active categories and active items are published.
    """
    groups = {g.id: g for g in draft.groups}
    snap_groups: dict[uuid.UUID, SnapshotGroup] = {}
    problems: list[dict[str, object]] = []
    for g in draft.groups:
        opts = draft.options.get(g.id, [])
        snap_groups[g.id] = SnapshotGroup(
            id=g.id,
            name=g.name,
            min_select=g.min_select,
            max_select=g.max_select,
            options=tuple(
                SnapshotOption(id=o.id, name=o.name, price_delta_minor=o.price_delta_minor, sort=o.sort)
                for o in opts
            ),
        )
    used_groups: set[uuid.UUID] = set()
    categories: list[SnapshotCategory] = []
    for c in draft.categories:
        if not c.is_active:
            continue
        cat_items: list[SnapshotItem] = []
        for i in draft.items:
            if i.category_id != c.id or not i.is_active:
                continue
            gids = [gid for gid in draft.item_groups.get(i.id, []) if gid in groups]
            used_groups.update(gids)
            cat_items.append(
                SnapshotItem(
                    id=i.id,
                    category_id=c.id,
                    name=i.name,
                    description=i.description,
                    price_minor=i.price_minor,
                    tax_category=i.tax_category,
                    image_url=i.image_url,
                    allergens=tuple(i.allergens),
                    allergen_info_verified=i.allergen_info_verified,
                    dietary_labels=tuple(i.dietary_labels),
                    station_ids=tuple(i.station_ids),
                    sort=i.sort,
                    modifier_groups=tuple(snap_groups[gid] for gid in gids),
                )
            )
        if cat_items:
            categories.append(SnapshotCategory(id=c.id, name=c.name, sort=c.sort, items=tuple(cat_items)))
    for gid in sorted(used_groups, key=str):
        g = groups[gid]
        problems += group_publication_problems(
            GroupShape(str(g.id), g.name, g.min_select, g.max_select, len(draft.options.get(gid, [])))
        )
    doc = MenuSnapshotDoc(currency=currency, categories=tuple(categories))
    if doc.item_count == 0:
        problems.append({"problem": "no active items in active categories"})
    return doc, problems


def publish(session: Session, tenant_id: uuid.UUID, location_id: uuid.UUID, actor: Actor) -> MenuVersionModel:
    # serialize concurrent publishes for the same location
    session.execute(text("SELECT pg_advisory_xact_lock(hashtext(:k))"), {"k": f"menu.publish:{location_id}"})
    currency = get_location_settings(session, tenant_id, location_id).data.currency
    doc, problems = build_snapshot(load_draft(session, tenant_id, location_id), currency)
    if problems:
        raise ValidationFailed("Menu cannot be published", code="MENU_NOT_PUBLISHABLE", details=problems)
    last = session.execute(
        select(func.max(MenuVersionModel.number)).where(
            MenuVersionModel.tenant_id == tenant_id, MenuVersionModel.location_id == location_id
        )
    ).scalar_one()
    version = MenuVersionModel(
        tenant_id=tenant_id,
        location_id=location_id,
        number=(last or 0) + 1,
        snapshot=doc.model_dump(mode="json"),
        item_count=doc.item_count,
        published_by=_actor_ref(actor),
        published_at=utcnow(),
    )
    session.add(version)
    session.flush()
    record_audit(
        session,
        tenant_id=tenant_id,
        location_id=location_id,
        actor=actor,
        action="menu.published",
        resource_type="menu_version",
        resource_id=version.id,
        details={"number": version.number, "item_count": version.item_count},
    )
    return version


def list_versions(session: Session, tenant_id: uuid.UUID, location_id: uuid.UUID) -> list[MenuVersionModel]:
    return list(
        session.execute(
            select(MenuVersionModel)
            .where(MenuVersionModel.tenant_id == tenant_id, MenuVersionModel.location_id == location_id)
            .order_by(MenuVersionModel.number.desc())
        ).scalars()
    )


def get_version(
    session: Session, tenant_id: uuid.UUID, location_id: uuid.UUID, version_id: uuid.UUID
) -> MenuVersionModel:
    row = session.get(MenuVersionModel, version_id)
    if row is None or row.tenant_id != tenant_id or row.location_id != location_id:
        raise NotFound("Menu version not found")
    return row


# Snapshots are immutable, so parsed documents can be cached by version id.
_DOC_CACHE: OrderedDict[uuid.UUID, MenuSnapshotDoc] = OrderedDict()
_DOC_CACHE_MAX = 256
_doc_lock = threading.Lock()


def parse_snapshot(version: MenuVersionModel) -> MenuSnapshotDoc:
    with _doc_lock:
        doc = _DOC_CACHE.get(version.id)
        if doc is not None:
            _DOC_CACHE.move_to_end(version.id)
            return doc
    doc = MenuSnapshotDoc.model_validate(version.snapshot)
    with _doc_lock:
        _DOC_CACHE[version.id] = doc
        while len(_DOC_CACHE) > _DOC_CACHE_MAX:
            _DOC_CACHE.popitem(last=False)
    return doc


def current_snapshot(
    session: Session, tenant_id: uuid.UUID, location_id: uuid.UUID
) -> tuple[MenuVersionModel, MenuSnapshotDoc] | None:
    version = session.execute(
        select(MenuVersionModel)
        .where(MenuVersionModel.tenant_id == tenant_id, MenuVersionModel.location_id == location_id)
        .order_by(MenuVersionModel.number.desc())
        .limit(1)
    ).scalar_one_or_none()
    if version is None:
        return None
    return version, parse_snapshot(version)


def require_current_snapshot(
    session: Session, tenant_id: uuid.UUID, location_id: uuid.UUID
) -> tuple[MenuVersionModel, MenuSnapshotDoc]:
    found = current_snapshot(session, tenant_id, location_id)
    if found is None:
        raise NotFound("No menu has been published for this location", code="MENU_NOT_PUBLISHED")
    return found
