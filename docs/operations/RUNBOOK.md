# Operations Runbook (Release 1)

## Processes
- `api`: `uvicorn smartserve_api.main:create_app --factory` (health: `/api/health/live`, `/api/health/ready`).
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

## Backups (to be finalised before production)
Targets proposed: RPO 15 min (WAL archiving / managed PITR), RTO 2 h. Daily full backup,
restore tested monthly into staging. Document provider-specific procedure here before launch.
