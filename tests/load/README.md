# Load harness (QA workstream F)

An async load generator for SmartServe built only on `httpx`, `asyncio`, the stdlib, and
`psycopg` (already a project dependency, used for read-only DB sampling and checks). It drives
the **public HTTP API**, the same way `tests/e2e/test_journey.py` and `scripts/seed_demo.py` do.
Results and analysis live in `docs/testing/LOAD_TEST_REPORT.md`.

## What it does

1. **World setup through the API.** It calls `POST /onboarding` to create one tenant, then
   `POST /locations` for each extra location. Every location gets the demo menu reused from
   `scripts/seed_demo.py` (13 items, 3 modifier groups, 3 stations), 8.875% tax, auto
   acceptance, and T tables with QR tokens. Each run creates a new tenant (`run_id`), so you
   can re-run against the same database.
2. **Virtual actors** (`actors.py`):
   - Guest devices. Each device has its own `X-Forwarded-For` IP, as phones behind a proxy
     would.
   - A kitchen bot that polls the KDS, then starts tickets and marks them ready.
   - A floor-staff bot that works the task queue: serve, vacate, clean, complete.
   - KDS screens on SSE. They behave like `apps/web/src/lib/live.ts`: a hint triggers a
     snapshot fetch after a 150 ms debounce, with a periodic fallback refresh.
   - Customer SSE pages.
   - Manager dashboards that poll the reports and lists.
   - A full-journey table party: scan, browse, order in 1-2 rounds, wait for service, bill,
     pay with the fake provider, then wait for clearance and cleaning.
3. **Measurement** (`metrics.py`):
   - Per-endpoint count, rps, p50/p95/p99/max, error count and status codes.
   - Custom latencies: submit to KDS screen, and submit to SSE hint.
   - Every 1-2 s, a sampler records:
     - `pg_stat_activity` connections for the database (total, active, idle in transaction).
     - Undispatched outbox rows and the age of the oldest one.
     - The dead-letter count.
     - `%CPU` and RSS of the API (the listening pid plus its uvicorn worker children, via `ps`)
       and of an optional separate worker.
4. **Correctness checks** (`verify.py`), run at the end against the database:
   - Every order has kitchen tickets, and every order item is routed.
   - Order numbers are unique.
   - `payment.succeeded` is emitted once per payment, and each bill has at most one succeeded
     payment.
   - The bill ledger is consistent: paid equals the sum of applied payments, and a settled
     bill has paid equal to total.
   - No webhook event is stuck in `processing`.
   - Final table states and open tasks are reported.
   - There are no dead letters, and the outbox has drained.
   - The `/reports/payments` amount, tips and settled-bill count match the database.

## Scenarios

| id | what |
|---|---|
| s1 | Menu browsing. `sessions` devices scan QR codes, then browse the menu, session, orders and bill preview with 1-4 s think time. |
| s2 | Concurrent cart submissions. Every device submits at the same instant (barrier), and 10% fire a same-key duplicate. Two rounds. |
| s3 | Peak burst. Every table submits 1-2 orders within `burst_window_s` (30 s). The harness measures how long the outbox takes to drain and whether every order got tickets. |
| s4 | KDS. N SSE screens per location, plus an SSE connection per guest device, while orders flow and the kitchen and floor bots work. It measures submit to first screen showing the ticket. |
| s5 | Payment webhook burst. It serves everything, then creates every bill and payment at once. Per payment it sends the hosted-page completion (event A), 3 concurrent copies of a self-signed event B, and a late replay of B. It verifies exactly one settlement per bill and checks the reports. All tables are then cleared and cleaned. |
| s6 | Manager dashboard. 2 managers per location poll reports and lists (1-3 s think time) while a third of the tables run full journeys. |
| s7 | Soak. Every table loops the full journey for `soak_s` (360 s by default), with KDS screens, dashboards and both bots running. |
| stepup | Knee search. Closed-loop devices with 0.5-1.5 s think time send a mix of 70% menu, 10% session, 10% order list and 10% order submit. The device count steps up until p95 goes over 1 s or errors go over 1%. |

Profiles (`scenarios.py`): `quick` (1 location x 6 tables, 12 devices), `pilot` (1 x 30,
100 devices), `small` (3 x 60, 250 devices). `stepup` uses 3 x 60 tables by default.

## Running

The harness needs an API with fake payments and the bootstrap token enabled. Use your own
database and port, never the shared dev ones.

```bash
# 1. database (own DB on the dev container)
docker exec smartserve-pg createdb -U smartserve smartserve_load
export PYTHONPATH=.:packages:apps/api:apps/worker
export SMARTSERVE_DATABASE_URL=postgresql+psycopg://smartserve:smartserve@localhost:55432/smartserve_load
uv run python -m smartserve_api.migrate upgrade heads

# 2. API, production-like: no --reload, JSON logs, background (not inline) dispatch
export SMARTSERVE_ENVIRONMENT=staging SMARTSERVE_LOG_JSON=true \
       SMARTSERVE_EVENT_DISPATCH=worker SMARTSERVE_BACKGROUND_DISPATCH=true \
       SMARTSERVE_SECRET_KEY=load-test-secret-key-6f1c2a9e8b7d4c3f2a1b0c9d8e7f6a5b \
       SMARTSERVE_BOOTSTRAP_TOKEN=load-bootstrap-token SMARTSERVE_ENABLE_FAKE_PAYMENTS=true \
       SMARTSERVE_FAKE_PAYMENT_WEBHOOK_SECRET=load-webhook-secret
ulimit -n 10240
uv run uvicorn smartserve_api.main:create_app --factory --port 8100 --workers 1 --log-level warning &
#   (repeat a run with --workers 2; or BACKGROUND_DISPATCH=false + `python -m smartserve_worker.main`)

# 3. load (same env: it needs the bootstrap token, webhook secret and DB URL)
uv run python -m tests.load --quick                      # < 60 s smoke (CI)
uv run python -m tests.load --profile pilot --out pilot.json
uv run python -m tests.load --profile small --out small.json
uv run python -m tests.load --profile stepup --steps 50,100,200,400,600,800 --step-s 30
uv run python -m tests.load --profile pilot --scenarios s2,s5 --soak-s 120   # subset
uv run python -m tests.load --profile pilot --worker-pid <pid>               # also sample a worker
```

Exit code 0 means every correctness check passed and no 5xx was seen. Exit code 1 means a
check failed or a 5xx occurred. `--out` writes the full JSON, which includes per-endpoint
tables, resource samples, sample error bodies and the correctness check results.

### CI smoke

`--quick` takes about 50 s: 1 location, 6 tables and 12 devices. It runs s1-s5 and s7; s7
already includes the dashboards, so s6 is skipped. It exercises every code path above,
including duplicate webhooks and the full clear/clean cycle, and fails on any 5xx or broken
invariant. It is a functional-under-concurrency gate. It is not a performance measurement.

## Notes and limits

- **Rate limits.**
  - QR scans are limited per client IP. The harness gives every device its own
    `X-Forwarded-For`, which uvicorn trusts from 127.0.0.1 by default (`--forwarded-allow-ips`).
  - Rate limits are hard-coded (`modules/tables/api/routes.py`,
    `modules/identity/api/routes.py`) and cannot be raised through configuration. The harness
    does not try to raise them.
  - The limiter is in-process, so with `--workers 2` each limit is effectively doubled.
- **Staff identity.** All staff actions use the tenant admin's bearer token. The load profile
  is unaffected, but per-role permission checks are not exercised here.
- **Measurement noise.** The harness, the API and Postgres share one machine, so the
  harness's own CPU use competes with the server.
- **Report data volume.** Report latency is measured only at the data volume the run itself
  creates, which is hundreds to low thousands of orders on the current business day.
