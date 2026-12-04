"""Restaurants security/robustness tests (QA workstream A): permissions, tenant isolation,
If-Match parsing and settings input bounds."""

from __future__ import annotations

from typing import Any

import pytest
from fastapi.testclient import TestClient
from test_fixtures.plugin import TenantFixture

from modules.restaurants.api.routes import parse_if_match
from shared_kernel.errors import ValidationFailed

pytestmark = pytest.mark.integration


def _settings(client: TestClient, tenant: TenantFixture) -> dict[str, Any]:
    r = client.get(tenant.url("/settings"), headers=tenant.admin.headers)
    assert r.status_code == 200
    return r.json()


def test_settings_permission_matrix(client: TestClient, tenant: TenantFixture) -> None:
    body = _settings(client, tenant)["settings"]
    for role in ["kitchen", "server", "cashier", "auditor", "inventory"]:
        u = tenant.staff(role)
        assert client.get(tenant.url("/settings"), headers=u.headers).status_code == 200
        assert client.put(tenant.url("/settings"), headers=u.headers, json=body).status_code == 403, role
        assert client.get("/api/v1/restaurant/profile", headers=u.headers).status_code == 200
        r = client.put("/api/v1/restaurant/profile", headers=u.headers, json={"display_name": "Hacked"})
        assert r.status_code == 403, role
    manager = tenant.staff("manager")
    assert client.put(tenant.url("/settings"), headers=manager.headers, json=body).status_code == 200
    # profile is tenant-wide: a location-scoped manager cannot change it
    r = client.put("/api/v1/restaurant/profile", headers=manager.headers, json={"display_name": "X"})
    assert r.status_code == 403
    assert client.get(tenant.url("/settings")).status_code == 401


def test_settings_and_profile_tenant_isolation(
    client: TestClient, tenant: TenantFixture, other_tenant: TenantFixture
) -> None:
    other_url = f"/api/v1/locations/{other_tenant.location_id}/settings"
    body = _settings(client, tenant)["settings"]
    a = tenant.admin.headers
    assert client.get(other_url, headers=a).status_code == 404
    assert client.put(other_url, headers=a, json={**body, "currency": "EUR"}).status_code == 404
    assert client.get(other_url, headers=other_tenant.admin.headers).json()["settings"]["currency"] == "USD"

    r = client.put("/api/v1/restaurant/profile", headers=a, json={"display_name": "Tenant A Bistro"})
    assert r.status_code == 200
    theirs = client.get("/api/v1/restaurant/profile", headers=other_tenant.admin.headers)
    assert theirs.status_code == 200 and (
        theirs.json() is None or theirs.json()["display_name"] != "Tenant A Bistro"
    )


@pytest.mark.parametrize("value", ["²", "1" * 5000, "abc", "-1", "1.5", "W/x"])
def test_malformed_if_match_is_422_not_500(client: TestClient, tenant: TenantFixture, value: str) -> None:
    body = _settings(client, tenant)["settings"]
    r = client.put(
        tenant.url("/settings"),
        headers={**tenant.admin.headers, "If-Match": value.encode("latin-1")},  # type: ignore[dict-item]
        json=body,
    )
    assert r.status_code == 422, r.text
    assert r.json()["error"]["code"] == "INVALID_IF_MATCH"


def test_if_match_optimistic_concurrency(client: TestClient, tenant: TenantFixture) -> None:
    cur = _settings(client, tenant)
    v = cur["version"]
    first = {**cur["settings"], "locale": "fr-FR"}
    r = client.put(
        tenant.url("/settings"), headers={**tenant.admin.headers, "If-Match": f'"{v}"'}, json=first
    )
    assert r.status_code == 200 and r.json()["version"] == v + 1
    stale = {**cur["settings"], "locale": "de-DE"}
    r = client.put(tenant.url("/settings"), headers={**tenant.admin.headers, "If-Match": str(v)}, json=stale)
    assert r.status_code == 409 and r.json()["error"]["code"] == "VERSION_CONFLICT"


def test_parse_if_match_unit() -> None:
    assert parse_if_match(None) is None
    assert parse_if_match("  ") is None
    assert parse_if_match("7") == 7
    assert parse_if_match('"7"') == 7
    assert parse_if_match('W/"7"') == 7
    for bad in ["²", "٣", "7,8", "*", "1" * 10]:
        with pytest.raises(ValidationFailed):
            parse_if_match(bad)


@pytest.mark.parametrize(
    "patch",
    [
        {"business_hours": {"funday": [["09:00", "17:00"]]}},
        {"business_hours": {"mon": [["9am", "5pm"]]}},
        {"business_hours": {"mon": [["09:00", "10:00"]] * 7}},
        {"tax_rates": [{"category": f"c{i}", "name": "n", "percent": "1"} for i in range(25)] + []},
        {"tax_rates": []},
        {"locale": "<script>"},
        {"timezone": "../../etc/passwd"},
        {"timezone": "x" * 100},
        {"service_charge_percent": "-1"},
        {"tip_options_percent": [10, 15, 20, 25, 30, 35]},
        {"unexpected_field": True},
    ],
)
def test_settings_input_bounds(client: TestClient, tenant: TenantFixture, patch: dict[str, Any]) -> None:
    body = {**_settings(client, tenant)["settings"], **patch}
    r = client.put(tenant.url("/settings"), headers=tenant.admin.headers, json=body)
    assert r.status_code == 422, (patch, r.text)


def test_valid_business_hours_accepted(client: TestClient, tenant: TenantFixture) -> None:
    body = {
        **_settings(client, tenant)["settings"],
        "business_hours": {"mon": [["09:00", "14:30"], ["17:00", "24:00"]], "sun": []},
    }
    r = client.put(tenant.url("/settings"), headers=tenant.admin.headers, json=body)
    assert r.status_code == 200, r.text


def test_profile_contact_email_validated(client: TestClient, tenant: TenantFixture) -> None:
    url = "/api/v1/restaurant/profile"
    bad = client.put(
        url, headers=tenant.admin.headers, json={"display_name": "X", "contact_email": "not an email"}
    )
    assert bad.status_code == 422
    ok = client.put(
        url, headers=tenant.admin.headers, json={"display_name": "X", "contact_email": "hi@bistro.test"}
    )
    assert ok.status_code == 200
    assert (
        client.put(
            url, headers=tenant.admin.headers, json={"display_name": "X", "contact_email": ""}
        ).status_code
        == 200
    )
