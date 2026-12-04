from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal

from pydantic import EmailStr, Field

from contracts.permissions import Role
from shared_kernel.schemas import ApiModel, ApiResponse


class LoginRequest(ApiModel):
    email: str = Field(min_length=3, max_length=320)
    password: str = Field(min_length=1, max_length=256)


class MembershipOut(ApiResponse):
    location_id: uuid.UUID | None
    roles: list[Role]


class MeOut(ApiResponse):
    user_id: uuid.UUID
    tenant_id: uuid.UUID
    email: str
    display_name: str
    memberships: list[MembershipOut]
    permissions_by_location: dict[str, list[str]]
    must_change_password: bool = False


class LoginOut(ApiResponse):
    user: MeOut
    access_token: str
    csrf_token: str
    token_type: Literal["bearer"] = "bearer"  # noqa: S105


class LocationOut(ApiResponse):
    id: uuid.UUID
    tenant_id: uuid.UUID
    name: str
    status: str
    created_at: datetime


class LocationCreate(ApiModel):
    name: str = Field(min_length=1, max_length=200)


class MembershipIn(ApiModel):
    location_id: uuid.UUID | None = None
    roles: list[Role] = Field(min_length=1)


class UserCreate(ApiModel):
    email: EmailStr
    display_name: str = Field(min_length=1, max_length=200)
    temporary_password: str = Field(min_length=10, max_length=256)
    memberships: list[MembershipIn] = Field(min_length=1)


class UserUpdate(ApiModel):
    display_name: str | None = Field(None, min_length=1, max_length=200)
    status: Literal["active", "deactivated"] | None = None
    memberships: list[MembershipIn] | None = None


class UserOut(ApiResponse):
    id: uuid.UUID
    email: str
    display_name: str
    status: str
    must_change_password: bool
    last_login_at: datetime | None
    memberships: list[MembershipOut]


class PasswordReset(ApiModel):
    new_password: str = Field(min_length=10, max_length=256)


class PasswordChange(ApiModel):
    current_password: str = Field(min_length=1, max_length=256)
    new_password: str = Field(min_length=10, max_length=256)
