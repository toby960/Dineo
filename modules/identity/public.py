"""Public interface of the identity module. Other modules import ONLY from here."""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from sqlalchemy.orm import Session

from modules.identity.api.dependencies import (
    StaffContext,
    require_location_staff,
    require_staff,
)
from modules.identity.application.services import CreatedTenant, StaffMemberInfo, StaffPrincipal
from modules.identity.application.services import create_tenant as _create_tenant
from modules.identity.application.services import get_location as _get_location
from shared_kernel.registry import ModuleRegistry

__all__ = [
    "CreatedTenant",
    "LocationInfo",
    "StaffContext",
    "StaffMemberInfo",
    "StaffPrincipal",
    "create_tenant",
    "get_location_info",
    "get_staff_member",
    "register",
    "require_location_staff",
    "require_staff",
]


@dataclass(frozen=True)
class LocationInfo:
    id: uuid.UUID
    tenant_id: uuid.UUID
    name: str
    status: str


def get_location_info(session: Session, tenant_id: uuid.UUID, location_id: uuid.UUID) -> LocationInfo:
    """Raises NotFound for unknown or other-tenant locations."""
    loc = _get_location(session, tenant_id, location_id)
    return LocationInfo(loc.id, loc.tenant_id, loc.name, loc.status)


def get_staff_member(
    session: Session, tenant_id: uuid.UUID, location_id: uuid.UUID, user_id: uuid.UUID
) -> StaffMemberInfo | None:
    """Active staff member with any membership covering the location, else None."""
    from modules.identity.application.services import get_staff_member as impl

    return impl(session, tenant_id, location_id, user_id)


def create_tenant(
    session: Session,
    *,
    tenant_name: str,
    location_name: str,
    admin_email: str,
    admin_password: str,
    admin_name: str,
) -> CreatedTenant:
    return _create_tenant(
        session,
        tenant_name=tenant_name,
        location_name=location_name,
        admin_email=admin_email,
        admin_password=admin_password,
        admin_name=admin_name,
    )


def register(registry: ModuleRegistry) -> None:
    from modules.identity.api.routes import router

    registry.add_router(router)
