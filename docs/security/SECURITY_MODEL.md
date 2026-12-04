# Security Model (Release 1)

No compliance certification is claimed (no PCI DSS, SOC 2, HIPAA). Card scope is minimised by
using hosted/tokenised provider checkout; the platform never receives card numbers or CVV.

## Assets
Tenant business data (menus, orders, bills, payments, reports), staff accounts, customer
table sessions, payment provider references, audit log.

## Threats and controls

| Threat | Control | Where |
|---|---|---|
| Cross-tenant data access | `tenant_id` on every tenant row; repositories filter by it; wrong tenant ⇒ 404; isolation tests per module | all modules, `other_tenant` fixture |
| Staff privilege misuse | Role→permission matrix (`contracts/permissions.py`), server-side check on every route, location-scoped memberships, only tenant-wide admins grant admin; a user can only be changed (roles, status, password reset, profile) by someone who could grant **all** of that user's current roles | identity |
| Session theft / stale sessions | httpOnly SameSite=Lax cookies (Secure in production), short TTL, `token_version` revocation on logout-all / deactivate / reactivate / role or password change | identity, ADR-0006 |
| Token forgery / confusion | HS256 only (no `none`, no algorithm negotiation), required `exp`/`iat`/`typ`, `typ` binds a token to its kind (`staff` vs `table`), expiry checked against the injectable clock | shared_kernel.tokens |
| CSRF | double-submit token on cookie-authenticated unsafe methods; bearer/header-token clients exempt; JSON bodies only (strict content type), so cross-site forms cannot post | identity, tables |
| QR enumeration / table takeover | ≥256-bit random tokens, no sequential ids, rate limits on scans, rotation, joining policy, customer tokens bound to an OPEN session | tables |
| Tampered prices/totals | server recomputes from published menu; request schemas reject price fields | ordering, billing |
| Duplicate orders/payments | Idempotency-Key with request fingerprint; unique constraints; inbox de-dup | shared_kernel, ordering, payments |
| Forged payment confirmations | HMAC-signed webhooks with timestamp tolerance, provider event de-dup, amount/currency check; redirects never mark paid | payments |
| Brute-force login | per IP+account limit (10/min, all attempts); per-account limit on **failures** from any IP (20/15 min; unknown emails limited identically); per-user limit on failed current-password checks (5/15 min); argon2id with pinned RFC 9106 parameters (t=3, m=64 MiB, p=4); constant-time dummy hash for unknown emails; one error code/message for unknown, wrong-password and deactivated | identity |
| Weak passwords | ≥10 chars, ≤256 chars, ≥4 distinct characters, offline common-password denylist, must not equal the email or its mailbox; new password must differ from the current one; admin reset forces change at next login (UI) | identity |
| Onboarding abuse | `POST /onboarding` returns 404 unless `SMARTSERVE_BOOTSTRAP_TOKEN` is set; constant-time byte comparison; 5 failed tokens per IP per 15 min; production refuses tokens shorter than 32 chars or `dev-`/`test-` prefixed | apps/api onboarding, shared_kernel.config |
| XSS / clickjacking | React escaping, no `dangerouslySetInnerHTML`, special instructions sanitised and length-capped; API sends `Content-Security-Policy: default-src 'none'; frame-ancestors 'none'`, `X-Frame-Options: DENY`, `nosniff`, `no-referrer`, `no-store`, COOP; HSTS when `cookie_secure` | web, kitchen, apps/api main |
| Cross-origin reads | no CORS middleware: the web app is same-origin through the Next.js `/api` proxy, so browsers never receive `Access-Control-Allow-*` for foreign origins | apps/api, apps/web |
| SQL injection | SQLAlchemy parameterised queries only (bandit clean) | all |
| Resource exhaustion | request bodies > `max_request_body_bytes` (1 MiB) ⇒ 413 (declared or streamed); rate-limiter memory bounded (idle-key sweep + key cap) | apps/api main, shared_kernel.ratelimit |
| Information leakage in errors | unhandled exceptions ⇒ generic `INTERNAL_ERROR` envelope with correlation id only; validation errors never echo input values; malformed headers (non-ASCII CSRF/bootstrap tokens, `If-Match`) ⇒ 4xx, not 500 | apps/api main, identity, restaurants |
| Secrets in source | env-based config; `.env` git-ignored and never committed (history checked); production refuses: dev/short secret key, fake payments, non-Secure cookies, non-https web URL, dev database URL, weak bootstrap token; OpenAPI/Swagger not served in production | shared_kernel.config, apps/api main |
| Sensitive data in events/logs | event payload rules (no card data, minimal PII); structured logs with correlation id; log handler redacts JWTs, bearer values, argon2 hashes, `password/secret/token=` pairs, sensitive `ctx` keys and email mailboxes, including in exception text | contracts, shared_kernel.logging |
| Repudiation of financial actions | append-only `platform_audit_log` for refunds, manual payments, discounts, cancels, user/role changes, password resets/changes | shared_kernel.audit |

## Verification (QA workstream A, 2026-12-04)

| Check | Result |
|---|---|
| `pip-audit` on `uv export` of the lock file (142 pkgs) | no known vulnerabilities |
| `pnpm audit --prod` and `pnpm audit` (apps/web) | no known vulnerabilities |
| `bandit -r modules packages apps` | 0 high/medium; low = `assert` (identity's removed), jitter `random`, token-type labels |
| Secret scan (tracked files + full git history) | only documented dev placeholders (`.env.example`, compose/CI Postgres) |
| Route auth coverage | every API route has a staff or table-session dependency except an explicit, reviewed allow-list (`test_every_route_has_an_auth_dependency`) |
| Regression tests | `modules/identity/tests/unit/test_security_unit.py`, `modules/identity/tests/api/test_security_api.py`, `modules/restaurants/tests/api/test_restaurants_security.py` |

## Residual risks and known gaps before public launch
- **Single-instance state.** Rate limiters and the realtime broker are in-process. Use a
  Redis-backed limiter and LISTEN/NOTIFY fan-out before scaling horizontally.
- **Client IP behind proxies.** Limits keyed by IP rely on uvicorn's proxy-header handling
  (`--forwarded-allow-ips` must list only the Next.js/reverse proxy). Misconfigured, all
  users share one IP and per-IP limits apply to everyone together. The per-account limits do
  not depend on IP.
- **Account lockout DoS.** The per-account failure limit lets an attacker block logins for
  one account for up to 15 minutes. Accepted as a trade-off against distributed guessing.
  Admins can still reset that user's password.
- **`must_change_password` is enforced only in the UI.** The API does not yet refuse other
  calls until the temporary password is changed (needs a test-fixture change; tracked by the lead).
- **Logout clears cookies only.** A copied bearer token stays valid until expiry (≤12 h) unless
  the user runs logout-all or is deactivated. Server-side per-token revocation is a follow-up.
- **Global email uniqueness.** An admin creating a user can learn that an email is already
  registered in some tenant (`EMAIL_TAKEN`). Accepted: login is tenant-less by email.
- **Double-submit CSRF cookies are not `__Host-` prefixed.** A compromised sibling subdomain
  could plant a CSRF cookie. Use `__Host-` names once the web client is updated.
- **No breached-password service or MFA** for staff, and no self-service password-reset email
  (admin reset only).
- Oversized requests that declare `Content-Length` get Starlette's plain-text 413, not the JSON
  error envelope.
- Dependency scanning in CI is report-only and audits the wrong environment until the CI fix
  in the QA report is applied.
- A security review and penetration test are required before public launch (CLAUDE.md §10).
