# System Architecture

## Shape

A **modular monolith** (ADR-0001): one FastAPI process (`apps/api`), one
optional worker process (`apps/worker`), one PostgreSQL database, one
Next.js web app (`apps/web`).

```
apps/web (Next.js)  ──/api/v1/* rewrite──▶  apps/api (FastAPI)
                                               │ mounts module routers
            ┌──────────────┬──────────┬────────┴──┬──────────┬───────────┐
         identity    restaurants    menu      tables    ordering   kitchen ...
            └──────────────┴──────────┴─────┬─────┴──────────┴───────────┘
                                   shared_kernel (outbox, inbox, audit,
                                   idempotency, tokens, money, errors)
                                            │
                                        PostgreSQL
```

## Code layout

```
packages/shared_kernel   technical primitives only (no business logic)
packages/contracts       event payload schemas, permissions (versioned)
modules/<name>/          one bounded context each
  public.py              THE ONLY importable surface for other modules
  domain/ application/ infrastructure/ api/ tests/ README.md
  migrations/            Alembic versions, branch label = module name
apps/api                 app factory, middleware, module registry, SSE
apps/worker              outbox dispatcher loop
apps/web                 Next.js UI (customer, staff, kitchen, admin)
```

## Module registration

Each module exposes in `public.py`:

```python
def register(registry: ModuleRegistry) -> None:
    registry.add_router(router)  # FastAPI APIRouter
    registry.subscribe("order.submitted.v1", "kitchen.create_ticket", handler)
```

`apps/api/smartserve_api/modules.py` lists enabled modules in order.

## Events

- Producers call `shared_kernel.events.publish(session, envelope)` inside
  the same DB transaction as the aggregate change (transactional outbox).
- The dispatcher reads undispatched outbox rows in order, and for every
  subscribed consumer runs the handler in its own transaction together with
  an inbox row `(consumer, event_id)`. Duplicate delivery is a no-op.
- Failures increase `attempts`; after `max_attempts` the delivery is
  dead-lettered (`platform_dead_letters`) and an error is logged.
- In tests and local dev `EVENT_DISPATCH=inline` drains the outbox after
  each HTTP request so flows are deterministic. Production runs the worker.
- Every dispatched event is also pushed to the in-process realtime broker
  which fans out to SSE clients (`GET /api/v1/realtime/stream`). SSE
  messages are invalidation hints; clients re-fetch authoritative REST
  snapshots (KDS reconnect/resync rule).

## Authentication

- Staff: email + password (argon2id). Login sets an httpOnly `ss_staff`
  cookie holding a signed token and a readable `ss_csrf` cookie. Unsafe
  methods authenticated by cookie must send `X-CSRF-Token` matching the
  cookie (double-submit). `Authorization: Bearer <token>` is also accepted
  (tests, tooling) and needs no CSRF header.
- Customers: scanning a QR (`POST /api/v1/tables/qr/{token}/sessions`)
  opens or joins a table session and returns a signed customer token in an
  httpOnly `ss_table` cookie (and in the body for non-browser clients,
  sent back as `X-Table-Session`). Tenant/location/table come from the
  token, never from the request body.
- Authorization is server-side on every route via dependencies:
  `require_staff(Permission.X)` (identity.public) and
  `require_table_session()` (tables.public).

## Tenancy

Every tenant-owned row has `tenant_id` and, where relevant, `location_id`.
Repositories take an explicit `tenant_id` and always filter by it. Wrong
tenant ⇒ 404 (not 403) so existence is not leaked.

## Money

Integer minor units + ISO currency (`shared_kernel.money.Money`). Percent
rates are `Decimal` in basis points of precision; rounding ROUND_HALF_UP at
line level, documented in billing README.

## Time

All timestamps `timestamptz` in UTC via `shared_kernel.clock`. Rendering
uses the location timezone from restaurants settings.
