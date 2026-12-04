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
make seed           # demo restaurant, staff users, menu, tables (prints logins + QR URLs)
make api            # http://localhost:8000/api/docs
make web            # http://localhost:3000
```

## Quality gates

```bash
make check          # ruff + mypy + pytest (isolated test DB per run)
make e2e            # Playwright end-to-end journey (needs api + web running)
```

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
