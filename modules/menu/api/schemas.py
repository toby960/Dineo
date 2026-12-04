from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field, field_validator

from modules.menu.domain.rules import MAX_GROUP_SELECT, MAX_PRICE_MINOR
from shared_kernel.schemas import ApiModel


class _Input(ApiModel):
    """Request body base: rejects NUL characters (PostgreSQL text columns cannot store them,
    so they would otherwise surface as a 500). Candidate for shared_kernel.schemas.ApiModel."""

    @field_validator("*", mode="before")
    @classmethod
    def _reject_nul(cls, value: Any) -> Any:
        items = value if isinstance(value, list) else [value]
        if any(isinstance(v, str) and "\x00" in v for v in items):
            raise ValueError("must not contain NUL characters")
        return value


_TAX_CATEGORY = r"^[a-z0-9_]{1,40}$"
# https only; a hostname (no user-info, so no "https://trusted@evil"); then only RFC 3986
# URL characters, excluding quotes, angle brackets, backslash and whitespace, so the value
# cannot break out of an HTML attribute in any renderer (receipts, emails, other clients).
_URL = (
    r"^https://[A-Za-z0-9][A-Za-z0-9.-]{0,252}(?::[0-9]{1,5})?"
    r"(?:[/?#][A-Za-z0-9\-._~:/?#\[\]@!$&()*+,;=%]{0,900})?$"
)


# ---------------------------------------------------------------- categories
class CategoryIn(_Input):
    name: str = Field(min_length=1, max_length=120)
    sort: int = Field(0, ge=0, le=100_000)
    is_active: bool = True


class CategoryPatch(_Input):
    name: str | None = Field(None, min_length=1, max_length=120)
    sort: int | None = Field(None, ge=0, le=100_000)
    is_active: bool | None = None


class CategoryOut(BaseModel):
    id: uuid.UUID
    name: str
    sort: int
    is_active: bool


# ---------------------------------------------------------------- items
class ItemIn(_Input):
    category_id: uuid.UUID
    name: str = Field(min_length=1, max_length=160)
    description: str = Field("", max_length=2000)
    price_minor: int = Field(ge=0, le=MAX_PRICE_MINOR, strict=True)  # no true->1 / "1" coercion
    tax_category: str = Field("standard", pattern=_TAX_CATEGORY)
    image_url: str | None = Field(None, pattern=_URL)
    allergens: list[str] = Field(default_factory=list, max_length=20)
    allergen_info_verified: bool = False
    dietary_labels: list[str] = Field(default_factory=list, max_length=20)
    station_ids: list[uuid.UUID] = Field(default_factory=list, max_length=10)
    sort: int = Field(0, ge=0, le=100_000)
    is_active: bool = True


class ItemPatch(_Input):
    category_id: uuid.UUID | None = None
    name: str | None = Field(None, min_length=1, max_length=160)
    description: str | None = Field(None, max_length=2000)
    price_minor: int | None = Field(None, ge=0, le=MAX_PRICE_MINOR, strict=True)
    tax_category: str | None = Field(None, pattern=_TAX_CATEGORY)
    image_url: str | None = Field(None, pattern=_URL)
    allergens: list[str] | None = Field(None, max_length=20)
    allergen_info_verified: bool | None = None
    dietary_labels: list[str] | None = Field(None, max_length=20)
    station_ids: list[uuid.UUID] | None = Field(None, max_length=10)
    sort: int | None = Field(None, ge=0, le=100_000)
    is_active: bool | None = None


class ItemOut(BaseModel):
    id: uuid.UUID
    category_id: uuid.UUID
    name: str
    description: str
    price_minor: int
    tax_category: str
    image_url: str | None
    allergens: list[str]
    allergen_info_verified: bool
    dietary_labels: list[str]
    station_ids: list[uuid.UUID]
    sort: int
    is_active: bool
    is_available: bool  # live overlay
    modifier_group_ids: list[uuid.UUID]


class ItemGroupsIn(_Input):
    group_ids: list[uuid.UUID] = Field(max_length=20)


# ---------------------------------------------------------------- modifier groups
class GroupIn(_Input):
    name: str = Field(min_length=1, max_length=120)
    min_select: int = Field(0, ge=0, le=MAX_GROUP_SELECT)
    max_select: int = Field(1, ge=1, le=MAX_GROUP_SELECT)


class GroupPatch(_Input):
    name: str | None = Field(None, min_length=1, max_length=120)
    min_select: int | None = Field(None, ge=0, le=MAX_GROUP_SELECT)
    max_select: int | None = Field(None, ge=1, le=MAX_GROUP_SELECT)


class OptionIn(_Input):
    name: str = Field(min_length=1, max_length=120)
    price_delta_minor: int = Field(0, ge=0, le=MAX_PRICE_MINOR, strict=True)
    sort: int = Field(0, ge=0, le=100_000)


class OptionPatch(_Input):
    name: str | None = Field(None, min_length=1, max_length=120)
    price_delta_minor: int | None = Field(None, ge=0, le=MAX_PRICE_MINOR, strict=True)
    sort: int | None = Field(None, ge=0, le=100_000)


class OptionOut(BaseModel):
    id: uuid.UUID
    group_id: uuid.UUID
    name: str
    price_delta_minor: int
    sort: int
    is_available: bool


class GroupOut(BaseModel):
    id: uuid.UUID
    name: str
    min_select: int
    max_select: int
    options: list[OptionOut]


# ---------------------------------------------------------------- availability
class AvailabilityIn(_Input):
    is_available: bool


class AvailabilityOut(BaseModel):
    target_kind: str
    target_id: uuid.UUID
    is_available: bool
    updated_at: datetime


# ---------------------------------------------------------------- draft / versions
class DraftCategoryOut(CategoryOut):
    items: list[ItemOut]


class DraftOut(BaseModel):
    categories: list[DraftCategoryOut]
    modifier_groups: list[GroupOut]
    current_version_number: int | None


class VersionSummaryOut(BaseModel):
    id: uuid.UUID
    number: int
    item_count: int
    published_by: str
    published_at: datetime
    is_current: bool


class VersionOut(VersionSummaryOut):
    snapshot: dict[str, Any]


# ---------------------------------------------------------------- customer menu
class CustomerOptionOut(BaseModel):
    id: uuid.UUID
    name: str
    price_delta_minor: int
    is_available: bool


class CustomerGroupOut(BaseModel):
    id: uuid.UUID
    name: str
    min_select: int
    max_select: int
    options: list[CustomerOptionOut]


class CustomerItemOut(BaseModel):
    id: uuid.UUID
    name: str
    description: str
    price_minor: int
    image_url: str | None
    allergens: list[str]
    allergen_info_verified: bool
    allergen_notice: str | None  # set when allergen info is unverified: "ask staff"
    dietary_labels: list[str]
    is_available: bool
    modifier_groups: list[CustomerGroupOut]


class CustomerCategoryOut(BaseModel):
    id: uuid.UUID
    name: str
    items: list[CustomerItemOut]


class CustomerMenuOut(BaseModel):
    menu_version_id: uuid.UUID
    version_number: int
    currency: str
    categories: list[CustomerCategoryOut]
