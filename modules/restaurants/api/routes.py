from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Header
from pydantic import Field

from contracts.permissions import Permission
from modules.identity.public import StaffContext, StaffPrincipal, require_location_staff, require_staff
from modules.restaurants.application import services as svc
from modules.restaurants.domain.settings import LocationSettingsData
from shared_kernel.db import DbSession
from shared_kernel.schemas import ApiModel, ApiResponse

router = APIRouter(prefix="/api/v1", tags=["restaurants"])


class SettingsOut(ApiResponse):
    location_id: uuid.UUID
    version: int
    settings: LocationSettingsData


class ProfileIn(ApiModel):
    display_name: str = Field(min_length=1, max_length=200)
    description: str = Field("", max_length=2000)
    contact_phone: str = Field("", max_length=40)
    contact_email: str = Field("", max_length=320)


class ProfileOut(ApiResponse):
    display_name: str
    description: str
    contact_phone: str
    contact_email: str


@router.get("/locations/{location_id}/settings", response_model=SettingsOut)
def read_settings(
    location_id: uuid.UUID,
    ctx: Annotated[StaffContext, Depends(require_location_staff())],
    db: DbSession,
) -> SettingsOut:
    s = svc.get_settings(db, ctx.tenant_id, ctx.location_id)
    return SettingsOut(location_id=s.location_id, version=s.version, settings=s.data)


@router.put("/locations/{location_id}/settings", response_model=SettingsOut)
def write_settings(
    location_id: uuid.UUID,
    body: LocationSettingsData,
    ctx: Annotated[StaffContext, Depends(require_location_staff(Permission.SETTINGS_MANAGE))],
    db: DbSession,
    if_match: Annotated[str | None, Header()] = None,
) -> SettingsOut:
    expected = int(if_match) if if_match and if_match.isdigit() else None
    s = svc.put_settings(db, ctx.tenant_id, ctx.location_id, body, ctx.actor, expected)
    return SettingsOut(location_id=s.location_id, version=s.version, settings=s.data)


@router.get("/restaurant/profile", response_model=ProfileOut | None)
def read_profile(
    principal: Annotated[StaffPrincipal, Depends(require_staff())], db: DbSession
) -> ProfileOut | None:
    row = svc.get_profile(db, principal.tenant_id)
    return ProfileOut.model_validate(row) if row else None


@router.put("/restaurant/profile", response_model=ProfileOut)
def write_profile(
    body: ProfileIn,
    principal: Annotated[StaffPrincipal, Depends(require_staff(Permission.SETTINGS_MANAGE))],
    db: DbSession,
) -> ProfileOut:
    row = svc.put_profile(db, principal.tenant_id, principal.actor, **body.model_dump())
    return ProfileOut.model_validate(row)
