import pytest
from fastapi.testclient import TestClient
from test_fixtures.plugin import TenantFixture

pytestmark = pytest.mark.integration


def test_settings_roundtrip_versioning_and_permissions(client: TestClient, tenant: TenantFixture) -> None:
    r = client.get(tenant.url("/settings"), headers=tenant.admin.headers)
    assert r.status_code == 200
    s = r.json()
    assert s["version"] == 1 and s["settings"]["timezone"] == "America/New_York"

    new = {
        **s["settings"],
        "service_charge_percent": "12.5",
        "tax_rates": [{"category": "standard", "name": "NY", "percent": "8.875"}],
    }
    r = client.put(tenant.url("/settings"), headers={**tenant.admin.headers, "If-Match": "1"}, json=new)
    assert r.status_code == 200 and r.json()["version"] == 2
    stale = client.put(
        tenant.url("/settings"),
        headers={**tenant.admin.headers, "If-Match": "1"},
        json={**new, "service_charge_percent": "10"},
    )
    assert stale.status_code == 409

    server = tenant.staff("server")
    assert client.get(tenant.url("/settings"), headers=server.headers).status_code == 200
    assert client.put(tenant.url("/settings"), headers=server.headers, json=new).status_code == 403
    bad = client.put(
        tenant.url("/settings"), headers=tenant.admin.headers, json={**new, "timezone": "Nope/Nope"}
    )
    assert bad.status_code == 422


def test_profile(client: TestClient, tenant: TenantFixture) -> None:
    assert client.get("/api/v1/restaurant/profile", headers=tenant.admin.headers).json() is None
    r = client.put(
        "/api/v1/restaurant/profile", headers=tenant.admin.headers, json={"display_name": "Chez Test"}
    )
    assert r.status_code == 200 and r.json()["display_name"] == "Chez Test"
