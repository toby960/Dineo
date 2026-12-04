from __future__ import annotations

import uuid

import pytest
from pydantic import ValidationError

from modules.menu.application.services import DraftMenu, build_snapshot
from modules.menu.domain.rules import (
    ALLERGEN_CODES,
    DIETARY_LABELS,
    MAX_PRICE_MINOR,
    GroupShape,
    group_publication_problems,
    normalize_codes,
    validate_group_bounds,
    validate_price,
)
from modules.menu.domain.snapshot import MenuSnapshotDoc
from modules.menu.infrastructure.models import (
    CategoryModel,
    ItemModel,
    ModifierGroupModel,
    ModifierOptionModel,
)
from shared_kernel.errors import ValidationFailed

T, L = uuid.uuid4(), uuid.uuid4()


@pytest.mark.parametrize(("mn", "mx"), [(0, 1), (1, 1), (0, 5), (2, 3), (50, 50)])
def test_valid_group_bounds(mn: int, mx: int) -> None:
    validate_group_bounds(mn, mx)


@pytest.mark.parametrize(("mn", "mx"), [(2, 1), (0, 0), (-1, 1), (0, 51), (3, 2)])
def test_invalid_group_bounds(mn: int, mx: int) -> None:
    with pytest.raises(ValidationFailed) as exc:
        validate_group_bounds(mn, mx)
    assert exc.value.code == "INVALID_MODIFIER_GROUP"


def test_price_bounds() -> None:
    assert validate_price(0) == 0
    assert validate_price(MAX_PRICE_MINOR) == MAX_PRICE_MINOR
    for bad in (-1, MAX_PRICE_MINOR + 1):
        with pytest.raises(ValidationFailed):
            validate_price(bad)


def test_allergen_codes_are_explicit_and_never_guessed() -> None:
    assert normalize_codes([" Milk", "eggs", "milk"], ALLERGEN_CODES, "allergens") == ["eggs", "milk"]
    with pytest.raises(ValidationFailed) as exc:
        normalize_codes(["dairy"], ALLERGEN_CODES, "allergens")  # not an enumerated code
    assert exc.value.details[0]["unknown"] == ["dairy"]
    assert normalize_codes(["vegan"], DIETARY_LABELS, "dietary_labels") == ["vegan"]


def test_group_publication_problems() -> None:
    assert group_publication_problems(GroupShape("g", "Size", 1, 1, 2)) == []
    assert group_publication_problems(GroupShape("g", "Size", 0, 1, 0))  # no options
    assert group_publication_problems(GroupShape("g", "Sides", 3, 3, 2))  # unsatisfiable min


def _draft() -> tuple[DraftMenu, ItemModel, ModifierOptionModel]:
    cat = CategoryModel(id=uuid.uuid4(), tenant_id=T, location_id=L, name="Mains", sort=0, is_active=True)
    hidden_cat = CategoryModel(
        id=uuid.uuid4(), tenant_id=T, location_id=L, name="Old", sort=1, is_active=False
    )
    grp = ModifierGroupModel(
        id=uuid.uuid4(), tenant_id=T, location_id=L, name="Size", min_select=1, max_select=1
    )
    opt = ModifierOptionModel(
        id=uuid.uuid4(),
        tenant_id=T,
        location_id=L,
        group_id=grp.id,
        name="Large",
        price_delta_minor=200,
        sort=0,
    )

    def item(name: str, category: CategoryModel, active: bool = True) -> ItemModel:
        return ItemModel(
            id=uuid.uuid4(),
            tenant_id=T,
            location_id=L,
            category_id=category.id,
            name=name,
            description="",
            price_minor=1000,
            tax_category="standard",
            image_url=None,
            allergens=["milk"],
            allergen_info_verified=True,
            dietary_labels=[],
            station_ids=[],
            sort=0,
            is_active=active,
        )

    burger = item("Burger", cat)
    items = [burger, item("Retired", cat, active=False), item("Hidden", hidden_cat)]
    draft = DraftMenu(
        categories=[cat, hidden_cat],
        items=items,
        groups=[grp],
        options={grp.id: [opt]},
        item_groups={burger.id: [grp.id]},
    )
    return draft, burger, opt


def test_build_snapshot_publishes_only_active_items_and_is_immutable() -> None:
    draft, burger, opt = _draft()
    doc, problems = build_snapshot(draft, "USD")
    assert problems == []
    assert doc.item_count == 1
    snap_item = doc.item_index()[burger.id]
    assert snap_item.modifier_groups[0].options[0].price_delta_minor == 200

    # Editing the draft after the snapshot was taken must not change the snapshot.
    burger.price_minor = 9999
    burger.allergens.append("eggs")
    opt.price_delta_minor = 1
    assert doc.item_index()[burger.id].price_minor == 1000
    assert doc.item_index()[burger.id].allergens == ("milk",)
    assert doc.item_index()[burger.id].modifier_groups[0].options[0].price_delta_minor == 200

    # Snapshot objects are frozen.
    with pytest.raises(ValidationError):
        snap_item.price_minor = 1  # type: ignore[misc]

    # JSON round trip (what is stored in menu_versions.snapshot) is lossless.
    assert MenuSnapshotDoc.model_validate(doc.model_dump(mode="json")) == doc


def test_build_snapshot_reports_unpublishable_menu() -> None:
    draft, _, _ = _draft()
    draft.options.clear()  # the attached group now has no options
    _, problems = build_snapshot(draft, "USD")
    assert any("no options" in str(p["problem"]) for p in problems)

    empty = DraftMenu(categories=[], items=[], groups=[], options={}, item_groups={})
    _, problems = build_snapshot(empty, "USD")
    assert problems == [{"problem": "no active items in active categories"}]
