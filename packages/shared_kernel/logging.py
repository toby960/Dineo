from __future__ import annotations

import json
import logging
import re
import sys
from datetime import UTC, datetime
from typing import Any

from shared_kernel.correlation import _correlation_id

# --- redaction (defense in depth: call sites must not log secrets/PII in the first place) ----
REDACTED = "[REDACTED]"
_SENSITIVE_KEY = re.compile(r"pass(word)?|secret|token|authorization|cookie|csrf|api[_-]?key|card|cvv", re.I)
_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    # JWT-shaped values (staff / table-session tokens)
    (re.compile(r"\beyJ[A-Za-z0-9_-]{5,}\.[A-Za-z0-9_-]{5,}\.[A-Za-z0-9_-]*"), REDACTED),
    # Authorization header values
    (re.compile(r"(?i)\b(bearer|basic)\s+[A-Za-z0-9._~+/=-]+"), r"\1 " + REDACTED),
    # key=value / "key": "value" pairs with sensitive keys (e.g. SQLAlchemy parameter dumps)
    (
        re.compile(
            r"""(?i)(['"]?(?:\w*pass(?:word)?\w*|\w*secret\w*|\w*token\w*|password_hash)['"]?\s*[:=]\s*)"""
            r"""('[^']*'|"[^"]*"|[^\s,}\]]+)"""
        ),
        r"\1'" + REDACTED + "'",
    ),
    # PostgreSQL echoes offending values even with hide_parameters, e.g.
    # `DETAIL:  Key (email)=(a@b.c) already exists.` / `invalid input syntax for type uuid: "..."`
    (re.compile(r"(Key \([^)]*\)=\()[^)]*(\))"), r"\1" + REDACTED + r"\2"),
    (
        re.compile(r"((?:invalid input (?:syntax|value) for [^:]+|value too long for [^:]+):\s*)\"[^\"]*\""),
        r"\1\"" + REDACTED + '"',
    ),
    (re.compile(r"(Failing row contains \()[^\n]*(\))"), r"\1" + REDACTED + r"\2"),
    # argon2 hashes
    (re.compile(r"\$argon2(id|i|d)\$[^\s'\"]+"), REDACTED),
    # e-mail addresses: keep the domain for debugging, drop the mailbox
    (re.compile(r"[A-Za-z0-9._%+-]+@([A-Za-z0-9.-]+\.[A-Za-z]{2,})"), r"***@\1"),
]


def redact(text: str) -> str:
    for pattern, repl in _PATTERNS:
        text = pattern.sub(repl, text)
    return text


def redact_value(key: str, value: Any) -> Any:
    if _SENSITIVE_KEY.search(key):
        return REDACTED
    if isinstance(value, str):
        return redact(value)
    if isinstance(value, dict):
        return {k: redact_value(str(k), v) for k, v in value.items()}
    if isinstance(value, list | tuple):
        return [redact_value(key, v) for v in value]
    return value


class _RedactingFilter(logging.Filter):
    """Redacts the rendered message and pre-renders exception text, then redacts it too."""

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            message = record.getMessage()
        except Exception:  # malformed %-args: keep the raw template
            message = str(record.msg)
        record.msg = redact(message)
        record.args = None
        if record.exc_info and not record.exc_text:
            record.exc_text = logging.Formatter().formatException(record.exc_info)
        if record.exc_text:
            record.exc_text = redact(record.exc_text)
        ctx = getattr(record, "ctx", None)
        if isinstance(ctx, dict):
            record.ctx = {k: redact_value(str(k), v) for k, v in ctx.items()}
        return True


class _JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "ts": datetime.fromtimestamp(record.created, UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "msg": record.getMessage(),
            "correlation_id": _correlation_id.get(),
        }
        extra = getattr(record, "ctx", None)
        if isinstance(extra, dict):
            payload.update(extra)
        if record.exc_text:
            payload["exc"] = record.exc_text
        elif record.exc_info:
            payload["exc"] = redact(self.formatException(record.exc_info))
        return json.dumps(payload, default=str)


class _CorrelationFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        record.correlation_id = _correlation_id.get() or "-"
        return True


def configure_logging(json_logs: bool = False, level: int = logging.INFO) -> None:
    handler = logging.StreamHandler(sys.stdout)
    handler.addFilter(_CorrelationFilter())
    handler.addFilter(_RedactingFilter())
    if json_logs:
        handler.setFormatter(_JsonFormatter())
    else:
        handler.setFormatter(
            logging.Formatter("%(asctime)s %(levelname)s [%(correlation_id)s] %(name)s: %(message)s")
        )
    root = logging.getLogger()
    root.handlers[:] = [handler]
    root.setLevel(level)


def get_logger(name: str) -> logging.Logger:
    return logging.getLogger(name)
