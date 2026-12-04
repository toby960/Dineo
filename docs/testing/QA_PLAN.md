# SmartServe AI: Release 1 QA Plan (pre-production)

Status: active · Owner: lead QA/integrator · Created 2026-12-04

Goal: find and fix every defect, gap and risk that would block a production pilot
(CLAUDE.md §2 "Pilot" profile: 1 location, 5–30 tables, 25–100 concurrent sessions).
Result is recorded in `docs/testing/QA_REPORT.md`.

## Exit criteria (production-readiness gate)

1. No open Critical/High defects. Medium defects either fixed or accepted with a written reason.
2. Backend: full suite green, ruff + mypy clean; every endpoint has auth, wrong-tenant,
   invalid-input and idempotency coverage where CLAUDE.md §12.3 requires it.
3. Financial correctness: bill totals, tax, service charge, tips, split/partial payments,
   refunds and reconciliation proven by property/edge tests; no double charge or double
   settlement under concurrency or duplicate webhooks.
4. Migrations: apply from empty, downgrade→upgrade round trip, no model drift, backup and
   restore drill documented and executed.
5. Security: dependency audits (Python + JS) with no known exploitable High/Critical;
   static analysis clean or triaged; OWASP-style review of authN/Z, CSRF, XSS, injection,
   token handling, rate limits, headers, secrets, PII in logs/events.
6. UI: every screen exercised in Playwright on desktop and mobile; empty, loading, error
   and offline states; accessibility (axe) with no serious/critical violations.
7. Load: Pilot profile measured with p50/p95/p99, error rate, DB connections; results
   documented. No capacity is claimed beyond what was measured.
8. AI: Release 1 contains **no AI decision-making**. Deterministic "decisions"
   (routing, task creation, state transitions, totals) are covered above. An AI
   readiness review defines the guardrails and evaluation gates for Release 2.

## Severity

| Level | Meaning |
|---|---|
| Critical | money wrong, cross-tenant leak, auth bypass, data loss, false payment success |
| High | a core journey breaks, or an unhandled 5xx on a reachable input, or a security weakness that can be exploited |
| Medium | wrong state in an edge case, missing validation, poor recovery, accessibility blocker |
| Low | cosmetic, copy, minor UX |

## Workstreams and ownership (parallel agents fix only inside their scope)

| WS | Scope | Owns (may edit) |
|---|---|---|
| A Security & dependencies | pip-audit, pnpm audit, bandit, secret scan; authN/Z, tokens, CSRF, rate limiting, headers, CORS, PII in logs | `modules/identity`, `modules/restaurants`, `packages/shared_kernel/{tokens,ratelimit,config,logging}.py`, `apps/api/smartserve_api/{main,onboarding}.py`, `pyproject.toml`, `uv.lock`, `docs/security/` |
| B Financial core | ordering, billing, payments: money/tax/tip math, splits, refunds, webhooks, idempotency races, concurrency, state machines | `modules/ordering`, `modules/billing`, `modules/payments` |
| C Operations modules | menu, tables/QR, kitchen, tasks, notifications, analytics: validation, lifecycle edges, event duplication/out-of-order, report metric correctness | `modules/menu`, `modules/tables`, `modules/kitchen`, `modules/tasks`, `modules/notifications`, `modules/analytics` |
| D Database & migrations | from-empty, downgrade/upgrade round trip, drift, constraints, index review (EXPLAIN on hot queries), outbox/dispatcher under failure, backup/restore drill, pool settings | `tests/test_migrations.py`, new `tests/db/`, `packages/shared_kernel/{db,dispatcher,events,jobs}.py`, `packages/shared_kernel/migrations`, `apps/worker`, `docs/operations/` |
| E UI / frontend | every screen, desktop + mobile, a11y (axe), error/empty/offline states, XSS rendering, SSE reconnect | `apps/web/**` |
| F Load & integration | async load harness (no new deps), Pilot profile scenarios, cross-module journey under load | new `tests/load/`, `docs/testing/LOAD_TEST_REPORT.md` |
| Lead | triage, cross-scope fixes, contracts, AI readiness review, final regression + report | `packages/contracts`, `apps/api/smartserve_api/{realtime,modules,migrate}.py`, `tests/e2e`, docs |

Rules: agents do not commit; they report findings (severity, repro, fix, test) and any
needed change outside their scope to the lead. Each agent uses its own databases and
ports (`smartserve-pg` on :55432; API/web ports per agent) so runs never collide.

## Edge-case checklist (seed for all workstreams)

- Duplicate / concurrent submits with the same and different idempotency keys.
- Same key, different body → conflict, not silent replay.
- Item becomes unavailable or price changes between cart and submit.
- Modifier min/max, required groups, zero/negative/huge quantity, very long instructions, emoji/RTL/HTML in text.
- Tax rounding at half-cents; service charge + tip + discount ordering; zero-amount bills.
- Partial payment, overpayment, two concurrent payments for the last balance, refund > paid.
- Webhook: bad signature, replay, out-of-order (failed after succeeded), unknown payment ref, arrives before redirect.
- Table session: expired/rotated token, closed session reuse, two devices, table moved to OUT_OF_SERVICE mid-order.
- Kitchen: bump/recall races, item ready twice, cancelled order with items in prep.
- Tasks: claim by two staff at once, complete twice, reassign to deactivated user.
- Identity: deactivated user's live token, role downgrade, password reset token reuse, login brute force.
- Tenant B IDs used with Tenant A credentials on every route.
- Time: location timezone vs UTC day boundaries in reports, DST change.
- Outage: DB restart, provider outage, notification failure, worker crash mid-dispatch.
