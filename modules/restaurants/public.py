"""Public interface of the restaurants module (location settings & profile)."""

from __future__ import annotations

import uuid

from sqlalchemy.orm import Session

from modules.restaurants.application.services import VersionedSettings
from modules.restaurants.application.services import get_settings as _get
from modules.restaurants.application.services import get_settings_version as _get_version
from modules.restaurants.application.services import put_settings as _put
from modules.restaurants.domain.settings import LocationSettingsData, TaxRate
from shared_kernel.events import Actor
from shared_kernel.registry import ModuleRegistry

__all__ = [
    "LocationSettingsData",
    "TaxRate",
    "VersionedSettings",
    "get_location_settings",
    "get_location_settings_version",
    "initialize_location_settings",
    "register",
]


def get_location_settings(
    session: Session, tenant_id: uuid.UUID, location_id: uuid.UUID
) -> VersionedSettings:
    """Current settings (defaults with version 0 if never configured).

    Callers must already have verified location ownership for tenant_id.
    """
    return _get(session, tenant_id, location_id)


def get_location_settings_version(
    session: Session, tenant_id: uuid.UUID, location_id: uuid.UUID, version: int
) -> LocationSettingsData | None:
    return _get_version(session, tenant_id, location_id, version)


def initialize_location_settings(
    session: Session,
    tenant_id: uuid.UUID,
    location_id: uuid.UUID,
    data: LocationSettingsData,
    actor: Actor,
) -> VersionedSettings:
    return _put(session, tenant_id, location_id, data, actor)


def register(registry: ModuleRegistry) -> None:
    from modules.restaurants.api.routes import router

    registry.add_router(router)
