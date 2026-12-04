"""Authorization policy: pure functions, no I/O."""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from contracts.permissions import Permission, Role, permissions_for


@dataclass(frozen=True)
class Membership:
    location_id: uuid.UUID | None  # None => all locations of the tenant
    roles: tuple[Role, ...]


def permissions_at(memberships: list[Membership], location_id: uuid.UUID | None) -> frozenset[Permission]:
    """Union of permissions of memberships that cover `location_id`.

    `location_id=None` asks for tenant-wide permissions: only tenant-wide memberships count.
    """
    perms: set[Permission] = set()
    for m in memberships:
        if m.location_id is None or (location_id is not None and m.location_id == location_id):
            perms |= permissions_for(list(m.roles))
    return frozenset(perms)


def can_access_location(memberships: list[Membership], location_id: uuid.UUID) -> bool:
    return any(m.location_id is None or m.location_id == location_id for m in memberships)


def can_grant_roles(granter: list[Membership], roles: list[Role], location_id: uuid.UUID | None) -> bool:
    """Only admins may grant admin; a manager may grant non-admin roles where they manage users."""
    perms = permissions_at(granter, location_id)
    if Permission.USERS_MANAGE not in perms:
        return False
    if Role.ADMIN in roles:
        return any(m.location_id is None and Role.ADMIN in m.roles for m in granter)
    return True
