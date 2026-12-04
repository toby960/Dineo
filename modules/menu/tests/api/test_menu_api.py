from __future__ import annotations

import uuid
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session
from test_fixtures.plugin import TenantFixture

from modules.menu.public import get_orderable_items
from shared_kernel.errors import NotFound

pytestmark = pytest.mark.integration


def _post(client: TestClient, tenant: TenantFixture, path: str, body: dict[str, Any]) -> dict[str, Any]:
    r = client.post(tenant.url(path), headers=tenant.admin.headers, json=body)
    assert r.status_code == 201, r.text
    return dict(r.json())


def seed_menu(client: TestClient, tenant: TenantFixture, publish: bool = True) -> dict[str, Any]:
    cat = _post(client, tenant, "/menu/categories", {"name": "Mains", "sort": 1})
    station = str(uuid.uuid4())
    burger = _post(
        client,
        tenant,
        "/menu/items",
        {
            "category_id": cat["id"],
            "name": "Burger",
            "description": "Beef patty",
            "price_minor": 1250,
            "allergens": ["gluten", "milk"],
            "allergen_info_verified": True,
            "dietary_labels": [],
            "station_ids": [station],
        },
    )
    salad = _post(
        client,
        tenant,
        "/menu/items",
        {"category_id": cat["id"], "name": "Salad", "price_minor": 900, "tax_category": "reduced", "sort": 2},
    )
    size = _post(client, tenant, "/menu/modifier-groups", {"name": "Size", "min_select": 1, "max_select": 1})
    regular = _post(client, tenant, f"/menu/modifier-groups/{size['id']}/options", {"name": "Regular"})
    large = _post(
        client,
        tenant,
        f"/menu/modifier-groups/{size['id']}/options",
        {"name": "Large", "price_delta_minor": 300, "sort": 1},
    )
    r = client.put(
        tenant.url(f"/menu/items/{burger['id']}/modifier-groups"),
        headers=tenant.admin.headers,
        json={"group_ids": [size["id"]]},
    )
    assert r.status_code == 200 and r.json()["modifier_group_ids"] == [size["id"]]
    out = {
        "category": cat,
        "burger": burger,
        "salad": salad,
        "size": size,
        "regular": regular,
        "large": large,
        "station": station,
    }
    if publish:
        r = client.post(tenant.url("/menu/publish"), headers=tenant.admin.headers)
        assert r.status_code == 201, r.text
        out["version"] = r.json()
    return out


def customer_headers(client: TestClient, tenant: TenantFixture) -> dict[str, str]:
    r = client.post(
        tenant.url("/tables"), headers=tenant.admin.headers, json={"label": f"M{uuid.uuid4().hex[:4]}"}
    )
    assert r.status_code == 201, r.text
    qr = client.get(tenant.url(f"/tables/{r.json()['id']}/qr"), headers=tenant.admin.headers).json()["url"]
    s = client.post(f"/api/v1/tables/qr/{qr.rsplit('/t/', 1)[1]}/sessions")
    client.cookies.clear()
    assert s.status_code == 201, s.text
    return {"X-Table-Session": s.json()["token"]}


def _customer_items(menu: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {i["name"]: i for c in menu["categories"] for i in c["items"]}


# ---------------------------------------------------------------- staff CRUD
def test_auth_permissions_and_tenant_isolation(
    client: TestClient, tenant: TenantFixture, other_tenant: TenantFixture
) -> None:
    m = seed_menu(client, tenant, publish=False)
    assert client.get(tenant.url("/menu/items")).status_code == 401
    assert client.post(tenant.url("/menu/categories"), json={"name": "X"}).status_code == 401

    server = tenant.staff("server")  # MENU_READ only
    assert client.get(tenant.url("/menu/items"), headers=server.headers).status_code == 200
    assert client.get(tenant.url("/menu/draft"), headers=server.headers).status_code == 200
    for method, path, body in [
        ("post", "/menu/categories", {"name": "X"}),
        ("post", "/menu/items", {"category_id": m["category"]["id"], "name": "X", "price_minor": 1}),
        ("patch", f"/menu/items/{m['burger']['id']}", {"price_minor": 1}),
        ("delete", f"/menu/items/{m['burger']['id']}", None),
        ("post", "/menu/modifier-groups", {"name": "X"}),
        ("post", "/menu/publish", None),
    ]:
        r = client.request(method, tenant.url(path), headers=server.headers, json=body)
        assert r.status_code == 403, (method, path)

    oh = other_tenant.admin.headers
    assert client.get(tenant.url("/menu/items"), headers=oh).status_code == 404
    for path in (
        f"/menu/items/{m['burger']['id']}",
        f"/menu/modifier-groups/{m['size']['id']}",
    ):
        assert client.get(other_tenant.url(path), headers=oh).status_code == 404
    r = client.patch(
        other_tenant.url(f"/menu/items/{m['burger']['id']}"), headers=oh, json={"price_minor": 1}
    )
    assert r.status_code == 404
    r = client.patch(
        other_tenant.url(f"/menu/items/{m['burger']['id']}/availability"),
        headers=oh,
        json={"is_available": False},
    )
    assert r.status_code == 404
    # other tenant cannot file an item under our category
    r = client.post(
        other_tenant.url("/menu/items"),
        headers=oh,
        json={"category_id": m["category"]["id"], "name": "X", "price_minor": 1},
    )
    assert r.status_code == 404
    assert client.get(other_tenant.url("/menu/items"), headers=oh).json() == []


def test_validation_and_missing_resources(client: TestClient, tenant: TenantFixture) -> None:
    m = seed_menu(client, tenant, publish=False)
    h = tenant.admin.headers
    cat_id = m["category"]["id"]
    for bad in (
        {"category_id": cat_id, "name": "X", "price_minor": -1},
        {"category_id": cat_id, "name": "", "price_minor": 1},
        {"category_id": cat_id, "name": "X"},
        {"category_id": cat_id, "name": "X", "price_minor": 1, "unknown": True},
        {"category_id": cat_id, "name": "X", "price_minor": 1, "image_url": "http://insecure.example/x.png"},
        {"category_id": cat_id, "name": "X", "price_minor": 1, "tax_category": "Not Valid"},
        {"category_id": "not-a-uuid", "name": "X", "price_minor": 1},
    ):
        assert client.post(tenant.url("/menu/items"), headers=h, json=bad).status_code == 422, bad
    r = client.post(
        tenant.url("/menu/items"),
        headers=h,
        json={"category_id": cat_id, "name": "X", "price_minor": 1, "allergens": ["dairy"]},
    )
    assert r.status_code == 422 and r.json()["error"]["code"] == "INVALID_CODES"

    r = client.post(
        tenant.url("/menu/modifier-groups"), headers=h, json={"name": "G", "min_select": 3, "max_select": 2}
    )
    assert r.status_code == 422 and r.json()["error"]["code"] == "INVALID_MODIFIER_GROUP"
    r = client.post(tenant.url("/menu/modifier-groups"), headers=h, json={"name": "G", "max_select": 0})
    assert r.status_code == 422
    r = client.patch(
        tenant.url(f"/menu/modifier-groups/{m['size']['id']}"), headers=h, json={"min_select": 2}
    )
    assert r.status_code == 422 and r.json()["error"]["code"] == "INVALID_MODIFIER_GROUP"
    r = client.post(
        tenant.url(f"/menu/modifier-groups/{m['size']['id']}/options"),
        headers=h,
        json={"name": "X", "price_delta_minor": -5},
    )
    assert r.status_code == 422
    dup = client.put(
        tenant.url(f"/menu/items/{m['burger']['id']}/modifier-groups"),
        headers=h,
        json={"group_ids": [m["size"]["id"], m["size"]["id"]]},
    )
    assert dup.status_code == 422

    missing = uuid.uuid4()
    for method, path, body in [
        ("get", f"/menu/items/{missing}", None),
        ("patch", f"/menu/items/{missing}", {"name": "Y"}),
        ("delete", f"/menu/items/{missing}", None),
        ("patch", f"/menu/categories/{missing}", {"name": "Y"}),
        ("delete", f"/menu/categories/{missing}", None),
        ("get", f"/menu/modifier-groups/{missing}", None),
        ("post", f"/menu/modifier-groups/{missing}/options", {"name": "Y"}),
        ("patch", f"/menu/modifier-options/{missing}", {"name": "Y"}),
        ("delete", f"/menu/modifier-options/{missing}", None),
        ("put", f"/menu/items/{m['burger']['id']}/modifier-groups", {"group_ids": [str(missing)]}),
        ("patch", f"/menu/items/{missing}/availability", {"is_available": False}),
        ("patch", f"/menu/modifier-options/{missing}/availability", {"is_available": False}),
        ("get", f"/menu/versions/{missing}", None),
        ("post", "/menu/items", {"category_id": str(missing), "name": "X", "price_minor": 1}),
    ]:
        r = client.request(method, tenant.url(path), headers=h, json=body)
        assert r.status_code == 404, (method, path, r.text)


def test_draft_crud_happy_path(client: TestClient, tenant: TenantFixture) -> None:
    m = seed_menu(client, tenant, publish=False)
    h = tenant.admin.headers
    burger = m["burger"]
    assert burger["allergens"] == ["gluten", "milk"] and burger["is_available"] is True
    assert burger["station_ids"] == [m["station"]] and burger["tax_category"] == "standard"

    r = client.patch(
        tenant.url(f"/menu/items/{burger['id']}"),
        headers=h,
        json={"price_minor": 1300, "image_url": "https://cdn.example/b.png", "allergens": []},
    )
    assert r.status_code == 200
    assert r.json()["price_minor"] == 1300 and r.json()["allergens"] == [] and r.json()["name"] == "Burger"
    r = client.patch(tenant.url(f"/menu/items/{burger['id']}"), headers=h, json={"image_url": None})
    assert r.json()["image_url"] is None
    assert (
        client.patch(tenant.url(f"/menu/items/{burger['id']}"), headers=h, json={"name": None}).status_code
        == 422
    )

    r = client.patch(
        tenant.url(f"/menu/categories/{m['category']['id']}"), headers=h, json={"name": "Big plates"}
    )
    assert r.status_code == 200 and r.json()["name"] == "Big plates"
    r = client.delete(tenant.url(f"/menu/categories/{m['category']['id']}"), headers=h)
    assert r.status_code == 409 and r.json()["error"]["code"] == "CATEGORY_NOT_EMPTY"

    r = client.patch(
        tenant.url(f"/menu/modifier-options/{m['large']['id']}"), headers=h, json={"price_delta_minor": 350}
    )
    assert r.status_code == 200 and r.json()["price_delta_minor"] == 350
    r = client.patch(
        tenant.url(f"/menu/modifier-groups/{m['size']['id']}"), headers=h, json={"max_select": 2}
    )
    assert r.status_code == 200 and r.json()["max_select"] == 2 and len(r.json()["options"]) == 2

    draft = client.get(tenant.url("/menu/draft"), headers=h).json()
    assert draft["current_version_number"] is None
    assert [i["name"] for i in draft["categories"][0]["items"]] == ["Burger", "Salad"]
    assert draft["modifier_groups"][0]["id"] == m["size"]["id"]

    assert (
        client.delete(tenant.url(f"/menu/modifier-options/{m['regular']['id']}"), headers=h).status_code
        == 204
    )
    assert client.delete(tenant.url(f"/menu/modifier-groups/{m['size']['id']}"), headers=h).status_code == 204
    assert client.get(tenant.url(f"/menu/items/{burger['id']}"), headers=h).json()["modifier_group_ids"] == []
    assert client.delete(tenant.url(f"/menu/items/{burger['id']}"), headers=h).status_code == 204
    assert client.delete(tenant.url(f"/menu/items/{m['salad']['id']}"), headers=h).status_code == 204
    assert client.delete(tenant.url(f"/menu/categories/{m['category']['id']}"), headers=h).status_code == 204
    assert client.get(tenant.url("/menu/categories"), headers=h).json() == []


# ---------------------------------------------------------------- publish / versions / customer
def test_publish_snapshot_and_draft_isolation(client: TestClient, tenant: TenantFixture, db: Session) -> None:
    h = tenant.admin.headers
    empty = client.post(tenant.url("/menu/publish"), headers=h)
    assert empty.status_code == 422 and empty.json()["error"]["code"] == "MENU_NOT_PUBLISHABLE"
    cust = customer_headers(client, tenant)
    r = client.get("/api/v1/customer/menu", headers=cust)
    assert r.status_code == 404 and r.json()["error"]["code"] == "MENU_NOT_PUBLISHED"

    m = seed_menu(client, tenant)
    v1 = m["version"]
    assert v1["number"] == 1 and v1["item_count"] == 2 and v1["is_current"] is True

    menu = client.get("/api/v1/customer/menu", headers=cust).json()
    assert menu["menu_version_id"] == v1["id"] and menu["currency"] == "USD"
    items = _customer_items(menu)
    assert items["Burger"]["price_minor"] == 1250
    assert items["Burger"]["allergen_notice"] is None
    assert (
        items["Salad"]["allergen_info_verified"] is False and "ask staff" in items["Salad"]["allergen_notice"]
    )
    assert [o["name"] for o in items["Burger"]["modifier_groups"][0]["options"]] == ["Regular", "Large"]
    assert "station_ids" not in items["Burger"]

    # draft edits are invisible to customers until the next publish
    client.patch(tenant.url(f"/menu/items/{m['burger']['id']}"), headers=h, json={"price_minor": 1500})
    client.patch(tenant.url(f"/menu/items/{m['salad']['id']}"), headers=h, json={"is_active": False})
    _post(
        client,
        tenant,
        "/menu/items",
        {"category_id": m["category"]["id"], "name": "Soup", "price_minor": 700},
    )
    items = _customer_items(client.get("/api/v1/customer/menu", headers=cust).json())
    assert set(items) == {"Burger", "Salad"} and items["Burger"]["price_minor"] == 1250
    db.rollback()
    snap = get_orderable_items(db, tenant.tenant_id, tenant.location_id, [uuid.UUID(m["burger"]["id"])])
    assert (
        snap.menu_version_id == uuid.UUID(v1["id"])
        and snap.items[uuid.UUID(m["burger"]["id"])].price_minor == 1250
    )

    r = client.post(tenant.url("/menu/publish"), headers=h)
    assert r.status_code == 201 and r.json()["number"] == 2
    items = _customer_items(client.get("/api/v1/customer/menu", headers=cust).json())
    assert set(items) == {"Burger", "Soup"} and items["Burger"]["price_minor"] == 1500

    versions = client.get(tenant.url("/menu/versions"), headers=h).json()
    assert [(v["number"], v["is_current"]) for v in versions] == [(2, True), (1, False)]
    old = client.get(tenant.url(f"/menu/versions/{v1['id']}"), headers=h).json()
    old_items = {i["name"]: i for c in old["snapshot"]["categories"] for i in c["items"]}
    assert old_items["Burger"]["price_minor"] == 1250 and "Soup" not in old_items  # immutable
    assert client.get(tenant.url("/menu/draft"), headers=h).json()["current_version_number"] == 2

    # an unsatisfiable modifier group blocks publication
    g = _post(client, tenant, "/menu/modifier-groups", {"name": "Sides", "min_select": 2, "max_select": 2})
    client.put(
        tenant.url(f"/menu/items/{m['burger']['id']}/modifier-groups"),
        headers=h,
        json={"group_ids": [g["id"]]},
    )
    r = client.post(tenant.url("/menu/publish"), headers=h)
    assert r.status_code == 422 and r.json()["error"]["details"][0]["modifier_group_id"] == g["id"]


def test_customer_menu_requires_session_and_is_tenant_scoped(
    client: TestClient, tenant: TenantFixture, other_tenant: TenantFixture
) -> None:
    seed_menu(client, tenant)
    assert client.get("/api/v1/customer/menu").status_code == 401
    assert client.get("/api/v1/customer/menu", headers={"X-Table-Session": "garbage"}).status_code == 401
    other = customer_headers(client, other_tenant)
    r = client.get("/api/v1/customer/menu", headers=other)
    assert r.status_code == 404 and r.json()["error"]["code"] == "MENU_NOT_PUBLISHED"


# ---------------------------------------------------------------- availability overlay & public query
def test_live_availability_without_republish(client: TestClient, tenant: TenantFixture, db: Session) -> None:
    m = seed_menu(client, tenant)
    cust = customer_headers(client, tenant)
    kitchen = tenant.staff("kitchen")
    server = tenant.staff("server")
    url = tenant.url(f"/menu/items/{m['burger']['id']}/availability")
    assert client.patch(url, json={"is_available": False}).status_code == 401
    assert client.patch(url, headers=server.headers, json={"is_available": False}).status_code == 403
    assert client.patch(url, headers=kitchen.headers, json={"is_available": "nope"}).status_code == 422
    r = client.patch(url, headers=kitchen.headers, json={"is_available": False})
    assert r.status_code == 200 and r.json()["is_available"] is False and r.json()["target_kind"] == "item"
    opt_url = tenant.url(f"/menu/modifier-options/{m['large']['id']}/availability")
    assert client.patch(opt_url, headers=kitchen.headers, json={"is_available": False}).status_code == 200

    items = _customer_items(client.get("/api/v1/customer/menu", headers=cust).json())
    assert items["Burger"]["is_available"] is False and items["Salad"]["is_available"] is True
    opts = {o["name"]: o["is_available"] for o in items["Burger"]["modifier_groups"][0]["options"]}
    assert opts == {"Regular": True, "Large": False}
    staff_view = client.get(tenant.url(f"/menu/items/{m['burger']['id']}"), headers=server.headers).json()
    assert staff_view["is_available"] is False

    db.rollback()
    burger_id, salad_id = uuid.UUID(m["burger"]["id"]), uuid.UUID(m["salad"]["id"])
    snap = get_orderable_items(db, tenant.tenant_id, tenant.location_id, [burger_id, salad_id, uuid.uuid4()])
    assert set(snap.items) == {burger_id, salad_id}  # unknown ids are simply absent
    burger = snap.items[burger_id]
    assert burger.is_available is False and burger.currency == "USD"
    assert burger.station_ids == (uuid.UUID(m["station"]),) and burger.tax_category == "standard"
    group = burger.modifier_groups[0]
    assert (group.min_select, group.max_select) == (1, 1)
    assert {o.name: o.is_available for o in group.options} == {"Regular": True, "Large": False}
    assert snap.items[salad_id].tax_category == "reduced" and snap.items[salad_id].station_ids == ()

    # un-86 applies immediately
    client.patch(url, headers=tenant.admin.headers, json={"is_available": True})
    db.rollback()
    assert (
        get_orderable_items(db, tenant.tenant_id, tenant.location_id, [burger_id])
        .items[burger_id]
        .is_available
    )

    # an item deleted from the draft but still published can still be 86'd
    assert (
        client.delete(tenant.url(f"/menu/items/{m['salad']['id']}"), headers=tenant.admin.headers).status_code
        == 204
    )
    r = client.patch(
        tenant.url(f"/menu/items/{m['salad']['id']}/availability"),
        headers=kitchen.headers,
        json={"is_available": False},
    )
    assert r.status_code == 200
    db.rollback()
    assert (
        not get_orderable_items(db, tenant.tenant_id, tenant.location_id, [salad_id])
        .items[salad_id]
        .is_available
    )


def test_get_orderable_items_requires_published_menu_and_is_tenant_scoped(
    client: TestClient, tenant: TenantFixture, other_tenant: TenantFixture, db: Session
) -> None:
    with pytest.raises(NotFound) as exc:
        get_orderable_items(db, tenant.tenant_id, tenant.location_id, [uuid.uuid4()])
    assert exc.value.code == "MENU_NOT_PUBLISHED"
    m = seed_menu(client, tenant)
    db.rollback()
    with pytest.raises(NotFound):
        get_orderable_items(db, other_tenant.tenant_id, tenant.location_id, [uuid.UUID(m["burger"]["id"])])
