from __future__ import annotations

import secrets
import uuid


def new_id() -> uuid.UUID:
    return uuid.uuid4()


def new_opaque_token(nbytes: int = 32) -> str:
    """High-entropy URL-safe token (default 256 bits). Use for QR tokens etc."""
    return secrets.token_urlsafe(nbytes)
