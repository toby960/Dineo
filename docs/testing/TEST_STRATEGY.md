# Test Strategy

| Layer | Tooling | Location |
|---|---|---|
| Unit (domain rules, money, state machines, policies) | pytest | `modules/*/tests/unit`, `packages/shared_kernel/tests` |
| Integration (real PostgreSQL, outbox/inbox, idempotency, migrations) | pytest + isolated DB per run | `packages/shared_kernel/tests`, `tests/test_migrations.py` |
| API (auth, permissions, tenant isolation, validation, idempotency) | FastAPI TestClient | `modules/*/tests/api` |
| Contract (event schemas, public interfaces, boundaries) | pytest | `tests/test_contracts.py`, `tests/test_module_boundaries.py` |
| End-to-end backend journey (CLAUDE.md §12.5) + resilience (§12.6) | pytest | `tests/e2e` |
| Frontend unit | vitest + Testing Library | `apps/web/src/**/*.test.ts(x)` |
| Browser E2E | Playwright against real API + web | `apps/web/e2e` |

## Test data
Synthetic only (`example.com` emails, fake tenants). Every run creates a fresh database
`smartserve_test_<random>` (dropped afterwards; keep with `SMARTSERVE_KEEP_TEST_DB=1`),
migrated from empty, so migrations are tested on every run.

## Determinism
`SMARTSERVE_EVENT_DISPATCH=inline` drains the outbox after each write request; the
`dispatch` fixture drains on demand; `shared_kernel.clock.set_clock(FixedClock(...))`
controls time.

## Required per endpoint
401 unauthenticated · 403 missing permission · 404 wrong tenant/missing resource · 422
invalid schema · happy path · idempotent replay where applicable · no sensitive fields.

## Not yet covered
Load tests (§12.7) — harness to be added with representative datasets; AI evaluation (§12.8)
— Release 2.
