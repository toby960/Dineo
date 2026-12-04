"""Pilot onboarding: create tenant, first location, admin user and location settings.

Composes identity.public and restaurants.public (BFF layer). Disabled unless
SMARTSERVE_BOOTSTRAP_TOKEN is configured.
"""

from __future__ import annotations

import hmac
import uuid
import zoneinfo
from typing import Annotated

from fastapi import APIRouter, Header, Request
from pydantic import EmailStr, Field, field_validator

from modules.identity.public import create_tenant
from modules.restaurants.public import LocationSettingsData, initialize_location_settings
from shared_kernel.config import get_settings
from shared_kernel.db import DbSession
from shared_kernel.errors import NotFound
from shared_kernel.events import Actor
from shared_kernel.ratelimit import limiter
from shared_kernel.schemas import ApiModel, ApiResponse

router = APIRouter(prefix="/api/v1/onboarding", tags=["onboarding"])
# Failed bootstrap-token attempts per client IP (successful onboarding is not limited).
_bad_token_limiter = limiter(5, 15 * 60)


def bootstrap_token_matches(expected: str | None, supplied: str | None) -> bool:
    """Constant-time comparison; False when onboarding is disabled (no token configured).

    Compares UTF-8 bytes: `hmac.compare_digest` raises TypeError for non-ASCII *str*, and
    header values may contain any latin-1 character.
    """
    if not expected or not supplied:
        return False
    return hmac.compare_digest(expected.encode("utf-8"), supplied.encode("utf-8"))


class OnboardingRequest(ApiModel):
    tenant_name: str = Field(min_length=1, max_length=200)
    location_name: str = Field(min_length=1, max_length=200)
    admin_email: EmailStr
    admin_password: str = Field(min_length=10, max_length=256)
    admin_name: str = Field(min_length=1, max_length=200)
    currency: str = Field("USD", pattern=r"^[A-Z]{3}$")
    timezone: str = Field("UTC", max_length=64)

    @field_validator("timezone")
    @classmethod
    def _known_timezone(cls, v: str) -> str:
        try:
            zoneinfo.ZoneInfo(v)
        except (zoneinfo.ZoneInfoNotFoundError, ValueError) as exc:
            raise ValueError("unknown timezone") from exc
        return v


class OnboardingResponse(ApiResponse):
    tenant_id: uuid.UUID
    location_id: uuid.UUID
    admin_user_id: uuid.UUID


@router.post("", response_model=OnboardingResponse, status_code=201)
def onboard(
    body: OnboardingRequest,
    request: Request,
    db: DbSession,
    x_bootstrap_token: Annotated[str | None, Header()] = None,
) -> OnboardingResponse:
    expected = get_settings().bootstrap_token
    if not expected:
        raise NotFound("Not found")  # disabled: indistinguishable from an unknown route
    client_key = f"ip:{request.client.host if request.client else 'unknown'}"
    _bad_token_limiter.check(client_key)
    if not bootstrap_token_matches(expected, x_bootstrap_token):
        _bad_token_limiter.record(client_key)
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
