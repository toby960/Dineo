"""One browser = one device: repeated or concurrent scans carrying the same device key rejoin
as the same device (QA bug: React dev mode sent the scan twice → "2 devices" / TABLE_OCCUPIED)."""

from __future__ import annotations

import secrets

import pytest
from fastapi.testclient import TestClient
from test_fixtures.plugin import TenantFixture

from modules.tables.tests.support import create_table, get_table, qr_token, scan

pytestmark = pytest.mark.integration


def _key() -> dict[str, str]:
    return {"X-Device-Key": secrets.token_urlsafe(32)}


def _set_shared(client: TestClient, tenant: TenantFixture, shared: bool) -> None:
    settings = client.get(tenant.url("/settings"), headers=tenant.admin.headers).json()["settings"]
    r = client.put(
        tenant.url("/settings"),
        headers=tenant.admin.headers,
        json={**settings, "shared_table_sessions": shared},
    )
    assert r.status_code == 200


def test_same_browser_scanning_twice_is_one_device(client: TestClient, tenant: TenantFixture) -> None:
    table = create_table(client, tenant, "DK1")
    token = qr_token(client, tenant, table["id"])
    me = _key()
    first = scan(client, token, headers=me)
    second = scan(client, token, headers=me)  # no table token yet: like a duplicate in-flight request
    assert first.status_code == 201 and second.status_code == 200
    assert second.json()["table_session_id"] == first.json()["table_session_id"]
    assert get_table(client, tenant, table["id"])["current_session"]["device_count"] == 1
    # a different browser is a second device
    assert scan(client, token, headers=_key()).status_code == 200
    assert get_table(client, tenant, table["id"])["current_session"]["device_count"] == 2


def test_same_browser_never_sees_occupied_when_sessions_are_private(
    client: TestClient, tenant: TenantFixture
) -> None:
    _set_shared(client, tenant, False)
    table = create_table(client, tenant, "DK2")
    token = qr_token(client, tenant, table["id"])
    me = _key()
    assert scan(client, token, headers=me).status_code == 201
    assert scan(client, token, headers=me).status_code == 200
    other = scan(client, token, headers=_key())
    assert other.status_code == 409 and other.json()["error"]["code"] == "TABLE_OCCUPIED"
    no_key = scan(client, token)
    assert no_key.status_code == 409 and no_key.json()["error"]["code"] == "TABLE_OCCUPIED"


@pytest.mark.parametrize(
    "bad", ["short", "x" * 200, "has spaces in it here 1234", "bad!key*with$symbols#12345678"]
)
def test_malformed_device_key_is_ignored(client: TestClient, tenant: TenantFixture, bad: str) -> None:
    table = create_table(client, tenant, None)
    token = qr_token(client, tenant, table["id"])
    assert scan(client, token, headers={"X-Device-Key": bad}).status_code == 201
    # ignored, so the next scan with the same bad key is a different device
    assert scan(client, token, headers={"X-Device-Key": bad}).status_code == 200
    assert get_table(client, tenant, table["id"])["current_session"]["device_count"] == 2
