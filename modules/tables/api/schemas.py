from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator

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


_LABEL = r"^[A-Za-z0-9][A-Za-z0-9 _\-./#]{0,39}$"

AssistanceReason = Literal["help", "allergy_question", "payment", "order_issue", "other"]


class TableIn(_Input):
    label: str = Field(min_length=1, max_length=40, pattern=_LABEL)
    capacity: int = Field(4, ge=1, le=100)


class TablePatch(_Input):
    label: str | None = Field(None, min_length=1, max_length=40, pattern=_LABEL)
    capacity: int | None = Field(None, ge=1, le=100)


class ReasonIn(_Input):
    reason: str | None = Field(None, max_length=200)


class RequiredReasonIn(_Input):
    reason: str = Field(min_length=1, max_length=200)


class SessionSummaryOut(BaseModel):
    id: uuid.UUID
    status: str
    opened_at: datetime
    closed_at: datetime | None
    close_reason: str | None
    device_count: int


class TableOut(BaseModel):
    """Floor-view row. Deliberately excludes the QR token (see GET /tables/{id}/qr)."""

    id: uuid.UUID
    label: str
    capacity: int
    status: str
    status_changed_at: datetime
    minutes_in_status: int
    version: int
    current_session: SessionSummaryOut | None
    assistance_requested: bool
    assistance_requested_at: datetime | None
    assistance_reason: str | None
    out_of_service_reason: str | None
    qr_rotated_at: datetime | None


class QrOut(BaseModel):
    table_id: uuid.UUID
    table_label: str
    url: str
    svg: str
    qr_rotated_at: datetime | None


class HistoryOut(BaseModel):
    from_status: str
    to_status: str
    session_id: uuid.UUID | None
    actor_type: str
    actor_id: str
    reason: str | None
    occurred_at: datetime


# ---------------------------------------------------------------- customer
class SessionOpenedOut(BaseModel):
    table_session_id: uuid.UUID
    table_label: str
    location_id: uuid.UUID
    location_name: str
    token: str
    csrf_token: str
    joined: bool  # False => this scan opened a new session


class CustomerSessionOut(BaseModel):
    table_session_id: uuid.UUID
    table_label: str
    location_id: uuid.UUID
    location_name: str
    status: str
    table_status: str
    opened_at: datetime
    assistance_requested: bool


class AssistanceIn(_Input):
    reason: AssistanceReason = "help"


class AssistanceOut(BaseModel):
    assistance_requested: bool
    assistance_requested_at: datetime | None
    already_pending: bool
