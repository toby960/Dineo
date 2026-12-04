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
| Staff privilege misuse | Role→permission matrix (`contracts/permissions.py`), server-side check on every route, location-scoped memberships, only admins grant admin | identity |
| Session theft / stale sessions | httpOnly SameSite=Lax cookies, short TTL, `token_version` revocation on logout-all / deactivate / role or password change | identity, ADR-0006 |
| CSRF | double-submit token on cookie-authenticated unsafe methods | identity, tables |
| QR enumeration / table takeover | ≥256-bit random tokens, no sequential ids, rate limits on scans, rotation, joining policy, customer tokens bound to an OPEN session | tables |
| Tampered prices/totals | server recomputes from published menu; request schemas reject price fields | ordering, billing |
| Duplicate orders/payments | Idempotency-Key with request fingerprint; unique constraints; inbox de-dup | shared_kernel, ordering, payments |
| Forged payment confirmations | HMAC-signed webhooks with timestamp tolerance, provider event de-dup, amount/currency check; redirects never mark paid | payments |
| Brute-force login | per IP+email rate limit, argon2id, constant-time dummy hash | identity |
| XSS | React escaping, no `dangerouslySetInnerHTML`, special instructions sanitised and length-capped, security headers | web, kitchen |
| SQL injection | SQLAlchemy parameterised queries only | all |
| Secrets in source | env-based config; `.env` git-ignored; production refuses dev secret and fake payments | shared_kernel.config |
| Sensitive data in events/logs | event payload rules (no card data, minimal PII); structured logs with correlation id only | contracts, logging |
| Repudiation of financial actions | append-only `platform_audit_log` for refunds, manual payments, discounts, cancels, user/role changes | shared_kernel.audit |

## Known gaps before public launch
- Rate limiter and realtime broker are in-process (single API instance). Use Redis-backed
  limiter and LISTEN/NOTIFY fan-out before scaling horizontally.
- No MFA for staff; no self-service password reset email (admin reset only).
- Dependency scanning is report-only in CI until triaged.
- A security review and penetration test are required before public launch (CLAUDE.md §10).
