"""Pilot onboarding: create tenant, first location, admin user and location settings.

Composes identity.public and restaurants.public (BFF layer). Disabled unless
SMARTSERVE_BOOTSTRAP_TOKEN is configured.
"""

from __future__ import annotations

import hmac
import uuid
from typing import Annotated

from fastapi import APIRouter, Header
from pydantic import EmailStr, Field

from modules.identity.public import create_tenant
from modules.restaurants.public import LocationSettingsData, initialize_location_settings
from shared_kernel.config import get_settings
from shared_kernel.db import DbSession
from shared_kernel.errors import NotFound
from shared_kernel.events import Actor
from shared_kernel.schemas import ApiModel, ApiResponse

router = APIRouter(prefix="/api/v1/onboarding", tags=["onboarding"])


class OnboardingRequest(ApiModel):
    tenant_name: str = Field(min_length=1, max_length=200)
    location_name: str = Field(min_length=1, max_length=200)
    admin_email: EmailStr
    admin_password: str = Field(min_length=10, max_length=256)
    admin_name: str = Field(min_length=1, max_length=200)
    currency: str = Field("USD", pattern=r"^[A-Z]{3}$")
    timezone: str = "UTC"


class OnboardingResponse(ApiResponse):
    tenant_id: uuid.UUID
    location_id: uuid.UUID
    admin_user_id: uuid.UUID


@router.post("", response_model=OnboardingResponse, status_code=201)
def onboard(
    body: OnboardingRequest,
    db: DbSession,
    x_bootstrap_token: Annotated[str | None, Header()] = None,
) -> OnboardingResponse:
    expected = get_settings().bootstrap_token
    if not expected or not x_bootstrap_token or not hmac.compare_digest(expected, x_bootstrap_token):
        raise NotFound("Not found")
    created = create_tenant(
        db,
        tenant_name=body.tenant_name,
        location_name=body.location_name,
        admin_email=body.admin_email,
        admin_password=body.admin_password,
        admin_name=body.admin_name,
    )
    initialize_location_settings(
        db,
        created.tenant_id,
        created.location_id,
        LocationSettingsData(currency=body.currency, timezone=body.timezone),
        Actor.system("onboarding"),
    )
    return OnboardingResponse(
        tenant_id=created.tenant_id,
        location_id=created.location_id,
        admin_user_id=created.admin_user_id,
    )
