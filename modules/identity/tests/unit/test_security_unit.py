"""Security unit tests (QA workstream A): tokens, rate limiter, config, log redaction,
password policy and constant-time comparisons. No database."""

from __future__ import annotations

import base64
import io
import json
import logging
from datetime import UTC, datetime

import jwt
import pytest

from modules.identity.api.dependencies import csrf_matches
from modules.identity.application.services import _check_password_policy
from modules.identity.security import hash_password, is_common_password, verify_password
from shared_kernel.clock import FixedClock, reset_clock, set_clock
from shared_kernel.config import Settings, get_settings, production_config_errors
from shared_kernel.errors import RateLimited, Unauthenticated, ValidationFailed
from shared_kernel.logging import _JsonFormatter, _RedactingFilter, configure_logging, redact
from shared_kernel.ratelimit import RateLimiter
from shared_kernel.tokens import sign_token, verify_token
from smartserve_api.onboarding import bootstrap_token_matches


def _b64(obj: dict[str, object]) -> str:
    return base64.urlsafe_b64encode(json.dumps(obj).encode()).rstrip(b"=").decode()


def _claims() -> dict[str, object]:
    now = int(datetime.now(UTC).timestamp())
    return {"sub": "x", "tv": 1, "typ": "staff", "iat": now, "exp": now + 600}


# ------------------------------------------------------------------------------ tokens
def test_alg_none_token_rejected() -> None:
    forged = f"{_b64({'alg': 'none', 'typ': 'JWT'})}.{_b64(_claims())}."
    with pytest.raises(Unauthenticated) as e:
        verify_token("staff", forged)
    assert e.value.code == "TOKEN_INVALID"


def test_other_algorithm_rejected_even_with_correct_key() -> None:
    # HS512 with the real key: only HS256 is accepted (no algorithm negotiation)
    token = jwt.encode(_claims(), get_settings().secret_key, algorithm="HS512")
    with pytest.raises(Unauthenticated):
        verify_token("staff", token)


def test_wrong_key_and_tampered_payload_rejected() -> None:
    with pytest.raises(Unauthenticated):
        verify_token("staff", jwt.encode(_claims(), "attacker-key-" + "x" * 40, algorithm="HS256"))
    good = sign_token("staff", {"sub": "u", "tv": 1}, 600)
    header, _, sig = good.split(".")
    escalated = _b64({**jwt.decode(good, options={"verify_signature": False}), "tv": 99})
    with pytest.raises(Unauthenticated):
        verify_token("staff", f"{header}.{escalated}.{sig}")


def test_token_kind_cannot_be_cross_used() -> None:
    table = sign_token("table", {"tid": "t", "lid": "l", "tbl": "b", "sid": "s", "dev": "d"}, 600)
    staff = sign_token("staff", {"sub": "u", "tv": 1}, 600)
    with pytest.raises(Unauthenticated):
        verify_token("staff", table)
    with pytest.raises(Unauthenticated):
        verify_token("table", staff)


def test_missing_required_claims_rejected() -> None:
    no_typ = {k: v for k, v in _claims().items() if k != "typ"}
    with pytest.raises(Unauthenticated):
        verify_token("staff", jwt.encode(no_typ, get_settings().secret_key, algorithm="HS256"))


def test_expired_token_rejected_using_injected_clock() -> None:
    token = sign_token("staff", {"sub": "u", "tv": 1}, 60)
    clock = FixedClock(datetime.now(UTC))
    set_clock(clock)
    try:
        clock.advance(seconds=120)
        with pytest.raises(Unauthenticated) as e:
            verify_token("staff", token)
        assert e.value.code == "TOKEN_EXPIRED"
    finally:
        reset_clock()


# ------------------------------------------------------------------------------ comparisons
@pytest.mark.parametrize("supplied", ["é" * 10, "ÿ", "x" * 5000, ""])
def test_csrf_compare_never_raises_on_hostile_input(supplied: str) -> None:
    assert csrf_matches(supplied, "expected-token") is False
    assert csrf_matches("expected-token", "expected-token") is True
    assert csrf_matches("", "") is False


def test_bootstrap_token_compare() -> None:
    assert bootstrap_token_matches(None, "anything") is False  # disabled when unset
    assert bootstrap_token_matches("", "") is False
    assert bootstrap_token_matches("secret-token", None) is False
    assert bootstrap_token_matches("secret-token", "secret-tokén") is False  # non-ASCII: no TypeError
    assert bootstrap_token_matches("secret-token", "secret-token") is True


def test_bootstrap_compare_is_constant_time_primitive(monkeypatch: pytest.MonkeyPatch) -> None:
    import hmac

    calls: list[tuple[object, object]] = []
    real = hmac.compare_digest

    def spy(a: bytes, b: bytes) -> bool:
        calls.append((a, b))
        return real(a, b)

    monkeypatch.setattr(hmac, "compare_digest", spy)
    bootstrap_token_matches("abc", "abd")
    assert calls and all(isinstance(x, bytes) for pair in calls for x in pair)


# ------------------------------------------------------------------------------ rate limiter
def test_rate_limiter_check_record_only_counts_recorded_outcomes() -> None:
    rl = RateLimiter(2, 60)
    for _ in range(5):
        rl.check("k")  # checking alone never consumes budget
    rl.record("k")
    rl.record("k")
    with pytest.raises(RateLimited):
        rl.check("k")
    rl.check("other")


def test_rate_limiter_memory_is_bounded_under_key_flooding() -> None:
    rl = RateLimiter(5, 3600, max_keys=500)
    for i in range(5000):
        rl.hit(f"victim-{i}@example.com")
    assert rl.tracked_keys() <= 500


def test_rate_limiter_drops_idle_keys(monkeypatch: pytest.MonkeyPatch) -> None:
    import shared_kernel.ratelimit as mod

    now = [1000.0]
    monkeypatch.setattr(mod.time, "monotonic", lambda: now[0])
    rl = RateLimiter(5, 10)
    for i in range(1100):
        rl.hit(f"k{i}")
    now[0] += 60  # all windows expired
    for i in range(1100):
        rl.hit(f"j{i}")
    assert rl.tracked_keys() <= 1100


# ------------------------------------------------------------------------------ config
def _prod(**overrides: object) -> Settings:
    base: dict[str, object] = {
        "environment": "production",
        "secret_key": "s" * 48,
        "enable_fake_payments": False,
        "cookie_secure": True,
        "public_web_url": "https://pilot.example.com",
        "database_url": "postgresql+psycopg://app:strong@db.internal:5432/smartserve",
        "bootstrap_token": None,
    }
    base.update(overrides)
    return Settings(**base)  # type: ignore[arg-type]


def test_safe_production_config_is_accepted() -> None:
    assert production_config_errors(_prod()) == []
    assert production_config_errors(_prod(bootstrap_token="b" * 40)) == []


@pytest.mark.parametrize(
    "overrides, needle",
    [
        ({"secret_key": "dev-only-change-me-0123456789abcdef0123456789abcdef"}, "SECRET_KEY"),
        ({"secret_key": "short-but-not-dev"}, "SECRET_KEY"),
        ({"enable_fake_payments": True}, "fake payments"),
        ({"cookie_secure": False}, "COOKIE_SECURE"),
        ({"public_web_url": "http://pilot.example.com"}, "PUBLIC_WEB_URL"),
        (
            {"database_url": "postgresql+psycopg://smartserve:smartserve@localhost:55432/smartserve"},
            "DATABASE_URL",
        ),
        ({"bootstrap_token": "dev-bootstrap-token"}, "BOOTSTRAP_TOKEN"),
        ({"bootstrap_token": "x" * 12}, "BOOTSTRAP_TOKEN"),
    ],
)
def test_production_refuses_dev_secrets_and_insecure_settings(
    overrides: dict[str, object], needle: str
) -> None:
    errors = production_config_errors(_prod(**overrides))
    assert any(needle in e for e in errors), errors


def test_get_settings_raises_for_unsafe_production(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SMARTSERVE_ENVIRONMENT", "production")
    monkeypatch.setenv("SMARTSERVE_ENABLE_FAKE_PAYMENTS", "true")
    get_settings.cache_clear()
    try:
        with pytest.raises(RuntimeError, match="Unsafe production configuration"):
            get_settings()
    finally:
        monkeypatch.undo()
        get_settings.cache_clear()
        get_settings()


def test_non_production_environments_are_not_blocked() -> None:
    assert production_config_errors(Settings(environment="development")) == []
    assert production_config_errors(Settings(environment="staging")) == []


# ------------------------------------------------------------------------------ logging
SECRET_JWT = sign_token("staff", {"sub": "u", "tv": 1}, 60)


def test_redact_scrubs_tokens_passwords_hashes_and_emails() -> None:
    text = (
        f"login alice.smith@example.com token={SECRET_JWT} Authorization: Bearer abc.def.ghi "
        "[parameters: {'email': 'bob@corp.test', 'password_hash': '$argon2id$v=19$m=65536,t=3,p=4$abc$def'}] "
        "password='hunter2-secret'"
    )
    out = redact(text)
    for leaked in ("alice.smith", "bob@corp", SECRET_JWT, "abc.def.ghi", "hunter2-secret", "$argon2id$"):
        assert leaked not in out, (leaked, out)
    assert "example.com" in out  # domain kept for debugging


def test_redacting_filter_covers_args_ctx_and_exceptions() -> None:
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    handler.addFilter(_RedactingFilter())
    handler.setFormatter(_JsonFormatter())
    logger = logging.getLogger("test.redaction")
    logger.handlers[:] = [handler]
    logger.propagate = False
    try:
        try:
            raise ValueError(f"duplicate key for carol@example.org with token {SECRET_JWT}")
        except ValueError:
            logger.exception(
                "failed for %s",
                "dave@example.org",
                extra={"ctx": {"access_token": SECRET_JWT, "user": "erin@example.org", "n": 1}},
            )
    finally:
        logger.handlers.clear()
    out = stream.getvalue()
    for leaked in ("carol@", "dave@", "erin@", SECRET_JWT):
        assert leaked not in out, out
    payload = json.loads(out)
    assert payload["access_token"] == "[REDACTED]" and payload["n"] == 1


def test_configure_logging_installs_redaction() -> None:
    root = logging.getLogger()
    before = (list(root.handlers), root.level)
    try:
        configure_logging(json_logs=True)
        assert any(isinstance(f, _RedactingFilter) for h in root.handlers for f in h.filters)
    finally:
        root.handlers[:] = before[0]
        root.setLevel(before[1])


# ------------------------------------------------------------------------------ passwords
def test_argon2id_parameters() -> None:
    h = hash_password("a-long-enough-password")
    assert h.startswith("$argon2id$v=19$m=65536,t=3,p=4$")
    assert verify_password(h, "a-long-enough-password")
    assert not verify_password(h, "wrong")
    assert not verify_password(None, "anything")  # unknown user path never succeeds
    assert not verify_password("not-a-hash", "anything")


@pytest.mark.parametrize(
    "password, email",
    [
        ("short", None),
        ("password123", None),
        ("Password123", None),
        ("aaaaaaaaaaaa", None),
        ("ababababab", None),
        ("chef.mario@example.com", "Chef.Mario@example.com"),
        ("chef.mario", "chef.mario@example.com"),
    ],
)
def test_password_policy_rejects_weak_passwords(password: str, email: str | None) -> None:
    with pytest.raises(ValidationFailed) as e:
        _check_password_policy(password, email)
    assert e.value.code == "WEAK_PASSWORD"


def test_password_policy_accepts_reasonable_passwords() -> None:
    _check_password_policy("correct-horse-battery", "a@example.com")
    _check_password_policy("DemoAdmin#2026", "admin@example.com")
    assert is_common_password(" PASSWORD123 ")
