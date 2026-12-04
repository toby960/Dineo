# ADR-0006: Signed tokens in httpOnly cookies + CSRF double-submit; bearer for tooling
Status: accepted (2026-12-04)
Decision: staff and customer tokens are HS256-signed, short-lived, typed (`staff`/`table`).
Browsers hold them in httpOnly SameSite=Lax cookies; unsafe requests must echo the readable
CSRF cookie in `X-CSRF-Token`. Bearer/`X-Table-Session` headers are accepted for API
clients and tests. Staff revocation via per-user `token_version` (logout-all, deactivation,
role change, password change). Customer sessions are invalid once the table session closes.
Passwords: argon2id.
