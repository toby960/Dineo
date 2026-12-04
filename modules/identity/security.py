from __future__ import annotations

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError

# argon2id; argon2-cffi defaults are RFC 9106's second recommended profile
# (t=3, m=64 MiB, p=4, 16-byte salt, 32-byte hash). Pinned explicitly so a library default
# change is a reviewed decision; `needs_rehash` upgrades old hashes at next login.
_hasher = PasswordHasher(time_cost=3, memory_cost=64 * 1024, parallelism=4, hash_len=32, salt_len=16)
# Constant dummy hash so login timing does not reveal whether an email exists.
_DUMMY_HASH = _hasher.hash("dummy-password-for-timing")

MIN_PASSWORD_LENGTH = 10
MAX_PASSWORD_LENGTH = 256  # also enforced by request schemas (bounds argon2 input)

# Small offline denylist of passwords that satisfy the length rule but are among the most
# commonly breached. Not a substitute for a breached-password service (see SECURITY_MODEL.md).
_COMMON_PASSWORDS = frozenset(
    {
        "1234567890",
        "12345678910",
        "123456789a",
        "0123456789",
        "0987654321",
        "1q2w3e4r5t",
        "1qaz2wsx3edc",
        "qwertyuiop",
        "qwerty12345",
        "qwerty123456",
        "asdfghjkl1",
        "password12",
        "password123",
        "password1234",
        "password!",
        "p@ssw0rd123",
        "passw0rd123",
        "iloveyou123",
        "letmein1234",
        "welcome123",
        "welcome1234",
        "changeme123",
        "administrator",
        "admin12345",
        "admin123456",
        "restaurant",
        "restaurant1",
        "restaurant123",
        "smartserve",
        "smartserve1",
        "smartserve123",
        "correcthorsebatterystaple",
        "football123",
        "baseball123",
        "sunshine123",
        "princess123",
        "trustno1234",
        "abcdefghij",
        "abcd123456",
        "abc1234567",
    }
)


def is_common_password(password: str) -> bool:
    return password.strip().lower() in _COMMON_PASSWORDS


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(password_hash: str | None, password: str) -> bool:
    try:
        return _hasher.verify(password_hash or _DUMMY_HASH, password) and password_hash is not None
    except (VerificationError, InvalidHashError):
        return False


def needs_rehash(password_hash: str) -> bool:
    return _hasher.check_needs_rehash(password_hash)
