"""Menu HTTP API.

Staff:    /api/v1/locations/{location_id}/menu/...   (MENU_READ / MENU_MANAGE)
Customer: /api/v1/customer/menu                     (table session)
"""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Response
from sqlalchemy.orm import Session

from contracts.permissions import Permission
from modules.identity.public import StaffContext, require_location_staff
from modules.menu.api.schemas import (
    AvailabilityIn,
    AvailabilityOut,
    CategoryIn,
    CategoryOut,
    CategoryPatch,
    CustomerCategoryOut,
    CustomerGroupOut,
    CustomerItemOut,
    CustomerMenuOut,
    CustomerOptionOut,
    DraftCategoryOut,
    DraftOut,
    GroupIn,
    GroupOut,
    GroupPatch,
    ItemGroupsIn,
    ItemIn,
    ItemOut,
    ItemPatch,
    OptionIn,
    OptionOut,
    OptionPatch,
    VersionOut,
    VersionSummaryOut,
)
from modules.menu.application import services as svc
from modules.menu.domain.rules import UNVERIFIED_ALLERGEN_NOTICE, effectively_available
from modules.menu.infrastructure.models import (
    CategoryModel,
    ItemModel,
    MenuVersionModel,
    ModifierGroupModel,
    ModifierOptionModel,
)
from modules.tables.public import TableSessionContext, require_table_session
from shared_kernel.db import DbSession
from shared_kernel.errors import Forbidden

router = APIRouter(prefix="/api/v1", tags=["menu"])
_STAFF = "/locations/{location_id}/menu"

Reader = Annotated[StaffContext, Depends(require_location_staff(Permission.MENU_READ))]
Manager = Annotated[StaffContext, Depends(require_location_staff(Permission.MENU_MANAGE))]
AnyStaff = Annotated[StaffContext, Depends(require_location_staff())]
Customer = Annotated[TableSessionContext, Depends(require_table_session())]


def _require_availability_permission(ctx: StaffContext) -> None:
    if not (ctx.has(Permission.MENU_MANAGE) or ctx.has(Permission.KITCHEN_OPERATE)):
        raise Forbidden(
            "Missing permission",
            details=[{"missing_any_of": [str(Permission.MENU_MANAGE), str(Permission.KITCHEN_OPERATE)]}],
        )


# ---------------------------------------------------------------- mappers
def _category_out(c: CategoryModel) -> CategoryOut:
    return CategoryOut(id=c.id, name=c.name, sort=c.sort, is_active=c.is_active)


def _items_out(db: Session, location_id: uuid.UUID, items: list[ItemModel]) -> list[ItemOut]:
    ids = [i.id for i in items]
    avail = svc.availability_map(db, location_id, "item", ids)
    groups = svc.item_group_ids(db, ids)
    return [
        ItemOut(
            id=i.id,
            category_id=i.category_id,
            name=i.name,
            description=i.description,
            price_minor=i.price_minor,
            tax_category=i.tax_category,
            image_url=i.image_url,
            allergens=list(i.allergens),
            allergen_info_verified=i.allergen_info_verified,
            dietary_labels=list(i.dietary_labels),
            station_ids=list(i.station_ids),
            sort=i.sort,
            is_active=i.is_active,
            is_available=avail.get(i.id, True),
            modifier_group_ids=groups.get(i.id, []),
        )
        for i in items
    ]


def _options_out(db: Session, location_id: uuid.UUID, options: list[ModifierOptionModel]) -> list[OptionOut]:
    avail = svc.availability_map(db, location_id, "option", [o.id for o in options])
    return [
        OptionOut(
            id=o.id,
            group_id=o.group_id,
            name=o.name,
            price_delta_minor=o.price_delta_minor,
            sort=o.sort,
            is_available=avail.get(o.id, True),
        )
        for o in options
    ]


def _groups_out(db: Session, location_id: uuid.UUID, groups: list[ModifierGroupModel]) -> list[GroupOut]:
    options = svc.options_by_group(db, [g.id for g in groups])
    return [
        GroupOut(
            id=g.id,
            name=g.name,
            min_select=g.min_select,
            max_select=g.max_select,
            options=_options_out(db, location_id, options.get(g.id, [])),
        )
        for g in groups
    ]


def _version_summary(v: MenuVersionModel, current_id: uuid.UUID | None) -> VersionSummaryOut:
    return VersionSummaryOut(
        id=v.id,
        number=v.number,
        item_count=v.item_count,
        published_by=v.published_by,
        published_at=v.published_at,
        is_current=v.id == current_id,
    )


# ---------------------------------------------------------------- categories
@router.get(_STAFF + "/categories", response_model=list[CategoryOut])
def list_categories(location_id: uuid.UUID, ctx: Reader, db: DbSession) -> list[CategoryOut]:
    return [_category_out(c) for c in svc.list_categories(db, ctx.tenant_id, ctx.location_id)]


@router.post(_STAFF + "/categories", response_model=CategoryOut, status_code=201)
def create_category(location_id: uuid.UUID, body: CategoryIn, ctx: Manager, db: DbSession) -> CategoryOut:
    return _category_out(svc.create_category(db, ctx.tenant_id, ctx.location_id, **body.model_dump()))


@router.patch(_STAFF + "/categories/{category_id}", response_model=CategoryOut)
def update_category(
    location_id: uuid.UUID, category_id: uuid.UUID, body: CategoryPatch, ctx: Manager, db: DbSession
) -> CategoryOut:
    changes = body.model_dump(exclude_unset=True)
    return _category_out(svc.update_category(db, ctx.tenant_id, ctx.location_id, category_id, changes))


@router.delete(_STAFF + "/categories/{category_id}", status_code=204)
def delete_category(location_id: uuid.UUID, category_id: uuid.UUID, ctx: Manager, db: DbSession) -> Response:
    svc.delete_category(db, ctx.tenant_id, ctx.location_id, category_id)
    return Response(status_code=204)


# ---------------------------------------------------------------- items
@router.get(_STAFF + "/items", response_model=list[ItemOut])
def list_items(
    location_id: uuid.UUID, ctx: Reader, db: DbSession, category_id: uuid.UUID | None = None
) -> list[ItemOut]:
    return _items_out(db, ctx.location_id, svc.list_items(db, ctx.tenant_id, ctx.location_id, category_id))


@router.get(_STAFF + "/items/{item_id}", response_model=ItemOut)
def get_item(location_id: uuid.UUID, item_id: uuid.UUID, ctx: Reader, db: DbSession) -> ItemOut:
    return _items_out(db, ctx.location_id, [svc.get_item(db, ctx.tenant_id, ctx.location_id, item_id)])[0]


@router.post(_STAFF + "/items", response_model=ItemOut, status_code=201)
def create_item(location_id: uuid.UUID, body: ItemIn, ctx: Manager, db: DbSession) -> ItemOut:
    item = svc.create_item(db, ctx.tenant_id, ctx.location_id, body.model_dump())
    return _items_out(db, ctx.location_id, [item])[0]


@router.patch(_STAFF + "/items/{item_id}", response_model=ItemOut)
def update_item(
    location_id: uuid.UUID, item_id: uuid.UUID, body: ItemPatch, ctx: Manager, db: DbSession
) -> ItemOut:
    changes = body.model_dump(exclude_unset=True)
    item = svc.update_item(db, ctx.tenant_id, ctx.location_id, item_id, changes, ctx.principal.actor)
    return _items_out(db, ctx.location_id, [item])[0]


@router.delete(_STAFF + "/items/{item_id}", status_code=204)
def delete_item(location_id: uuid.UUID, item_id: uuid.UUID, ctx: Manager, db: DbSession) -> Response:
    svc.delete_item(db, ctx.tenant_id, ctx.location_id, item_id)
    return Response(status_code=204)


@router.put(_STAFF + "/items/{item_id}/modifier-groups", response_model=ItemOut)
def set_item_groups(
    location_id: uuid.UUID, item_id: uuid.UUID, body: ItemGroupsIn, ctx: Manager, db: DbSession
) -> ItemOut:
    item = svc.set_item_groups(db, ctx.tenant_id, ctx.location_id, item_id, body.group_ids)
    return _items_out(db, ctx.location_id, [item])[0]


@router.patch(_STAFF + "/items/{item_id}/availability", response_model=AvailabilityOut)
def set_item_availability(
    location_id: uuid.UUID, item_id: uuid.UUID, body: AvailabilityIn, ctx: AnyStaff, db: DbSession
) -> AvailabilityOut:
    _require_availability_permission(ctx)
    row = svc.set_availability(
        db, ctx.tenant_id, ctx.location_id, "item", item_id, body.is_available, ctx.principal.actor
    )
    return AvailabilityOut(
        target_kind=row.target_kind,
        target_id=row.target_id,
        is_available=row.is_available,
        updated_at=row.updated_at,
    )


# ---------------------------------------------------------------- modifier groups & options
@router.get(_STAFF + "/modifier-groups", response_model=list[GroupOut])
def list_groups(location_id: uuid.UUID, ctx: Reader, db: DbSession) -> list[GroupOut]:
    return _groups_out(db, ctx.location_id, svc.list_groups(db, ctx.tenant_id, ctx.location_id))


@router.get(_STAFF + "/modifier-groups/{group_id}", response_model=GroupOut)
def get_group(location_id: uuid.UUID, group_id: uuid.UUID, ctx: Reader, db: DbSession) -> GroupOut:
    return _groups_out(db, ctx.location_id, [svc.get_group(db, ctx.tenant_id, ctx.location_id, group_id)])[0]


@router.post(_STAFF + "/modifier-groups", response_model=GroupOut, status_code=201)
def create_group(location_id: uuid.UUID, body: GroupIn, ctx: Manager, db: DbSession) -> GroupOut:
    group = svc.create_group(db, ctx.tenant_id, ctx.location_id, **body.model_dump())
    return _groups_out(db, ctx.location_id, [group])[0]


@router.patch(_STAFF + "/modifier-groups/{group_id}", response_model=GroupOut)
def update_group(
    location_id: uuid.UUID, group_id: uuid.UUID, body: GroupPatch, ctx: Manager, db: DbSession
) -> GroupOut:
    changes = body.model_dump(exclude_unset=True)
    group = svc.update_group(db, ctx.tenant_id, ctx.location_id, group_id, changes)
    return _groups_out(db, ctx.location_id, [group])[0]


@router.delete(_STAFF + "/modifier-groups/{group_id}", status_code=204)
def delete_group(location_id: uuid.UUID, group_id: uuid.UUID, ctx: Manager, db: DbSession) -> Response:
    svc.delete_group(db, ctx.tenant_id, ctx.location_id, group_id)
    return Response(status_code=204)


@router.post(_STAFF + "/modifier-groups/{group_id}/options", response_model=OptionOut, status_code=201)
def create_option(
    location_id: uuid.UUID, group_id: uuid.UUID, body: OptionIn, ctx: Manager, db: DbSession
) -> OptionOut:
    opt = svc.create_option(db, ctx.tenant_id, ctx.location_id, group_id, **body.model_dump())
    return _options_out(db, ctx.location_id, [opt])[0]


@router.patch(_STAFF + "/modifier-options/{option_id}", response_model=OptionOut)
def update_option(
    location_id: uuid.UUID, option_id: uuid.UUID, body: OptionPatch, ctx: Manager, db: DbSession
) -> OptionOut:
    changes = body.model_dump(exclude_unset=True)
    opt = svc.update_option(db, ctx.tenant_id, ctx.location_id, option_id, changes)
    return _options_out(db, ctx.location_id, [opt])[0]


@router.delete(_STAFF + "/modifier-options/{option_id}", status_code=204)
def delete_option(location_id: uuid.UUID, option_id: uuid.UUID, ctx: Manager, db: DbSession) -> Response:
    svc.delete_option(db, ctx.tenant_id, ctx.location_id, option_id)
    return Response(status_code=204)


@router.patch(_STAFF + "/modifier-options/{option_id}/availability", response_model=AvailabilityOut)
def set_option_availability(
    location_id: uuid.UUID, option_id: uuid.UUID, body: AvailabilityIn, ctx: AnyStaff, db: DbSession
) -> AvailabilityOut:
    _require_availability_permission(ctx)
    row = svc.set_availability(
        db, ctx.tenant_id, ctx.location_id, "option", option_id, body.is_available, ctx.principal.actor
    )
    return AvailabilityOut(
        target_kind=row.target_kind,
        target_id=row.target_id,
        is_available=row.is_available,
        updated_at=row.updated_at,
    )


# ---------------------------------------------------------------- draft, publish, versions
@router.get(_STAFF + "/draft", response_model=DraftOut)
def get_draft(location_id: uuid.UUID, ctx: Reader, db: DbSession) -> DraftOut:
    draft = svc.load_draft(db, ctx.tenant_id, ctx.location_id)
    items = _items_out(db, ctx.location_id, draft.items)
    current = svc.current_snapshot(db, ctx.tenant_id, ctx.location_id)
    return DraftOut(
        categories=[
            DraftCategoryOut(
                **_category_out(c).model_dump(), items=[i for i in items if i.category_id == c.id]
            )
            for c in draft.categories
        ],
        modifier_groups=_groups_out(db, ctx.location_id, draft.groups),
        current_version_number=current[0].number if current else None,
    )


@router.post(_STAFF + "/publish", response_model=VersionSummaryOut, status_code=201)
def publish(location_id: uuid.UUID, ctx: Manager, db: DbSession) -> VersionSummaryOut:
    version = svc.publish(db, ctx.tenant_id, ctx.location_id, ctx.principal.actor)
    return _version_summary(version, version.id)


@router.get(_STAFF + "/versions", response_model=list[VersionSummaryOut])
def list_versions(location_id: uuid.UUID, ctx: Reader, db: DbSession) -> list[VersionSummaryOut]:
    versions = svc.list_versions(db, ctx.tenant_id, ctx.location_id)
    current_id = versions[0].id if versions else None
    return [_version_summary(v, current_id) for v in versions]


@router.get(_STAFF + "/versions/{version_id}", response_model=VersionOut)
def get_version(location_id: uuid.UUID, version_id: uuid.UUID, ctx: Reader, db: DbSession) -> VersionOut:
    v = svc.get_version(db, ctx.tenant_id, ctx.location_id, version_id)
    current = svc.current_snapshot(db, ctx.tenant_id, ctx.location_id)
    summary = _version_summary(v, current[0].id if current else None)
    return VersionOut(**summary.model_dump(), snapshot=v.snapshot)


# ---------------------------------------------------------------- customer
@router.get("/customer/menu", response_model=CustomerMenuOut, tags=["customer"])
def customer_menu(table: Customer, db: DbSession) -> CustomerMenuOut:
    """Published menu with live availability. Unavailable items are flagged, not hidden,
    so a guest understands why something they saw earlier cannot be ordered."""
    version, doc = svc.require_current_snapshot(db, table.tenant_id, table.location_id)
    items = [i for c in doc.categories for i in c.items]
    item_avail = svc.availability_map(db, table.location_id, "item", [i.id for i in items])
    opt_avail = svc.availability_map(
        db, table.location_id, "option", [o.id for i in items for g in i.modifier_groups for o in g.options]
    )
    categories = [
        CustomerCategoryOut(
            id=c.id,
            name=c.name,
            items=[
                CustomerItemOut(
                    id=i.id,
                    name=i.name,
                    description=i.description,
                    price_minor=i.price_minor,
                    image_url=i.image_url,
                    allergens=list(i.allergens),
                    allergen_info_verified=i.allergen_info_verified,
                    allergen_notice=None if i.allergen_info_verified else UNVERIFIED_ALLERGEN_NOTICE,
                    dietary_labels=list(i.dietary_labels),
                    is_available=effectively_available(
                        item_avail.get(i.id, True),
                        [
                            (g.min_select, [opt_avail.get(o.id, True) for o in g.options])
                            for g in i.modifier_groups
                        ],
                    ),
                    modifier_groups=[
                        CustomerGroupOut(
                            id=g.id,
                            name=g.name,
                            min_select=g.min_select,
                            max_select=g.max_select,
                            options=[
                                CustomerOptionOut(
                                    id=o.id,
                                    name=o.name,
                                    price_delta_minor=o.price_delta_minor,
                                    is_available=opt_avail.get(o.id, True),
                                )
                                for o in g.options
                            ],
                        )
                        for g in i.modifier_groups
                    ],
                )
                for i in sorted(c.items, key=lambda x: (x.sort, x.name))
            ],
        )
        for c in sorted(doc.categories, key=lambda x: (x.sort, x.name))
    ]
    return CustomerMenuOut(
        menu_version_id=version.id,
        version_number=version.number,
        currency=doc.currency,
        categories=categories,
    )
