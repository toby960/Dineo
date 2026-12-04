# SmartServe AI

Restaurant operations platform: QR ordering, kitchen display, table lifecycle, billing,
payments, staff tasks, notifications and reporting. Modular monolith (see
`docs/architecture/SYSTEM_ARCHITECTURE.md`). Product contract: `CLAUDE.md`.

## Quick start

Prerequisites: Docker, Python 3.12 + [uv](https://docs.astral.sh/uv/), Node 22+ and pnpm.

```bash
cp .env.example .env
make db-up          # Postgres 16 on localhost:55432
make install
make migrate
make api            # http://localhost:8000/api/docs   (terminal 1)
make web            # http://localhost:3000             (terminal 2)
make seed           # needs the API: demo restaurant, staff, menu, tables T1–T8 (prints QR URLs)
```

Demo logins (local only, synthetic data), at http://localhost:3000/login:

| Role | Email | Password |
|---|---|---|
| admin | admin@demo-bistro.example | DemoAdmin#2026 |
| manager | manager@demo-bistro.example | DemoManager#2026 |
| kitchen | kitchen@demo-bistro.example | DemoKitchen#2026 |
| server | server@demo-bistro.example | DemoServer#2026 |
| cashier | cashier@demo-bistro.example | DemoCashier#2026 |

Staff created by an admin get a temporary password and must set their own on first sign-in
(the API enforces this). The seed completes that step for the demo accounts above.

Guests open a table by visiting a printed QR URL (`/t/<token>`). Payments use the
built-in fake provider (`/fake-pay/<ref>`); no real cards are involved.

## Quality gates

```bash
make check          # ruff + mypy + pytest (isolated test DB per run)
make e2e            # Playwright: every screen, desktop + mobile (needs api + web running)
uv run python -m tests.load --quick   # load smoke against a running API (see tests/load/README.md)
```

QA plan and results: `docs/testing/QA_PLAN.md`, `docs/testing/QA_REPORT.md`,
`docs/testing/LOAD_TEST_REPORT.md`. Operations (backups, migrations, proxy setup):
`docs/operations/RUNBOOK.md`.

## Layout

| Path | What |
|---|---|
| `packages/shared_kernel` | technical primitives: db, money, errors, outbox/inbox, audit, idempotency, tokens, realtime |
| `packages/contracts` | versioned event payloads, permissions and roles |
| `modules/*` | bounded contexts; import each other only via `public.py` |
| `apps/api` | FastAPI app factory, onboarding, SSE, migrations |
| `apps/worker` | outbox dispatcher + periodic jobs |
| `apps/web` | Next.js UI: customer `/t/[token]`, `/kitchen`, `/staff`, `/admin` |
| `docs/` | architecture, ADRs, event & module catalogs, runbook, security, testing |

Plan and status: `docs/architecture/IMPLEMENTATION_PLAN.md`.
