"""Signed customer table-session tokens ("table" kind)."""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from shared_kernel.config import get_settings
from shared_kernel.errors import Unauthenticated
from shared_kernel.tokens import sign_token, verify_token

TOKEN_KIND = "table"  # noqa: S105 - token type label, not a secret


@dataclass(frozen=True)
class TableClaims:
    tenant_id: uuid.UUID
    location_id: uuid.UUID
    table_id: uuid.UUID
    table_session_id: uuid.UUID
    device_id: str


def issue_table_token(claims: TableClaims) -> str:
    return sign_token(
        TOKEN_KIND,
        {
            "tid": str(claims.tenant_id),
            "lid": str(claims.location_id),
            "tbl": str(claims.table_id),
            "sid": str(claims.table_session_id),
            "dev": claims.device_id,
        },
        get_settings().table_token_ttl_seconds,
    )


def decode_table_token(token: str) -> TableClaims:
    raw = verify_token(TOKEN_KIND, token)
    try:
        return TableClaims(
            tenant_id=uuid.UUID(raw["tid"]),
            location_id=uuid.UUID(raw["lid"]),
            table_id=uuid.UUID(raw["tbl"]),
            table_session_id=uuid.UUID(raw["sid"]),
            device_id=str(raw["dev"]),
        )
    except (KeyError, ValueError, TypeError) as exc:
        raise Unauthenticated("Invalid table session token", code="TOKEN_INVALID") from exc
