"""QA regressions (workstream C): validation edges, duplicate names, URL safety, effective
availability of items with required modifiers, publish/version semantics, allergen facts,
customer read-model scoping and malformed input."""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session
from test_fixtures.plugin import TenantFixture

from modules.menu.public import get_orderable_items
from modules.menu.tests.api.test_menu_api import _customer_items, customer_headers, seed_menu

pytestmark = pytest.mark.integration


def _req(client: TestClient, tenant: TenantFixture, method: str, path: str, body: Any = None) -> Any:
    return client.request(method, tenant.url(path), headers=tenant.admin.headers, json=body)


def _cat(client: TestClient, tenant: TenantFixture, name: str = "Mains") -> str:
    r = _req(client, tenant, "POST", "/menu/categories", {"name": name})
    assert r.status_code == 201, r.text
    return str(r.json()["id"])


# ---------------------------------------------------------------- validation
@pytest.mark.parametrize(
    "price",
    [-1, 10_000_001, 10**30, 1.5, True, "100", None],
)
def test_item_price_out_of_range_or_wrong_type_is_422(
    client: TestClient, tenant: TenantFixture, price: Any
) -> None:
    cat = _cat(client, tenant)
    r = _req(client, tenant, "POST", "/menu/items", {"category_id": cat, "name": "X", "price_minor": price})
    assert r.status_code == 422, r.text
    assert r.json()["error"]["code"] == "VALIDATION_FAILED"


def test_price_bounds_inclusive_and_option_delta(client: TestClient, tenant: TenantFixture) -> None:
    cat = _cat(client, tenant)
    for price in (0, 10_000_000):
        r = _req(
            client,
            tenant,
            "POST",
            "/menu/items",
            {"category_id": cat, "name": f"P{price}", "price_minor": price},
        )
        assert r.status_code == 201
    g = _req(client, tenant, "POST", "/menu/modifier-groups", {"name": "Extras"}).json()
    for delta in (-1, True, 10_000_001):
        r = _req(
            client,
            tenant,
            "POST",
            f"/menu/modifier-groups/{g['id']}/options",
            {"name": "x", "price_delta_minor": delta},
        )
        assert r.status_code == 422, delta


@pytest.mark.parametrize(
    ("min_select", "max_select"),
    [(-1, 1), (0, 0), (2, 1), (0, 51), (51, 51)],
)
def test_invalid_modifier_bounds(
    client: TestClient, tenant: TenantFixture, min_select: int, max_select: int
) -> None:
    r = _req(
        client,
        tenant,
        "POST",
        "/menu/modifier-groups",
        {"name": "G", "min_select": min_select, "max_select": max_select},
    )
    assert r.status_code == 422, r.text


def test_patching_group_bounds_is_validated_against_current_values(
    client: TestClient, tenant: TenantFixture
) -> None:
    g = _req(
        client, tenant, "POST", "/menu/modifier-groups", {"name": "G", "min_select": 1, "max_select": 2}
    ).json()
    r = _req(client, tenant, "PATCH", f"/menu/modifier-groups/{g['id']}", {"min_select": 3})
    assert r.status_code == 422 and r.json()["error"]["code"] == "INVALID_MODIFIER_GROUP"
    r = _req(client, tenant, "PATCH", f"/menu/modifier-groups/{g['id']}", {"max_select": 0})
    assert r.status_code == 422


def test_required_group_without_enough_options_blocks_publication(
    client: TestClient, tenant: TenantFixture
) -> None:
    cat = _cat(client, tenant)
    item = _req(
        client, tenant, "POST", "/menu/items", {"category_id": cat, "name": "Steak", "price_minor": 2500}
    ).json()
    g = _req(
        client,
        tenant,
        "POST",
        "/menu/modifier-groups",
        {"name": "Doneness", "min_select": 2, "max_select": 2},
    ).json()
    _req(client, tenant, "PUT", f"/menu/items/{item['id']}/modifier-groups", {"group_ids": [g["id"]]})
    r = _req(client, tenant, "POST", "/menu/publish")
    assert r.status_code == 422 and r.json()["error"]["code"] == "MENU_NOT_PUBLISHABLE"
    assert r.json()["error"]["details"][0]["problem"] == "group has no options"
    _req(client, tenant, "POST", f"/menu/modifier-groups/{g['id']}/options", {"name": "Rare"})
    r = _req(client, tenant, "POST", "/menu/publish")
    assert r.status_code == 422 and "only 1 options" in r.json()["error"]["details"][0]["problem"]
    _req(client, tenant, "POST", f"/menu/modifier-groups/{g['id']}/options", {"name": "Medium"})
    assert _req(client, tenant, "POST", "/menu/publish").status_code == 201


def test_duplicate_names_are_409(client: TestClient, tenant: TenantFixture) -> None:
    mains = _cat(client, tenant, "Mains")
    r = _req(client, tenant, "POST", "/menu/categories", {"name": "  mains "})
    assert r.status_code == 409 and r.json()["error"]["code"] == "DUPLICATE_NAME"
    drinks = _cat(client, tenant, "Drinks")
    r = _req(client, tenant, "PATCH", f"/menu/categories/{drinks}", {"name": "MAINS"})
    assert r.status_code == 409
    assert _req(client, tenant, "PATCH", f"/menu/categories/{drinks}", {"name": "Drinks"}).status_code == 200

    burger = _req(
        client, tenant, "POST", "/menu/items", {"category_id": mains, "name": "Burger", "price_minor": 1}
    ).json()
    r = _req(
        client, tenant, "POST", "/menu/items", {"category_id": mains, "name": "burger", "price_minor": 2}
    )
    assert r.status_code == 409 and r.json()["error"]["code"] == "DUPLICATE_NAME"
    # the same name in another category is fine; moving it next to its twin is not
    other = _req(
        client, tenant, "POST", "/menu/items", {"category_id": drinks, "name": "Burger", "price_minor": 3}
    ).json()
    r = _req(client, tenant, "PATCH", f"/menu/items/{other['id']}", {"category_id": mains})
    assert r.status_code == 409
    assert (
        _req(
            client, tenant, "PATCH", f"/menu/items/{burger['id']}", {"name": "Burger", "price_minor": 5}
        ).status_code
        == 200
    )

    g = _req(client, tenant, "POST", "/menu/modifier-groups", {"name": "Size"}).json()
    small = _req(client, tenant, "POST", f"/menu/modifier-groups/{g['id']}/options", {"name": "Small"}).json()
    r = _req(client, tenant, "POST", f"/menu/modifier-groups/{g['id']}/options", {"name": "SMALL"})
    assert r.status_code == 409
    big = _req(client, tenant, "POST", f"/menu/modifier-groups/{g['id']}/options", {"name": "Big"}).json()
    assert (
        _req(client, tenant, "PATCH", f"/menu/modifier-options/{big['id']}", {"name": "small"}).status_code
        == 409
    )
    assert (
        _req(
            client, tenant, "PATCH", f"/menu/modifier-options/{small['id']}", {"name": "Small", "sort": 3}
        ).status_code
        == 200
    )
    # groups may share a name (e.g. "Size" for drinks and for pizzas)
    assert _req(client, tenant, "POST", "/menu/modifier-groups", {"name": "Size"}).status_code == 201


@pytest.mark.parametrize(
    "url",
    [
        "javascript:alert(1)",
        "JAVASCRIPT:alert(1)",
        "data:image/png;base64,AAAA",
        "http://example.com/a.png",
        "https://",
        'https://example.com/a.png"onerror="alert(1)',
        "https://example.com/<script>",
        "https://example.com/a b.png",
        "https://trusted.example@evil.example/a.png",
        "https://example.com/\\evil",
        "https://example.com/" + "a" * 1000,
        "//example.com/a.png",
    ],
)
def test_unsafe_image_urls_are_rejected(client: TestClient, tenant: TenantFixture, url: str) -> None:
    cat = _cat(client, tenant)
    r = _req(
        client,
        tenant,
        "POST",
        "/menu/items",
        {"category_id": cat, "name": "X", "price_minor": 1, "image_url": url},
    )
    assert r.status_code == 422, (url, r.text)


@pytest.mark.parametrize(
    "url",
    [
        "https://cdn.example.com/img/burger.png",
        "https://cdn.example.com:8443/i/b%20c.jpg?w=400&h=300#x",
        "https://img.example.com/a_b-c~d.(1).webp",
    ],
)
def test_ordinary_https_image_urls_are_accepted(client: TestClient, tenant: TenantFixture, url: str) -> None:
    cat = _cat(client, tenant)
    r = _req(
        client,
        tenant,
        "POST",
        "/menu/items",
        {"category_id": cat, "name": "X", "price_minor": 1, "image_url": url},
    )
    assert r.status_code == 201 and r.json()["image_url"] == url


@pytest.mark.parametrize(
    ("path", "body"),
    [
        ("/menu/categories", {"name": "Bad\x00name"}),
        ("/menu/modifier-groups", {"name": "\x00"}),
        ("/menu/categories", {"name": "x" * 121}),
        ("/menu/categories", {"name": "ok", "sort": 10**12}),
        ("/menu/categories", {"name": "ok", "unexpected": 1}),
        ("/menu/categories", ["not", "an", "object"]),
    ],
)
def test_malformed_input_is_422_never_500(
    client: TestClient, tenant: TenantFixture, path: str, body: Any
) -> None:
    r = _req(client, tenant, "POST", path, body)
    assert r.status_code == 422, r.text
    assert set(r.json()["error"]) == {"code", "message", "details", "correlation_id"}


def test_item_text_fields_reject_nul(client: TestClient, tenant: TenantFixture) -> None:
    cat = _cat(client, tenant)
    base = {"category_id": cat, "name": "Soup", "price_minor": 500}
    for extra in ({"name": "So\x00up"}, {"description": "hot\x00"}, {"allergens": ["milk", "\x00"]}):
        r = _req(client, tenant, "POST", "/menu/items", {**base, **extra})
        assert r.status_code == 422, (extra, r.text)
    item = _req(client, tenant, "POST", "/menu/items", base).json()
    assert (
        _req(client, tenant, "PATCH", f"/menu/items/{item['id']}", {"description": "\x00"}).status_code == 422
    )


# ---------------------------------------------------------------- availability
def test_item_whose_required_options_are_all_86d_is_unavailable(
    client: TestClient, tenant: TenantFixture, db: Session
) -> None:
    m = seed_menu(client, tenant)  # Burger requires one Size (Regular | Large)
    cust = customer_headers(client, tenant)
    for opt in ("regular", "large"):
        r = _req(
            client,
            tenant,
            "PATCH",
            f"/menu/modifier-options/{m[opt]['id']}/availability",
            {"is_available": False},
        )
        assert r.status_code == 200
    items = _customer_items(client.get("/api/v1/customer/menu", headers=cust).json())
    assert items["Burger"]["is_available"] is False  # cannot be ordered: no Size can be chosen
    assert items["Salad"]["is_available"] is True
    db.rollback()
    burger_id = uuid.UUID(m["burger"]["id"])
    assert (
        get_orderable_items(db, tenant.tenant_id, tenant.location_id, [burger_id])
        .items[burger_id]
        .is_available
        is False
    )

    _req(
        client,
        tenant,
        "PATCH",
        f"/menu/modifier-options/{m['large']['id']}/availability",
        {"is_available": True},
    )
    items = _customer_items(client.get("/api/v1/customer/menu", headers=cust).json())
    assert items["Burger"]["is_available"] is True
    db.rollback()
    assert (
        get_orderable_items(db, tenant.tenant_id, tenant.location_id, [burger_id])
        .items[burger_id]
        .is_available
    )


def test_availability_of_unknown_or_other_tenant_targets_is_404(
    client: TestClient, tenant: TenantFixture, other_tenant: TenantFixture
) -> None:
    m = seed_menu(client, tenant)
    oh = other_tenant.admin.headers
    for path in (
        f"/menu/items/{m['burger']['id']}/availability",
        f"/menu/modifier-options/{m['large']['id']}/availability",
    ):
        r = client.patch(other_tenant.url(path), headers=oh, json={"is_available": False})
        assert r.status_code == 404
        r = client.patch(
            tenant.url(
                path.replace(m["burger"]["id"], str(uuid.uuid4())).replace(
                    m["large"]["id"], str(uuid.uuid4())
                )
            ),
            headers=tenant.admin.headers,
            json={"is_available": False},
        )
        assert r.status_code == 404
    items = _customer_items(
        client.get("/api/v1/customer/menu", headers=customer_headers(client, tenant)).json()
    )
    assert items["Burger"]["is_available"] is True


# ---------------------------------------------------------------- publish / versions
def test_editing_after_publish_never_changes_the_published_version(
    client: TestClient, tenant: TenantFixture, db: Session
) -> None:
    m = seed_menu(client, tenant)
    cust = customer_headers(client, tenant)
    v1 = m["version"]
    before = _req(client, tenant, "GET", f"/menu/versions/{v1['id']}").json()["snapshot"]
    _req(
        client,
        tenant,
        "PATCH",
        f"/menu/items/{m['burger']['id']}",
        {"price_minor": 9999, "name": "Mega Burger", "allergens": []},
    )
    _req(client, tenant, "PATCH", f"/menu/modifier-options/{m['large']['id']}", {"price_delta_minor": 5000})
    _req(client, tenant, "PATCH", f"/menu/categories/{m['category']['id']}", {"is_active": False})
    assert _req(client, tenant, "GET", f"/menu/versions/{v1['id']}").json()["snapshot"] == before
    items = _customer_items(client.get("/api/v1/customer/menu", headers=cust).json())
    assert items["Burger"]["price_minor"] == 1250 and items["Burger"]["allergens"] == ["gluten", "milk"]
    db.rollback()
    burger = get_orderable_items(db, tenant.tenant_id, tenant.location_id, [uuid.UUID(m["burger"]["id"])])
    assert (
        burger.menu_version_id == uuid.UUID(v1["id"])
        and burger.items[uuid.UUID(m["burger"]["id"])].price_minor == 1250
    )

    # the inactive category is not publishable on its own -> nothing to publish
    r = _req(client, tenant, "POST", "/menu/publish")
    assert r.status_code == 422 and r.json()["error"]["code"] == "MENU_NOT_PUBLISHABLE"
    _req(client, tenant, "PATCH", f"/menu/categories/{m['category']['id']}", {"is_active": True})
    v2 = _req(client, tenant, "POST", "/menu/publish").json()
    assert v2["number"] == v1["number"] + 1 and v2["is_current"]
    items = _customer_items(client.get("/api/v1/customer/menu", headers=cust).json())
    assert "Burger" not in items and items["Mega Burger"]["price_minor"] == 9999
    versions = _req(client, tenant, "GET", "/menu/versions").json()
    assert [(v["number"], v["is_current"]) for v in versions] == [(2, True), (1, False)]


def test_customer_menu_hides_inactive_and_other_location_data(
    client: TestClient, tenant: TenantFixture, other_tenant: TenantFixture
) -> None:
    seed_menu(client, tenant)
    cat = _cat(client, tenant, "Secret")
    _req(
        client,
        tenant,
        "POST",
        "/menu/items",
        {"category_id": cat, "name": "Hidden", "price_minor": 1, "is_active": False},
    )
    _req(client, tenant, "POST", "/menu/items", {"category_id": cat, "name": "Draft only", "price_minor": 1})
    # published before these were added; other tenant publishes its own menu too
    seed_menu(client, other_tenant)
    _req(
        client,
        other_tenant,
        "POST",
        "/menu/items",
        {"category_id": _cat(client, other_tenant, "Theirs"), "name": "Theirs", "price_minor": 1},
    )
    _req(client, other_tenant, "POST", "/menu/publish")
    names = set(
        _customer_items(client.get("/api/v1/customer/menu", headers=customer_headers(client, tenant)).json())
    )
    assert names == {"Burger", "Salad"}
    _req(client, tenant, "POST", "/menu/publish")
    names = set(
        _customer_items(client.get("/api/v1/customer/menu", headers=customer_headers(client, tenant)).json())
    )
    assert names == {"Burger", "Salad", "Draft only"}  # inactive item never published


def test_customer_menu_never_exposes_staff_only_fields(client: TestClient, tenant: TenantFixture) -> None:
    seed_menu(client, tenant)
    menu = client.get("/api/v1/customer/menu", headers=customer_headers(client, tenant)).json()
    item = _customer_items(menu)["Burger"]
    for staff_only in ("station_ids", "tax_category", "is_active", "sort"):
        assert staff_only not in item


# ---------------------------------------------------------------- allergens
def test_allergens_are_only_what_staff_set(client: TestClient, tenant: TenantFixture) -> None:
    cat = _cat(client, tenant)
    # a name that "sounds like" allergens never produces allergen facts
    r = _req(
        client,
        tenant,
        "POST",
        "/menu/items",
        {
            "category_id": cat,
            "name": "Peanut Shrimp Milkshake",
            "description": "with wheat and egg",
            "price_minor": 800,
        },
    )
    assert (
        r.status_code == 201 and r.json()["allergens"] == [] and r.json()["allergen_info_verified"] is False
    )
    r = _req(
        client,
        tenant,
        "POST",
        "/menu/items",
        {"category_id": cat, "name": "Nutty", "price_minor": 1, "allergens": ["nuts"]},
    )
    assert r.status_code == 422 and r.json()["error"]["code"] == "INVALID_CODES"
    _req(client, tenant, "POST", "/menu/publish")
    menu = client.get("/api/v1/customer/menu", headers=customer_headers(client, tenant)).json()
    shake = _customer_items(menu)["Peanut Shrimp Milkshake"]
    assert shake["allergens"] == [] and shake["allergen_notice"]  # "ask staff", never "allergen free"
