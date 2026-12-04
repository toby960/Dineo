# SmartServe AI: Implementation Plan

Status: active · Owner: lead architect/integrator · Created 2026-12-04

This plan turns `CLAUDE.md` into an ordered delivery sequence. Scope of
this plan is **Release 1 (Operational MVP)**. Releases 2–4 (AI assistant,
inventory/procurement, forecasting/anomaly audit) start only after the
Release 1 vertical slice passes its end-to-end suite (CLAUDE.md §18 Task 4).

## Phase 0 — Reconnaissance (done)

Repository contained only `CLAUDE.md` and the business concept document.
No existing code, so the greenfield stack from CLAUDE.md §5 applies
(see ADR-0001..0006).

## Phase 1 — Foundation (lead, sequential)

1. Repo skeleton, `pyproject.toml`, ruff, mypy, pytest, docker-compose,
   Makefile, CI workflow.
2. `packages/shared_kernel`: ids, clock, money, error envelope, DB base and
   sessions, event envelope, transactional outbox, inbox/idempotent
   dispatcher, audit log, idempotency-key store, signed tokens, logging
   with correlation IDs, realtime broker.
3. `packages/contracts`: versioned event payload schemas, permission
   catalogue, role→permission defaults.
4. `apps/api`: FastAPI app factory, module registry, health checks,
   error handlers, correlation-id middleware, SSE endpoint.
5. `modules/identity` (users, tenants, locations, memberships, roles,
   login, staff auth dependency) and `modules/restaurants` (location
   settings: currency, timezone, tax, service charge, tips, workflow
   policies). Everything depends on these.
6. Test infrastructure: per-run isolated Postgres database, migrations
   from empty DB, tenant-isolation fixtures, module-boundary import test.
7. Public-interface stubs (`public.py`) for menu and tables so dependants
   can start in parallel.

Gate: lint + mypy + tests green.

## Phase 2 — Wave 1 backend modules (parallel agents)

| Agent | Modules | Depends on |
|---|---|---|
| B | `menu`, `tables` | identity, restaurants |
| C | `ordering`, `billing` | menu.public, tables.public, restaurants.public (fakes allowed until B lands) |
| D | `payments` (+ fake provider adapter) | billing events only |
| E | `kitchen`, `tasks` | events only |
| G | `notifications`, `analytics` | events only |

Each agent: owns only its module directories, writes Alembic migrations in
its own branch label, ships unit + integration + API + contract tests and a
README, and reports results. Agents never edit `shared_kernel`, `contracts`,
`apps/api` or another module; contract gaps are reported to the lead.

Gate per module: its tests pass in isolation **and** the full suite passes
after merge. Lead fixes integration issues before the next wave.

## Phase 3 — Integration (lead)

Wire every module into the app, run the backend end-to-end journey test
(CLAUDE.md §12.5 steps 1–13, API level) and failure tests (§12.6).

## Phase 4 — Frontend (agent H, then lead review)

Single Next.js app `apps/web` (ADR-0005) with customer, kitchen, staff and
admin areas. Typed API client generated from the OpenAPI schema.
Playwright E2E over the full journey against the real backend.

## Phase 5 — Hardening

Security review pass, runbook, load-test harness skeleton, docs.

## Later releases (not started by this plan)

Release 2 AI assistant · Release 3 inventory/procurement · Release 4
forecasting/anomaly/audit. Module folders are reserved but not created.

## Working rules for agents

- Read `CLAUDE.md`, `docs/architecture/*` and your module's section of
  `MODULE_CATALOG.md` first.
- Import other modules only via `modules.<name>.public`; never their
  `domain`, `application`, `infrastructure` or `api` packages. Enforced by
  `tests/test_module_boundaries.py`.
- No cross-module foreign keys. Reference other modules' aggregates by UUID.
- Tables are prefixed with the module name (`menu_items`, `ordering_orders`).
- Run `make test-module M=<name>` and `make lint` before reporting.

## Status (2026-12-04)

| Phase | State |
|---|---|
| 0 Reconnaissance | done |
| 1 Foundation (shared kernel, contracts, identity, restaurants, API shell, test infra) | done |
| 2 Wave 1: menu, tables, kitchen, tasks, payments, notifications, analytics | done, verified by lead |
| 2 Wave 2: ordering, billing | done, verified by lead |
| 3 Integration: all modules enabled; backend E2E journey (§12.5 steps 1–13) and resilience / tenant-isolation tests (§12.6) | done — `tests/e2e` |
| 4 Frontend (`apps/web`): guest, kitchen, staff, admin; Playwright journey | done — verified on a fresh stack |
| 5 Hardening (load-test harness, security review, backups) | not started |

Backend suite: 388 tests green (ruff, ruff format, mypy clean). Web: eslint + tsc clean,
vitest 26/26, production build OK, Playwright 2/2 (full journey + unknown QR) against a real API.

## Known gaps / backlog (before pilot)

- Allergen/dietary code list is duplicated in the web app (`lib/menu-codes.ts`); expose an endpoint.
- Tasks show user IDs, not staff names (needs an identity name-lookup read model).
- Login does not redirect by role (kitchen users land on the staff home).
- `payment_timing = before_preparation` is not supported yet; only pay-after-dining.
- Rate limiter and SSE broker are in-process: single API instance only until moved to Redis.
- No idle table-session expiry job; no menu availability schedules.
- No load-test harness yet (Phase 5); no capacity claims are made.
