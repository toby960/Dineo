"""Signed, expiring tokens (HS256). `kind` prevents cross-use of token types."""

from __future__ import annotations

import uuid
from datetime import timedelta
from typing import Any

import jwt

from shared_kernel.clock import utcnow
from shared_kernel.config import get_settings
from shared_kernel.errors import Unauthenticated

_ALG = "HS256"
_LEEWAY_SECONDS = 5


def sign_token(kind: str, claims: dict[str, Any], ttl_seconds: int) -> str:
    now = utcnow()
    body = {
        **claims,
        "typ": kind,
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(seconds=ttl_seconds)).timestamp()),
        "jti": str(uuid.uuid4()),
    }
    return jwt.encode(body, get_settings().secret_key, algorithm=_ALG)


def verify_token(kind: str, token: str) -> dict[str, Any]:
    try:
        claims: dict[str, Any] = jwt.decode(
            token,
            get_settings().secret_key,
            algorithms=[_ALG],
            # expiry is checked below against the injectable clock
            options={"require": ["exp", "iat", "typ"], "verify_iat": False, "verify_exp": False},
        )
    except jwt.PyJWTError as exc:
        raise Unauthenticated("Invalid token", code="TOKEN_INVALID") from exc
    if int(claims["exp"]) + _LEEWAY_SECONDS < utcnow().timestamp():
        raise Unauthenticated("Token expired", code="TOKEN_EXPIRED")
    if claims.get("typ") != kind:
        raise Unauthenticated("Invalid token type", code="TOKEN_INVALID")
    return claims
