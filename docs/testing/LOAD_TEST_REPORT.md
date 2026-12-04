# SmartServe AI: Release 1 load test report (QA workstream F)

Status: first measurement · Date 2026-12-04 · Harness: `tests/load/` (see its README)

**Bottom line.** On the default configuration, the API returns HTTP 500s and stalls once
more than about 20 requests hit it at the same time. That is a burst a 30-table restaurant
produces, for example every table ordering at once or every KDS screen reconnecting together
(defect **LT-1**, High).

With the database pool raised by environment variables only (no code change, 40+10 per
process), the **Pilot profile passed every scenario**:
- 0 5xx.
- Every invariant held, including exactly-once settlement under duplicate webhooks.
- The 6-minute full-journey soak ran at 82 orders/min with p95 37 ms and p99 72 ms.

The **Small-operator profile (3 × 60 tables, 250 devices) did not pass** on one API process:
- The 250-device simultaneous submit still hits LT-1 (113 × 500).
- In the soak, KDS freshness degrades to p50 8.7 s and p95 15 s, because the in-process outbox
  dispatcher falls behind (LT-2).
- Money was still correct in every run.

These are laptop numbers. Section 7 lists what is **not** claimed.

## 1. Environment (not production hardware)

| Item | Value |
|---|---|
| Host | Apple M1 Pro laptop, 10 cores, 32 GB, macOS 27; shared with other agents' workloads during the run |
| Database | One `postgres:16-alpine` container (`smartserve-pg`, Docker Desktop VM, no tuning, `max_connections=100` shared with other QA agents). Own database `smartserve_load`, dropped afterwards |
| API | uvicorn 0.55, FastAPI 0.165, SQLAlchemy 2.1, psycopg 3.3, Python 3.12. `--workers 1` (and 2 where stated), no `--reload`, `--log-level warning`, `ulimit -n 10240` |
| Settings | `ENVIRONMENT=staging`, `LOG_JSON=true`, `EVENT_DISPATCH=worker` (no inline dispatch in requests), `BACKGROUND_DISPATCH=true` (the API process polls the outbox in a thread every 1 s) unless stated; fake payments on; non-default secret key |
| Pool | Default `SMARTSERVE_DB_POOL_SIZE=10`, `MAX_OVERFLOW=10`, `POOL_TIMEOUT_S=10`. "Pool 50" means `POOL_SIZE=40`, `MAX_OVERFLOW=10` via environment (no code change) |
| Code | Snapshot of the working tree at 2026-12-04 13:24 UTC, copied to a scratch directory. Other agents were editing the tree mid-run, and a half-edited module broke an early run. LT-1 was re-confirmed on the current tree at the end (section 5) |
| Harness | Same machine as the server. It competes for CPU and is not in an isolated network |
| OS limit | macOS `kern.ipc.somaxconn=128` caps the listen backlog. Bursts of more than about 250 new connections got `ConnectError` from the OS. This is an environment artifact, not a product defect (section 6) |

Rate limits: QR-scan, login and assistance limits are hard-coded in
`modules/tables/api/routes.py` and `modules/identity/api/routes.py`, so they **cannot be
raised through configuration**. They were not raised. Instead, each virtual device sends
its own `X-Forwarded-For`, as phones behind the production proxy would; uvicorn trusts that
header from 127.0.0.1 by default. Staff actions use the tenant admin token.

## 2. Method

The harness (`tests/load/`) is async and uses only httpx, asyncio, the stdlib and psycopg
(read-only sampling and checks).

**World setup.** Everything is created through the public API: `POST /onboarding`, extra
locations, the demo menu from `scripts/seed_demo.py` (13 items, 3 modifier groups, 3
stations), 8.875% tax, auto acceptance, and tables with QR codes.

**Virtual actors.**
- Guest devices, each with its own IP.
- A kitchen bot of 6 cooks per location that polls the KDS, then starts tickets and marks them
  ready after 2-6 s of preparation.
- A floor bot of 6 servers per location that serves, vacates, cleans and completes tasks.
- KDS screens on SSE, behaving like `apps/web/src/lib/live.ts`: a hint triggers a snapshot
  fetch after a 150 ms debounce, with a 10 s fallback refresh.
- Customer SSE pages.
- Manager dashboards.

**Sampling.** Every 2 s the harness records:
- Database connections in `pg_stat_activity`: total, active, and idle in transaction.
- The outbox backlog and the age of its oldest row.
- The dead-letter count.
- API process `%CPU` and RSS (`ps`), summed over uvicorn worker processes.

**End-of-run invariants** (`tests/load/verify.py`):
- Every order has kitchen tickets, and every order item is routed.
- Order numbers are unique.
- `payment.succeeded` is emitted once per payment, and each bill has at most one succeeded
  payment.
- The bill ledger is consistent: paid equals the sum of applied payments, and settled means
  paid equals total.
- No webhook event is stuck.
- Tables end `AVAILABLE` with no open tasks.
- There are no dead letters, and the outbox has drained.
- `/reports/payments` matches the database for amount, tips and settled-bill count.

**Scenarios.**

| id | What it does |
|---|---|
| S1 | Menu browsing with 1-4 s think time. |
| S2 | Every device submits at the same instant (barrier), and 10% also send a same-key duplicate. Two rounds. |
| S3 | Every table orders within 30 s. |
| S4 | KDS SSE screens and customer SSE pages while orders flow. |
| S5 | Serve everything, create every bill and payment at once, then send a webhook burst. Per payment: the hosted-page completion, 3 concurrent copies of a second signed event, and a late replay. |
| S6 | Manager dashboards and reports with background journeys. |
| S7 | Full-journey soak on every table for 360 s. |
| Step-up | Closed-loop devices (70% menu, 10% session, 10% order list, 10% submit) with think time 0.5-1.5 s. The device count steps up until p95 > 1 s or errors > 1%. |

## 3. Results

Columns: req = requests, rps = requests per second, err = all non-expected outcomes
including client-side `ConnectError`, conns = maximum database connections. Latencies are
client-side in ms. Expected business 409s, such as racing staff actions, are not errors.

### 3.1 Pilot profile, default pool (10+10), 1 worker: FAIL

| Scenario | req | rps | p50 | p95 | p99 | err | 5xx | conns |
|---|---|---|---|---|---|---|---|---|
| S1 browsing (100 devices) | 2,544 | 39.2 | 9.3 | 40.8 | 354 | 0 | 0 | 10 |
| S2 100 simultaneous submits ×2 | 223 | 9.6 | 1,370 | **11,452** | 11,592 | 40 | **40** | 20 |
| S3 burst (30 tables in 30 s) | 42 | 1.4 | 22.8 | 48.9 | 88.4 | 0 | 0 | 10 |
| S4 KDS + 100 SSE | 877 | 6.5 | **30,005** | 30,025 | 30,048 | 795 | **143** | 20 |
| S5 | aborted: the server was stalled | | | | | | | |

API log for the run: 1,865 × `QueuePool limit of size 10 overflow 10 reached, connection
timed out, timeout 10.00`, 53 × `idle-in-transaction timeout`, and 31 × `background dispatch
failed`. See LT-1.

### 3.2 Pilot profile, pool 50 (40+10), 1 worker: PASS

Setup took 1.3 s. Total run time was 695 s.

| Scenario | req | rps | p50 | p95 | p99 | err | 5xx | conns | outbox max / oldest | API CPU avg/max % | RSS MB |
|---|---|---|---|---|---|---|---|---|---|---|---|
| S1 browsing (100 devices) | 2,532 | 39.0 | 9.7 | 26.8 | 440 | 0 | 0 | 37 | 18 / 0.7 s | 14/21 | 180 |
| S2 100 simultaneous ×2 (+10% dup) | 220 | 19.3 | 911 | 1,456 | 1,635 | 0 | 0 | 41 | 304 / 4.5 s | 34/73 | 178 |
| S3 burst (30 tables / 30 s, 43 orders) | 43 | 1.4 | 38.3 | 61.2 | 89.1 | 0 | 0 | 41 | 9 / 0.7 s | 5/16 | 122 |
| S4 KDS (4 screens + 100 customer SSE) | 2,054 | 27.1 | 53.9 | 156 | 191 | 0 | 0 | 41 | 928 / 10.1 s | 56/119 | 146 |
| S5 webhook burst (30 bills, 150 webhooks) | 1,077 | 25.1 | 26.1 | 419 | 551 | 0 | 0 | 41 | 452 / 7.3 s | 25/98 | 149 |
| S6 dashboards (2 managers) | 608 | 10.1 | 18.9 | 49.6 | 70.4 | 0 | 0 | 40 | 35 / 1.5 s | 12/30 | 148 |
| S7 soak, 360 s, 30 tables | 10,488 | 25.6 | 15.5 | 37.5 | 71.6 | 0 | 0 | 41 | 113 / 1.9 s | 24/85 | 149 |

- **S2:** 200 orders; duplicate keys returned the same order every time; the outbox drained in
  1.3 s; 0 orders without tickets.
- **S4:** about 600 backlog tickets from S2 and S3 were worked through during this window,
  so the outbox lag reflects that backlog (see LT-2).
- **S5:** 30 of 30 bills were settled once and all 30 tables reached `PAID_AWAITING_CLEARANCE`.
  The payments report matched the expected amount and tips exactly. Clearing and cleaning all
  30 tables took 9 s.
- **S7:** 233 parties completed, with 492 orders (82/min). There were 0 party failures.

KDS freshness, from order submit until the screen's snapshot shows the ticket:

| Window | submit → hint p50 / p95 | submit → first screen p50 / p95 / max |
|---|---|---|
| S7 soak, steady state | 948 / 1,348 ms | 1,027 / 1,468 / 1,978 ms |
| S4, steady flow without backlog (separate run) | 801 / 1,238 ms | 844 / 1,386 / 1,690 ms |
| S4, draining the S2+S3 backlog | 1,051 / 8,781 ms | 1,280 / 8,898 / 9,234 ms |

The roughly 0.8-1 s floor is the dispatcher's 1 s poll interval.

Soak latency per endpoint (S7, Pilot, ms):

| Endpoint | n | p50 | p95 | p99 |
|---|---|---|---|---|
| GET /customer/menu | 480 | 10.1 | 66.0 | 116 |
| POST /tables/qr/{t}/sessions | 480 | 12.8 | 139 | 196 |
| POST /customer/orders | 492 | 26.6 | 51.3 | 63.7 |
| GET /customer/orders | 1,411 | 13.5 | 27.8 | 36.4 |
| POST /customer/bill | 233 | 21.2 | 41.6 | 47.5 |
| POST /customer/payments | 233 | 21.6 | 37.3 | 53.5 |
| POST /fake-provider/.../complete (includes the webhook) | 233 | 14.5 | 24.0 | 26.6 |
| GET /kitchen/tickets (KDS) | 1,222 | 14.6 | 25.1 | 55.1 |
| POST /kitchen/tickets/{id}/start | 924 | 22.4 | 44.1 | 58.5 |
| POST /orders/{id}/serve | 498 | 19.2 | 37.3 | 52.8 |
| POST /tables/{id}/vacate | 233 | 20.3 | 43.8 | 60.2 |
| Reports and lists in S6 (sales, items, service-times, payments, reconciliation, orders, bills, tables) | 2-10 each | 16-51 | 16-76 | — |

Correctness checks at the end of the run all passed:
- 822 orders, 0 without tickets, 0 unrouted items, 0 duplicate numbers.
- 273 payments with 0 double-succeeded and 0 double-applied.
- Webhook events: 273 succeeded and 30 `already_succeeded`. Same-event replays were deduped
  before reaching the handler.
- 30 of 30 tables `AVAILABLE`, 0 open tasks, 0 dead letters, and the outbox drained.
- The payments report matched the database: amount 3,735,287, tips 479,645, 273 bills
  settled.

### 3.3 Small-operator profile (3 locations × 60 tables, 250 devices), pool 50, 1 worker: FAIL

Total run time was 1,324 s.

| Scenario | req | rps | p50 | p95 | p99 | err | 5xx | conns | outbox max / oldest | API CPU avg/max % |
|---|---|---|---|---|---|---|---|---|---|---|
| S1 browsing (250 devices) | 5,430 | 83.5 | 13.3 | 2,332 | 3,493 | 57 ¹ | 0 | 40 | 122 / 1.7 s | 26/58 |
| S2 250 simultaneous ×2 | 549 | 12.3 | 1,713 | **21,382** | 21,542 | 188 | **113** | 50 | 557 / 24.7 s | 19/131 |
| S3 burst (180 tables / 30 s, 237 orders) | 237 | 7.6 | 29.5 | 61.0 | 79.5 | 0 | 0 | 41 | 81 / 2.0 s | 18/42 |
| S4 KDS (18 screens + 250 customer SSE) | 5,128 | 57.4 | 355 | 670 | 948 | 0 | 0 | 40 | **4,293 / 49.9 s** | 105/130 |
| S5 webhook burst (180 bills, 895 webhooks) | 8,895 | 21.1 | 714 | 4,097 | 8,294 | 61 ¹ | 0 | 50 | 3,859 / 33 s | 15/136 |
| S6 dashboards (6 managers) | 2,734 | 45.6 | 15.1 | 226 | 557 | 1 ² | 0 | 40 | 264 / 2.2 s | 34/62 |
| S7 soak, 360 s, 180 tables | 52,417 | 85.8 | 34.9 | 253 | 1,530 | 12 ² | 0 | 45 | **1,691 / 17.7 s** | 68/129 |

Footnotes:
- ¹ Mostly client `ConnectError` from the macOS listen backlog (`somaxconn` 128) during bursts
  of new connections.
- ² Harness artifact, since fixed. The S6 version used here cancelled background parties
  mid-payment, which left 1 table in `PAYMENT_PENDING`. That caused 9 × 409
  `TABLE_NOT_AVAILABLE` and 1 × 401 in the following soak. S6 now lets parties finish.

KDS freshness:
- S7 soak: submit to first screen p50 **8.7 s**, p95 **15.2 s**, max 17.0 s.
- S4: p50 36 s and p95 47 s. 256 of 308 orders were never shown on any screen within the
  window (LT-2).

Soak throughput was 705 parties and 1,412 orders (235 orders/min). The slowest soak
endpoints (p95) were:
- `POST /tables/qr/{t}/sessions` 4.5 s.
- `GET /customer/menu` 2.6 s.
- `POST /tables/{id}/vacate` 0.48 s.

The process was CPU-saturated (about one core) while the dispatcher thread competed for the
GIL.

Correctness still held:
- 2,414 orders, all with tickets.
- 937 payments settled exactly once, with 175 duplicate webhook events absorbed.
- The ledger was consistent, the reports matched the database for every location, and there
  were 0 dead letters.

### 3.4 Step-up (knee), 3 locations × 60 tables

| Config | devices | rps | p50 | p95 | p99 | err % | 5xx | conns | idle-in-tx max | CPU % |
|---|---|---|---|---|---|---|---|---|---|---|
| 1 worker, pool 50 | 50 | 49.7 | 11.3 | 34.7 | 199 | 0 | 0 | 40 | 3 | 25 |
| 1 worker, pool 50 | 100 | 96.6 | 11.3 | 348 | 651 | 0 | 0 | 40 | 4 | 49 |
| 1 worker, pool 50 | **200** | **71.8** ↓ | 1,261 | 4,579 | 5,114 | 0.83 | 0 | 44 | **34** | 37 |
| 1 worker, pool 50, **admission patch** (LT-1 fix, scratch copy only) | 100 | 94.3 | 11.0 | 449 | 970 | 0 | 0 | 36 | 3 | 54 |
| same | 200 | **138.4** | 55.3 | 3,259 | 4,508 | 0 | 0 | 36 | 22 | 72 |
| 2 workers, pool 20+5 each | 100 | 95.4 | 9.3 | 339 | 791 | 0 | 0 | 40 | 3 | 48 |
| 2 workers | 200 | 175.2 | 10.8 | 966 | 3,671 | 0 | 0 | 40 | 5 | 98 |
| 2 workers | 300 | 228.1 | 122 | 1,294 | 2,469 | 0 | 0 | 40 | 11 | 132 |

**Knee.**
- **1 worker:** between 100 and 200 active devices, at about 100 req/s of this mix. Past the
  knee, throughput *drops* (97 → 72 rps) while CPU falls. This is the LT-1 starvation regime,
  not CPU saturation.
- **1 worker with admission control:** throughput keeps rising (138 rps at 200 devices) and
  latency degrades by queueing, with no errors.
- **2 workers:** the knee is about 200-300 devices, at 175-230 rps.

Per request, the API spends about 7-10 ms CPU, so one process tops out at about 100-140 rps.

### 3.5 Realtime topology (S4, Pilot, pool 50)

| Topology | submit → hint | submit → first screen p50 / p95 / max | hints received | tickets never shown on any screen |
|---|---|---|---|---|
| 1 worker, in-process dispatch | p50 0.80 s | 0.84 / 1.39 / 1.69 s | 100% | 0 / 51 |
| 2 workers, each with in-process dispatch | p50 0.53 s, **47%** delivered (90/192) | 0.69 / 1.21 s first screen; 2.2 s p95 per screen | 47% | 0 / 48 |
| 1 API worker + separate `smartserve_worker` | **none** | **4.0 / 9.4 / 10.1 s** (10 s fallback refresh only) | 0% | **13 / 49** |

See LT-3.

## 4. Defects and bottlenecks (for the lead)

### LT-1 (High): DB connection / threadpool starvation causes 500s and stalls under bursts

**Evidence (isolated reproduction, `100` simultaneous `POST /customer/orders`, 1 location × 30 tables).**
- Default pool: 61 × 201 and **39 × 500** after about 10.6 s. This was also reproduced on the
  current working tree at the end of the session.
- `pg_stat_activity` sampled every 100 ms: about 95% of samples showed all pooled connections
  `idle in transaction` (`Client:ClientRead`) right after the auth dependency's
  `SELECT tables_tables…`.
- API log: `QueuePool limit … timeout 10.00`.
- Pilot S4 under the default pool: p50 30 s, 143 × 5xx.
- The Small S2 run with pool 50 still failed (113 × 500), as did step-up at 200 devices.

**Cause.** Sync dependencies such as `require_table_session` and `require_location_staff`
take the request's `DbSession` connection in one AnyIO threadpool hop. The sync endpoint then
runs in a second hop. Between the hops the request holds a pooled connection while waiting
for one of the 40 threadpool threads. Once in-flight requests exceed the pool (20 by default):
- New requests occupy threads that block in `pool.checkout` for up to `POOL_TIMEOUT_S` (10 s).
- The requests that hold connections cannot get a thread to finish.
- Everything waits until the pool timeout fires, which produces 500s, client timeouts and a
  stalled outbox dispatcher.

The background dispatcher draws from the same pool and fails too (`background dispatch failed`).

**Suggested fix, in order of value.**
1. **Admission control** in `apps/api/smartserve_api/main.py` (lead scope). Bound in-flight
   non-SSE requests below pool capacity with an `asyncio.Semaphore` in the HTTP middleware.
   SSE paths (`*/realtime`) are exempt. Make it configurable, for example
   `SMARTSERVE_MAX_INFLIGHT`, defaulting to `pool_size + max_overflow - 4`.
   - **Verified in a scratch copy** with the default pool and limit 16. The S2→S4 sequence
     that failed above (including about 1,100 simultaneous kitchen requests) gave **0 errors
     and 0 5xx**, with connections at most 16.
   - On step-up, 200 devices reached 138 rps with 0 errors, against 72 rps and errors without
     the patch.
   - The 9-line diff is in the scratch directory; the core is
     `async with _admission: response = await call_next(request)`.
2. **Pool defaults** (`packages/shared_kernel/db.py`, WS-D). Make
   `pool_size + max_overflow ≥` the AnyIO threadpool size (40), or set the threadpool limit at
   startup to match the pool. Document per-process connection budgeting against
   `max_connections`: 2 workers × 50 = 100 already equals this container's limit.
3. **Longer term.** Do not hold the request connection across threadpool hops. Resolve
   auth context in a short separate session that is released immediately, or make the auth
   dependencies non-DB (claims plus a cache).

**Test.** Add `tests/load --profile pilot --scenarios s2` (or `s2_probe`) as a nightly job.
Add a unit test that the middleware rejects nothing and serialises above the limit.

### LT-2 (High for Small and larger, Medium for Pilot): outbox dispatch lag drives KDS freshness

**Evidence.**
- About **17 outbox events per order** over its lifecycle. In the Pilot data, 7,305 were
  `order.status_changed` and 5,657 were `kitchen.ticket_updated`.
- Peak dispatcher throughput was **300-350 events/s** on an idle API, about 18-20 orders/s of
  full lifecycle.
- In one process under the Small soak (about 4 orders/s, CPU saturated) the backlog reached
  1,691 events, oldest 17.7 s. KDS submit to screen was p50 8.7 s and p95 15 s.
- In Small S4, the oldest event was 50 s old and 256 of 308 orders were never shown in the
  window.
- The floor of about 1 s on hint latency comes from `stop.wait(1.0)` in the API poll loop.

**Cause.**
- A single dispatcher thread shares the GIL with request handling.
- Each consumer delivery opens 2 sessions: a `DeliveryFailure` lookup and the delivery itself.
- The outer `FOR UPDATE` session stays open across the whole batch.
- The 1 s idle sleep adds a fixed floor.
- Kitchen tickets are themselves created by an event consumer, so KDS visibility equals
  outbox lag.

**Suggested fix** (`packages/shared_kernel/dispatcher.py`, `apps/api/smartserve_api/main.py`).
- Run dispatch in a dedicated worker process. This needs LT-3 first.
- Look up `DeliveryFailure` rows for the whole batch in one query instead of one session per
  consumer.
- Wake the dispatcher with `LISTEN/NOTIFY` on outbox insert, or shorten the poll to 100-200 ms
  when the last batch was non-empty.
- Consider creating kitchen tickets synchronously in the submit transaction through
  `kitchen.public`. This trades module autonomy for KDS freshness, so it is an architecture
  decision for the lead.
- Reduce redundant events: `order.status_changed` plus a specific event for every
  transition.
- Add an outbox-lag alert, for example oldest pending event > 5 s, to `docs/operations`.

### LT-3 (Medium): SSE hints only reach clients on the dispatching process

**Evidence** (section 3.5).
- With 2 uvicorn workers, screens received 47% of hints.
- With the dedicated worker, they received 0%. KDS screens then relied on the 10 s fallback:
  p50 4 s, p95 9.4 s, and 13 of 49 short-lived tickets were never displayed.

This is documented as a limitation in `apps/worker/smartserve_worker/main.py`. In practice
it forces the production topology to be **one API process with in-process dispatch**. That
caps capacity at the 1-worker knee of about 100 rps (LT-1, LT-2).

**Suggested fix** (`packages/shared_kernel/realtime.py`, lead and WS-D). Broadcast hints
through Postgres `LISTEN/NOTIFY`. The dispatcher issues `NOTIFY smartserve_rt, <hint json>`
after it commits a delivered event. Each API process holds one `LISTEN` connection and calls
`broker.publish` locally. Payloads are already small (`_HINT_KEYS`). This unblocks multiple
workers, a dedicated worker, and later multiple hosts.

### LT-4 (Medium): the order-number counter serialises every submit in a location

**Evidence.** In the S2 probe with pool 50, 281 of about 600 non-idle samples were
`Lock:transactionid` on `INSERT INTO ordering_counters … ON CONFLICT DO UPDATE`. A burst of 100
simultaneous submits took p50 0.9-1.1 s and p95 1.5-1.7 s, even with no other load. Every
submit in a location waits for the previous one to commit.

**Cause.** `_next_number` (`modules/ordering/application/services.py`, about line 380) locks
the per-location-per-day counter row. The lock is held until the whole request commits:
inserts, outbox events, idempotency record, response serialisation.

**Suggested fix** (WS-B, ordering).
- Allocate the number as late as possible, right before the final flush.
- Or take it in a separate short autocommit transaction or a Postgres sequence per
  location-day, if gaps in order numbers are acceptable. This is a product decision; gapless
  numbering is not a stated requirement.

### LT-5 (Medium): payment creation holds the bill lock and DB transaction while calling the provider

**Evidence.**
- `create_online_payment` takes the advisory lock per bill and keeps the request transaction
  open while it calls `gateway.create_checkout(...)`.
- The fake gateway checks out a **second** pooled connection for its own transaction, so each
  payment creation needs 2 connections. This adds to LT-1 pressure.
- In the Small S5 burst (180 simultaneous payment creations), `POST /customer/payments` was
  p50 946 ms and p95 1.4 s.
- With a real provider, the network round trip of up to 10 s (the gateway timeout) would sit
  inside the database transaction and the lock.

**Suggested fix** (WS-B, `modules/payments/application/services.py`).
- Insert the `PENDING` payment and commit.
- Call the provider outside any transaction.
- Then record `provider_reference` in a second short transaction, keyed by the idempotency
  key, so retries are safe.

### LT-6 (Low): stale `platform_delivery_failures` rows after successful redelivery

**Evidence.** After the runs, 3-4 rows had `dead_lettered_at IS NULL` ("retrying"), yet the
same (consumer, event) pair was already in `platform_inbox`, meaning it was processed. Rows
are created when a delivery fails (here, pool timeouts) and are never removed when a retry
succeeds. Dashboards and alerts that count "retrying" deliveries would report false
positives.

**Suggested fix** (WS-D, `packages/shared_kernel/dispatcher.py::_deliver_one`). On success,
delete or mark the matching `DeliveryFailure` row in the same transaction as the inbox insert.

### LT-7 (Low): KDS hint storm means heavy snapshot refetching

**Evidence.**
- In Pilot S4, each KDS screen received about **3,300 hints in about 75 s** (about 44/s),
  because every event in the location is forwarded, including table, task, bill and payment
  events.
- Each hint triggers a full `GET /kitchen/tickets` after the 150 ms debounce, which is about
  6 snapshot fetches per second per screen.
- At Small scale (18 screens) that added about 11,600 snapshot requests in the soak.

**Suggested fix.**
- In `apps/web` (kitchen page), pass a `filter` to `useLiveQuery` that keeps only
  `kitchen.*` and `order.submitted`, `order.accepted` and `order.cancelled`.
- Lengthen the debounce to about 500 ms.
- Optionally, add topic filtering in the broker (`shared_kernel/realtime.py`).

### Observations, not defects

- **Money correctness held in every run.** This includes runs where the server was failing
  under LT-1:
  - 0 double settlements and 0 double-applied payments.
  - The reports matched the database in all 5 full runs.
  - 175 + 30 duplicate webhook events were absorbed, and same-event replays were deduped
    before the handler.
  - Idempotent duplicate submits never created a second order.
- **No dead letters** occurred in any run.
- **The outbox always drained**, and every order eventually got its kitchen tickets, even
  after the LT-1 stalls. The design recovers once load drops.
- **Rate limits are not configurable.** The QR scan, login and assistance limits are
  hard-coded. Pilot load did not need them raised, but environment knobs would help ops and
  load testing (WS-A).
- **`X-Forwarded-For` trust.** Per-IP limits depend on uvicorn trusting `X-Forwarded-For`.
  Production must set `--forwarded-allow-ips` to the proxy's address only (WS-A, runbook).
- **New security limits (current tree, after WS-A changes).** The `--quick` smoke passed in
  54 s with no 429 on onboarding or login. The harness onboards one tenant per run with a
  correct token, and logs in once.

## 5. Re-check on the current working tree

At the end of the session, the API was started from the current tree (default config) on a
fresh database. Results:
- `--quick`: **PASS** in 53.6 s. 0 5xx, all checks green, no 429 from the new rate limits.
- LT-1 probe (100 simultaneous submits): **39 × 500 again**. It is not fixed by the
  concurrent `db.py` and `main.py` changes.

## 6. Harness limits and threats to validity

- The client, server and database share one laptop, and the harness CPU competes with the API.
  Absolute numbers are pessimistic for a dedicated server but are **not** a proxy for any
  cloud instance size.
- macOS `somaxconn=128` caused `ConnectError` in bursts of about 250 or more new connections.
  The client retries a refused connect up to 2 times, and every attempt is still counted as
  an error. Linux defaults (4096) and a reverse proxy would hide this.
- Kitchen and floor bots act faster than humans: preparation 2-6 s and a server reaction of
  about 1 s. This compresses a dining cycle into about 50-90 s, so the event rate per table is
  much higher than in a real restaurant. Per-table throughput in these runs is therefore a
  stress figure.
- Report latency was measured only at the data volume the run created: up to about 2,400
  orders on one business day. Months of history were not seeded.
- Staff requests used the admin token, so per-role permission checks were not exercised.
- SSE clients were held for at most about 75 s. Long-lived connection churn, idle proxies and
  mobile network drops were not simulated.
- The code was a snapshot taken during concurrent edits by other workstreams (section 1).

## 7. What is NOT claimed

- **No supported restaurant count or capacity figure is claimed.** CLAUDE.md §2 requires
  representative load tests, operational monitoring and cost measurement, and none of this
  was production-like.
- Pilot passing here means the code paths are correct under Pilot-sized concurrency
  **with pool 50**. It does not guarantee Pilot performance on any particular deployment.
  The default configuration fails Pilot bursts (LT-1).
- The Small-operator profile is **not** supported as measured (LT-1, LT-2, LT-3).
- No cost per location or per order: no cloud environment or billing data was available.
- No throughput, latency or availability SLO was measured or implied.
- Nothing was measured about real payment providers, real networks, a TLS proxy, or
  multi-host deployment.
- Nothing was measured about database restart, failover or backup under load. That is WS-D.

## 8. Reproduce

The harness usage is in `tests/load/README.md`. Commands used for this report, from the repo
root with the env block from that README (`DATABASE_URL` pointing at `smartserve_load`):

```bash
docker exec smartserve-pg createdb -U smartserve smartserve_load
uv run python -m smartserve_api.migrate upgrade heads
# default config (fails LT-1):
uv run uvicorn smartserve_api.main:create_app --factory --port 8100 --workers 1 --log-level warning &
uv run python -m tests.load --profile pilot --out pilot_default.json
# pool 50 (env only):
SMARTSERVE_DB_POOL_SIZE=40 SMARTSERVE_DB_MAX_OVERFLOW=10 uv run uvicorn ... --workers 1 &
uv run python -m tests.load --profile pilot --out pilot.json
uv run python -m tests.load --profile small --out small.json
uv run python -m tests.load --profile stepup --steps 50,100,200,300,400,600,800 --step-s 30
uv run python -m tests.load --profile pilot --scenarios s4          # realtime check
# 2 workers: SMARTSERVE_DB_POOL_SIZE=20 SMARTSERVE_DB_MAX_OVERFLOW=5 ... --workers 2
# dedicated worker: API with SMARTSERVE_BACKGROUND_DISPATCH=false, plus
#   uv run python -m smartserve_worker.main &   and   --worker-pid <pid>
uv run python -m tests.load --quick                                  # CI smoke, about 50 s
docker exec smartserve-pg dropdb -U smartserve smartserve_load
```
