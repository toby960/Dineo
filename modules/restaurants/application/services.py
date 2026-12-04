from __future__ import annotations

import uuid
from dataclasses import dataclass

from sqlalchemy.orm import Session

from modules.restaurants.domain.settings import LocationSettingsData
from modules.restaurants.infrastructure.models import (
    LocationSettingsModel,
    LocationSettingsVersionModel,
    RestaurantProfileModel,
)
from shared_kernel.audit import record_audit
from shared_kernel.errors import Conflict
from shared_kernel.events import Actor


@dataclass(frozen=True)
class VersionedSettings:
    tenant_id: uuid.UUID
    location_id: uuid.UUID
    version: int
    data: LocationSettingsData


def _row(session: Session, tenant_id: uuid.UUID, location_id: uuid.UUID) -> LocationSettingsModel | None:
    row = session.get(LocationSettingsModel, location_id)
    if row is not None and row.tenant_id != tenant_id:
        return None
    return row


def get_settings(session: Session, tenant_id: uuid.UUID, location_id: uuid.UUID) -> VersionedSettings:
    """Returns stored settings, or defaults (version 0) if never configured.

    The caller is responsible for having verified that the location belongs to tenant_id.
    """
    row = _row(session, tenant_id, location_id)
    if row is None:
        return VersionedSettings(tenant_id, location_id, 0, LocationSettingsData())
    return VersionedSettings(
        tenant_id, location_id, row.version, LocationSettingsData.model_validate(row.data)
    )


def put_settings(
    session: Session,
    tenant_id: uuid.UUID,
    location_id: uuid.UUID,
    data: LocationSettingsData,
    actor: Actor,
    expected_version: int | None = None,
) -> VersionedSettings:
    row = session.get(LocationSettingsModel, location_id, with_for_update=True)
    if row is not None and row.tenant_id != tenant_id:
        raise Conflict("Location settings owned by another tenant")
    current = row.version if row else 0
    if expected_version is not None and expected_version != current:
        raise Conflict("Settings were changed by someone else; reload and retry", code="VERSION_CONFLICT")
    dumped = data.model_dump(mode="json")
    if row is None:
        row = LocationSettingsModel(location_id=location_id, tenant_id=tenant_id, version=1, data=dumped)
        session.add(row)
    else:
        if row.data == dumped:
            return VersionedSettings(tenant_id, location_id, row.version, data)
        row.version += 1
        row.data = dumped
    session.add(
        LocationSettingsVersionModel(
            tenant_id=tenant_id,
            location_id=location_id,
            version=row.version,
            data=dumped,
            changed_by=f"{actor.type}:{actor.id}",
        )
    )
    record_audit(
        session,
        tenant_id=tenant_id,
        location_id=location_id,
        actor=actor,
        action="settings.updated",
        resource_type="location_settings",
        resource_id=location_id,
        details={"version": row.version},
    )
    return VersionedSettings(tenant_id, location_id, row.version, data)


def get_settings_version(
    session: Session, tenant_id: uuid.UUID, location_id: uuid.UUID, version: int
) -> LocationSettingsData | None:
    from sqlalchemy import select

    row = session.execute(
        select(LocationSettingsVersionModel).where(
            LocationSettingsVersionModel.tenant_id == tenant_id,
            LocationSettingsVersionModel.location_id == location_id,
            LocationSettingsVersionModel.version == version,
        )
    ).scalar_one_or_none()
    return LocationSettingsData.model_validate(row.data) if row else None


def get_profile(session: Session, tenant_id: uuid.UUID) -> RestaurantProfileModel | None:
    return session.get(RestaurantProfileModel, tenant_id)


def put_profile(
    session: Session, tenant_id: uuid.UUID, actor: Actor, **fields: str
) -> RestaurantProfileModel:
    row = session.get(RestaurantProfileModel, tenant_id)
    if row is None:
        row = RestaurantProfileModel(tenant_id=tenant_id, display_name=fields.get("display_name", ""))
        session.add(row)
    for k, v in fields.items():
        setattr(row, k, v)
    record_audit(
        session,
        tenant_id=tenant_id,
        location_id=None,
        actor=actor,
        action="profile.updated",
        resource_type="restaurant_profile",
        resource_id=tenant_id,
    )
    return row
