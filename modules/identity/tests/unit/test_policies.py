import uuid

from contracts.permissions import Permission, Role
from modules.identity.domain.policies import (
    Membership,
    can_access_location,
    can_grant_roles,
    permissions_at,
)

L1, L2 = uuid.uuid4(), uuid.uuid4()


def test_location_membership_does_not_leak_to_other_locations() -> None:
    ms = [Membership(L1, (Role.SERVER,))]
    assert Permission.ORDERS_MANAGE in permissions_at(ms, L1)
    assert permissions_at(ms, L2) == frozenset()
    assert permissions_at(ms, None) == frozenset()
    assert can_access_location(ms, L1) and not can_access_location(ms, L2)


def test_tenant_wide_membership_covers_all_locations() -> None:
    ms = [Membership(None, (Role.KITCHEN,))]
    assert Permission.KITCHEN_OPERATE in permissions_at(ms, L2)


def test_only_tenant_admin_grants_admin() -> None:
    manager = [Membership(L1, (Role.MANAGER,))]
    admin = [Membership(None, (Role.ADMIN,))]
    assert can_grant_roles(manager, [Role.SERVER], L1)
    assert not can_grant_roles(manager, [Role.ADMIN], L1)
    assert not can_grant_roles(manager, [Role.SERVER], L2)
    assert can_grant_roles(admin, [Role.ADMIN], None)
