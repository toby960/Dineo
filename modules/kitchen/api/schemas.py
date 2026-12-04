from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import Field, field_validator

from shared_kernel.schemas import ApiModel, ApiResponse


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


class StationIn(_Input):
    name: str = Field(min_length=1, max_length=100)
    sort: int = Field(0, ge=0, le=10_000)
    is_default: bool = False


class StationPatch(_Input):
    name: str | None = Field(None, min_length=1, max_length=100)
    sort: int | None = Field(None, ge=0, le=10_000)
    is_active: bool | None = None
    is_default: bool | None = None


class StationOut(ApiResponse):
    id: uuid.UUID
    name: str
    is_default: bool
    sort: int
    is_active: bool


class StationList(ApiResponse):
    stations: list[StationOut]


class TicketItemOut(ApiResponse):
    id: uuid.UUID
    order_item_id: uuid.UUID
    name: str
    quantity: int
    modifiers: list[str]
    special_instructions: str | None
    status: str
    started_at: datetime | None
    ready_at: datetime | None


class TicketOut(ApiResponse):
    id: uuid.UUID
    order_id: uuid.UUID
    order_number: str
    table_label: str | None
    station_id: uuid.UUID
    status: str
    priority: int
    queued_at: datetime | None
    accepted_at: datetime | None
    started_at: datetime | None
    ready_at: datetime | None
    bumped_at: datetime | None
    recalled_at: datetime | None
    served_at: datetime | None
    voided_at: datetime | None
    items: list[TicketItemOut]


class TicketSnapshot(ApiResponse):
    """Authoritative KDS state. Clients replace their local state with this on (re)connect."""

    server_time: datetime
    view: Literal["active", "recent"]
    station_id: uuid.UUID | None
    tickets: list[TicketOut]
