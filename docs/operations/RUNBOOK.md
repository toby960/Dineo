# Operations Runbook (Release 1)

## Processes
- `api`: `uvicorn smartserve_api.main:create_app --factory` (health: `/api/health/live`, `/api/health/ready`).
  Behind a reverse proxy / load balancer, start it with
  `--proxy-headers --forwarded-allow-ips=<proxy IP(s)>` (never `*` unless the API is only
  reachable through the proxy). Without it every request appears to come from the proxy's
  address, so per-IP rate limits (login, QR session opening) are shared by ALL users and one
  abusive client locks everyone out. Verify: the client IP in API logs is the real client.
- `worker` (optional): `python -m smartserve_worker.main`; if used, set
  `SMARTSERVE_BACKGROUND_DISPATCH=false` and `SMARTSERVE_EVENT_DISPATCH=worker` on the API.
- `web`: `next start` with `SMARTSERVE_API_ORIGIN` pointing at the API.

## Required configuration (production)
`SMARTSERVE_ENVIRONMENT=production`, `SMARTSERVE_DATABASE_URL`, `SMARTSERVE_SECRET_KEY`
(≥32 random bytes), `SMARTSERVE_COOKIE_SECURE=true`, `SMARTSERVE_PUBLIC_WEB_URL`,
`SMARTSERVE_ENABLE_FAKE_PAYMENTS=false`. Startup fails if the dev secret or fake payments
are used in production.

## Incidents

### Orders not reaching the kitchen
1. `/api/health/ready` — database up?
2. Pending events: `select count(*) from platform_outbox where dispatched_at is null;`
   Growing ⇒ dispatcher not running (check API background thread / worker logs).
3. Failing consumers: `select consumer, event_type, attempts, last_error from
   platform_delivery_failures where dead_lettered_at is null order by attempts desc;`
4. Dead letters: `... where dead_lettered_at is not null`. After fixing the cause, replay by
   deleting the failure row and resetting the outbox row:
   `update platform_outbox set dispatched_at = null where event_id = '<id>';` — consumers are
   idempotent (inbox) so replay is safe.
5. Fallback: kitchen works from the staff Orders screen or paper tickets; staff can enter
   orders manually (`POST /orders`, source "staff").

### Payment provider outage
Payments fail with `PROVIDER_UNAVAILABLE`; bills stay unpaid (never false success).
Fallback: cashier records cash / external-terminal payments (manual payment, audited).
Afterwards run reconciliation (`GET /payments/reconciliation?date=`) and resolve mismatches.

### Customer says they paid but bill shows unpaid
Check payment status; a redirect is not proof. If provider shows success but no webhook was
received, re-send the webhook from the provider dashboard (dedup makes it safe) or record a
verified manual payment with a reference in the reason.

### KDS screen stale
Screens resync from the REST snapshot on reconnect and every 20 s. Reload the page. If SSE is
blocked by a proxy, ensure `X-Accel-Buffering: no` / disable response buffering.

## Database connections and timeouts
Every application connection (API and worker; not migrations) is created by
`shared_kernel.db.make_engine` with these guard rails, tunable by environment variable:

| Variable | Default | Purpose |
|---|---|---|
| `SMARTSERVE_DB_POOL_SIZE` / `SMARTSERVE_DB_MAX_OVERFLOW` | 10 / 10 (worker: 3 / 2) | connections per process |
| `SMARTSERVE_DB_POOL_TIMEOUT_S` | 10 | wait for a pooled connection, then fail fast (500, logged) |
| `SMARTSERVE_DB_POOL_RECYCLE_S` | 1800 | replace long-lived connections |
| `SMARTSERVE_DB_CONNECT_TIMEOUT_S` | 5 | TCP connect timeout |
| `SMARTSERVE_DB_STATEMENT_TIMEOUT_MS` | 15000 | server cancels runaway statements |
| `SMARTSERVE_DB_LOCK_TIMEOUT_MS` | 5000 | fail instead of queueing behind a lock indefinitely |
| `SMARTSERVE_DB_IDLE_TX_TIMEOUT_MS` | 60000 | server kills sessions left idle inside a transaction |

`pool_pre_ping` is on: after a database restart each stale pooled connection costs one failed
ping, not a failed request. Sizing: each in-flight request holds one connection until its
transaction commits (before the response is sent); an outbox dispatch round holds two (and a
third briefly when recording a consumer failure). Keep
`(API processes x (pool+overflow)) + worker (5) + admin/migrations (5) < max_connections`
(PostgreSQL default 100). Pilot profile: one API process + one worker = at most 25.
Connections are labelled `smartserve` / `smartserve-worker` in `pg_stat_activity.application_name`.

### Database restart or failover
Measured drill (API + worker running, database container stopped for 8 s, then started):
requests during the outage fail immediately (no hang; the API currently answers 500
`INTERNAL_ERROR`, readiness answers 503); the first requests after the database is back
succeed; the worker logs `worker iteration failed` with backoff (0.5 s doubling to 10 s) and
then drains the outbox by itself. No restart of API or worker is needed. Plain restart drill:
readiness back 0.6 s after the database, 0 failed writes after recovery.
Action: none beyond checking `select count(*) from platform_outbox where dispatched_at is null`
returns to ~0 within a minute.

## Migrations
Upgrade (deploys): back up first (below), then `make migrate`
(`python -m smartserve_api.migrate upgrade heads`). It is idempotent: re-running is a no-op.
Each module is an independent Alembic branch (ADR-0004); there are no cross-module foreign keys.

Downgrade (rollback of a bad release) — always branch-qualified:
- one module: `python -m smartserve_api.migrate downgrade <module>@<previous_revision>`
  or `<module>@base` to remove the module entirely;
- **never** use `downgrade -1`, `downgrade <module>@-1` on a module's first revision, or a bare
  revision id such as `downgrade menu_0001-1`: with one branch per module these resolve to the
  global `base` and drop EVERY module's tables (verified in QA).
- `<module>@base` drops that module's data. `analytics` and `notifications` are read models
  fed by events: after `downgrade`+`upgrade` they only contain facts from new events (there is
  no historical rebuild tool yet), so reports for earlier dates would be empty. Do not downgrade
  them in production; if you must, restore those tables from backup.
- Every downgrade path is exercised in CI (`tests/db/test_migration_roundtrip.py`), and data in
  other modules is proven untouched (`tests/db/test_data_survives_migrations.py`).

Partial deployments: `SMARTSERVE_MODULES=a,b` limits the app to those modules (identity and
restaurants are always on). `upgrade heads` still creates every module's tables, which is
harmless; to migrate only enabled modules run `upgrade platform@head` and `upgrade <m>@head`
per module (what the test suite does). Never run a worker with a different module set from
the API: a dispatcher marks an event dispatched once **its** registered consumers ran, so a
worker missing a module would silently skip that module's consumers.

## Outbox, inbox and idempotency retention
The `platform.retention_purge` job (hourly, API background thread or worker) deletes delivered
outbox rows and their inbox rows after `SMARTSERVE_OUTBOX_RETENTION_DAYS` (14) and idempotency
keys after `SMARTSERVE_IDEMPOTENCY_RETENTION_DAYS` (7). Rows with dead letters and undelivered
rows are never purged. `SMARTSERVE_RETENTION_PURGE=off` disables it (it is off by default in
the `test` environment). Event envelopes contain operational data (order lines, special
instructions, staff ids), so retention also bounds personal data in the outbox.

Dead letters: retries back off exponentially (2^attempt s, capped at 300 s, +0-50% jitter)
and dead-letter after `SMARTSERVE_OUTBOX_MAX_ATTEMPTS` (5). Events whose consumer is backing
off no longer block newer events (fixed in QA). To replay after fixing the cause:
`delete from platform_delivery_failures where event_id = '<id>' and consumer = '<consumer>';`
then `update platform_outbox set dispatched_at = null, has_dead_letters = false where event_id = '<id>';`

## Backup and restore

### Targets (pilot; confirm with the hosting provider before launch)
| | Target | How |
|---|---|---|
| RPO (max data loss) | 15 min | managed PostgreSQL point-in-time recovery (continuous WAL archiving); logical dumps alone give RPO 24 h |
| RTO (time to service restored) | 2 h | restore into a new database, verify, repoint `SMARTSERVE_DATABASE_URL`, restart API + worker |
| Logical backups | daily + before every migration | `scripts/backup_db.sh`, 30-day retention, encrypted off-site copy (contains staff emails, names) |
| Restore test | monthly + after any schema change | the drill below, into a scratch or staging database |

During the outage window staff use the paper/phone fallback (see "Orders not reaching the
kitchen"); payments taken externally are recorded manually afterwards and reconciled.

### Procedure
1. Back up: `SMARTSERVE_PG_CONTAINER=<container> scripts/backup_db.sh -d smartserve -o backups/smartserve_<ts>.dump`
   (or set `PGHOST/PGPORT/PGUSER/PGPASSWORD` with client tools of the **same or newer** major
   version as the server; the script refuses older `pg_dump`). Writes the archive, a `.sha256`
   and a `.manifest` (exact row count per table + Alembic heads).
2. Restore into a **new** database (never over the live one):
   `scripts/restore_db.sh -f backups/smartserve_<ts>.dump -d smartserve_restored --verify`.
   The restore is one transaction (all or nothing), then `ANALYZE`; `--verify` checks the
   checksum, every table's row count and the Alembic heads against the manifest. The script
   refuses to overwrite an existing database unless `--force`.
3. Smoke-check: point an API instance at it and call `/api/health/ready`; open a recent bill
   and the sales report for yesterday.
4. Cut over: set `SMARTSERVE_DATABASE_URL` to the restored database, restart API and worker.
   The worker resumes delivering any outbox rows that were pending at backup time (consumers
   are idempotent).
5. After a PITR restore, run payment reconciliation for the affected days: provider payments
   made after the recovery point must be re-applied from provider webhooks/dashboard.

Note: with concurrent writes the manifest is taken just after the dump, so `--verify` may
report small differences on busy tables; take drill backups from a quiet database or a replica.

### Drill record
2026-12-04, dev container (PostgreSQL 16, local Docker). Dataset seeded through the public API
by `tests/db/explain_hot_queries.py`: 3 tenants, 30 days, 2,836 orders, 282k rows, 154 MB.

| Step | Result |
|---|---|
| `backup_db.sh` | 1.9 s, 16 MB archive, manifest of 56 tables |
| `DROP DATABASE` (simulated loss) | 0.4 s |
| `restore_db.sh --verify` (restore, ANALYZE, checksum, row counts, heads) | 3.6 s, all 56 tables / 282,047 rows match |
| `migrate upgrade heads` on the restored DB | no-op (heads already current) |
| API against restored DB | `/api/health/ready` 200; staff login works; orders list 937 for the tested location; sales report 959 orders, 42,180.50 USD |

Timings scale roughly linearly with size; at pilot volumes (one location, about 1 year) expect
well under a minute for dump and restore. Wall-clock RTO is dominated by detection, decision and
cut-over, not by the restore. Automated regression: `tests/db/test_backup_restore.py`.
