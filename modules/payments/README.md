# payments module

Owner: Agent D. Spec: `docs/architecture/MODULE_CATALOG.md` § payments, CLAUDE.md §7.7.

## Purpose

Take money for bills through a payment provider, or record money staff took by hand. This
module tracks payment intents, provider references, verified webhooks, refunds and
reconciliation. It emits `payment.*` events that billing uses to settle bills.

**Non-goals:** bill math, balances and settlement belong to billing. Table availability
belongs to tables; payment success never frees a table. We do not process payments ourselves,
and we never store card data. Disputes/chargebacks, split-tender UX and a real provider
adapter are not in R1.

**No card data.** We never see or store card numbers or CVV. Customers pay on the provider's
hosted page; we keep only an opaque `provider_reference`. Raw webhook bodies are not
persisted. **No PCI, SOC 2 or other certification is claimed.** Using hosted/tokenized
provider components is meant to keep our card-data scope small.

## Layout

```
domain/model.py            statuses, StateMachines, pure policies (amount/tip/refund limits)
domain/reconciliation.py   pure provider-vs-internal comparison
application/ports.py       PaymentGateway port + neutral types (ProviderEvent, ...)
application/services.py    use cases (create, manual, refund, webhook, reconciliation)
application/consumers.py   subscribe(registry): consumes nothing in R1
infrastructure/models.py   ORM tables (payments_*), incl. the fake provider's own state
infrastructure/adapters/   FakePaymentGateway, gateway registry
api/                       routes, schemas, customer-session dependency
migrations/versions/       payments_0001 (branch label "payments")
```

## Entities (tables)

| Table | Purpose |
|---|---|
| `payments_payments` | Payment: bill_id, table_session_id, amount_minor (applied to the bill), tip_minor, refunded_minor, currency, provider, provider_reference (unique per provider), method, status, failure_reason, initiator, timestamps, version |
| `payments_refunds` | Refund: payment_id, amount, reason, status PENDING/SUCCEEDED/FAILED, provider_refund_reference (unique), requester |
| `payments_webhook_events` | Dedupe/processing record: (provider, provider_event_id) unique, event type, mapped tenant/payment, received/processed time, outcome |
| `payments_reconciliation_runs` | Saved reconciliation reports (summary + mismatches) |
| `payments_fake_checkouts`, `payments_fake_refunds` | **Provider-side** state of the fake provider. Written in the adapter's own transactions, as if it were an external system |

Every row carries `tenant_id` (webhook rows get theirs once mapped). All queries filter by
tenant, plus location or table session where relevant. Another tenant's resource returns 404.

## Payment lifecycle

```
PENDING ──► SUCCEEDED ──► PARTIALLY_REFUNDED ──► REFUNDED
   │  ╲          └──────────────────────────────►┘
   │   ╲► EXCEPTION   (provider amount/currency ≠ ours; needs a human)
   ▼
 FAILED ──► SUCCEEDED / EXCEPTION   (a late verified success: the money was taken)
```

Refund: `PENDING → SUCCEEDED | FAILED` (both final).

## Rules

- `0 < amount_minor ≤ payable`, `0 ≤ tip_minor ≤ amount_minor`. A tip needs
  `bill.allow_tips`. The bill must not be `SETTLED` or `VOID`. The browser never sends
  totals: schemas use `extra="forbid"`.
- `payable = max(0, min(balance_due − in_flight, total − collected − in_flight))`. Here
  `in_flight` is this bill's PENDING payments still on hold: `PENDING_HOLD` (15 min) but never
  shorter than any enabled provider's `checkout_ttl` + 5 min skew (fake: 30 + 5 = 35 min), so a
  checkout that can still be approved keeps its reservation. `collected`
  is our SUCCEEDED/REFUNDED payments. The `total − collected` bound blocks
  over-collection while billing has not yet applied a success event. Creation is serialized
  per bill with a transaction-scoped advisory lock.
- With `split_bill_policy=disabled` a customer must pay the whole balance in one payment (422
  `PARTIAL_PAYMENT_NOT_ALLOWED`); staff manual payments may still be partial.
- Refund `reason`: control/invisible characters (incl. NUL) are removed; empty ⇒ 422.
- The customer is charged `amount_minor + tip_minor`. Refunds are capped at that total
  minus SUCCEEDED and PENDING refunds.
- **Initiation in three steps** (load test LT-5): (1) one transaction validates under the bill
  lock, creates the PENDING payment (it reserves its amount), emits `payment.initiated` and stores
  the Idempotency-Key, then commits; (2) the provider's `create_checkout` (idempotent per
  `payment_id`, with its timeout) is called with **no transaction or lock held**; (3) a new
  transaction, under the payment row lock, records the provider reference (or marks the payment
  FAILED `PROVIDER_UNAVAILABLE`) and stores the final response on the idempotency key.
  - A webhook that arrives before step 3 is matched by `merchant_reference` (our payment id,
    echoed by the provider) and adopts the provider reference, so it settles normally.
  - A replay of the same key whose earlier attempt never finished resumes steps 2-3 (same
    payment, same checkout). Concurrent duplicates converge the same way.
  - A crash between steps leaves a PENDING payment without a reference: never success. It
    reserves its amount for `INITIATION_GRACE` (2 min), after which the next initiation on the bill
    marks it FAILED `INITIATION_ABANDONED` (503 on replay). If its provider checkout is approved
    anyway, the webhook still matches it and FAILED → SUCCEEDED credits the money.
- Returning from the provider page, or polling `GET`, is never proof of payment. Only a
  verified webhook moves a payment to SUCCEEDED.
- Refunds and manual payments need an `Idempotency-Key`, and are written to the audit log
  (`payment.refund_requested`, `payment.manual_recorded`). Amount mismatches are audited as
  `payment.exception`, and provider-side refunds as `payment.refund_recorded_from_provider` or
  `payment.refund_exception`.

## API

Customer routes use the table session. Tenant, location and session come only from it.

| Method | Path | Notes |
|---|---|---|
| POST | `/api/v1/customer/payments` `{bill_id, amount_minor, tip_minor}` | Idempotency-Key (scope: table session). 201 `{payment_id, status: PENDING, redirect_url, ...}`. 404 if the bill is not this session's. 409 `AMOUNT_EXCEEDS_BALANCE` / `BILL_NOT_PAYABLE`. 422 for schema/tip errors. **503** `PROVIDER_UNAVAILABLE`: the payment is saved as FAILED and returned in `error.details[0]`. 503 `PAYMENT_PROVIDER_NOT_CONFIGURED` means no online provider is set up |
| GET | `/api/v1/customer/payments/{id}` | Read-only; only this session's payments |

Provider:

| POST | `/api/v1/payments/webhooks/{provider}` | Raw-body signature check → 400 `WEBHOOK_SIGNATURE_INVALID` / `WEBHOOK_SIGNATURE_EXPIRED` / `WEBHOOK_PAYLOAD_INVALID`. 200 `{received, duplicate, outcome}`. Unknown payment → 404 `WEBHOOK_PAYMENT_UNKNOWN` and nothing is recorded, so the provider's retry can be processed later. Unknown provider → 404 |
|---|---|---|

Fake provider. Exists only when `SMARTSERVE_ENABLE_FAKE_PAYMENTS=true`; otherwise 404:

| GET | `/api/v1/payments/fake-provider/checkouts/{ref}` | Hosted-page data (amount, status) |
|---|---|---|
| POST | `/api/v1/payments/fake-provider/checkouts/{ref}/complete` `{outcome: approve\|decline, simulate_amount_minor?}` | Updates the provider-side checkout, **signs** the webhook, and sends it through the normal `handle_webhook` verification path |

Staff routes, under `/api/v1/locations/{location_id}`:

| Method | Path | Permission |
|---|---|---|
| GET | `/payments?status=&bill_id=&limit=&offset=` | PAYMENTS_READ |
| GET | `/payments/{id}` (includes refunds) | PAYMENTS_READ |
| POST | `/payments/{id}/refunds` `{amount_minor, reason}` | PAYMENTS_REFUND + Idempotency-Key. 201 SUCCEEDED/PENDING. 409 `REFUND_EXCEEDS_REFUNDABLE` / `PAYMENT_NOT_REFUNDABLE` / `REFUND_FAILED`. 503 when the provider is down (refund saved as FAILED) |
| POST | `/bills/{bill_id}/manual-payments` `{amount_minor, tip_minor, method: cash\|external_terminal}` | PAYMENTS_RECORD_MANUAL + Idempotency-Key. Succeeds at once (provider `manual`) |
| GET | `/payments/reconciliation?date=YYYY-MM-DD` | PAYMENTS_READ |
| POST | `/payments/reconciliation/runs` `{date}` | PAYMENTS_RECORD_MANUAL (cashier, manager, admin; not server/auditor). Saves the report and audits it |

Default roles: the manager/admin roles can refund. Cashier can record manual payments but
cannot refund. Server, auditor and cashier can read payments.

### Customer session dependency (integration note)

Customer routes depend on one object,
`modules.payments.api.dependencies.customer_session_dependency(request, db)`. It calls
`modules.tables.public.require_table_session()` lazily on first use and caches the result.
Resolving it lazily stops tables' ORM models from being imported when tables is not enabled.
If the tables module does not exist, requests get 401 `TABLE_SESSION_REQUIRED`. Tests replace
it with `app.dependency_overrides[customer_session_dependency]`.

## Webhook security

- `X-Fake-Signature: t=<unix>,v1=<hex>`, where `hex = HMAC-SHA256(secret, "{t}.{raw_body}")`.
  The secret is `SMARTSERVE_FAKE_PAYMENT_WEBHOOK_SECRET`. The check uses constant-time compare
  and allows ±300 s of clock skew. Several `v1=` values are accepted, for secret rotation.
- The signature is checked on the **raw bytes** before any parsing. Nothing is written when
  verification fails.
- Dedupe uses a unique `(provider, provider_event_id)` row inserted with `ON CONFLICT DO
  NOTHING`. A concurrent duplicate waits for the first insert and then counts as a
  duplicate. The dedupe row and the state change share one transaction.
- The payment row is locked (`FOR UPDATE`) during the transition. State checks make every
  handler idempotent and safe out of order: a late decline after a success is ignored, and a
  second success is a no-op.
- The adapter maps provider payloads to a neutral `ProviderEvent`. Provider fields never
  reach the domain or the database. Types are strict: `amount_minor` must be a JSON integer
  (a float like 5500.9 is rejected, never truncated), string fields ≤ 200 chars without NUL,
  currency ≤ 3 chars; anything else is 400 `WEBHOOK_PAYLOAD_INVALID` with nothing recorded.

## Events emitted (`contracts.events`)

| Event | When |
|---|---|
| `payment.initiated.v1` | Payment intent created (initiation step 1, before the provider call), or a manual payment is recorded |
| `payment.succeeded.v1` | Verified success webhook whose amount and currency match; or a manual payment (`method` cash/external_terminal, provider `manual`) |
| `payment.failed.v1` | Decline webhook, provider outage/timeout at creation, or an abandoned initiation (`reason` `DECLINED` / `PROVIDER_UNAVAILABLE` / `INITIATION_ABANDONED`) |
| `payment.refunded.v1` | Refund succeeded: synchronously, by webhook, or a refund done in the provider's dashboard |

Events go out through the transactional outbox in the same transaction as the state change,
so a rollback never publishes an event. `aggregate_version` is the payment's `version`.
EXCEPTION emits no event.

## Failure modes

| Failure | Behaviour |
|---|---|
| Provider down or timing out at checkout | Payment FAILED (`PROVIDER_UNAVAILABLE`), `payment.failed`, HTTP 503. Never a success. Retry with a new Idempotency-Key, or pay by hand |
| Provider down at refund | Refund FAILED (`PROVIDER_UNAVAILABLE`), 503. The amount is not reserved |
| Webhook before the customer polls | Fine; polling only reads |
| Webhook for a payment not yet committed or unknown | 404, nothing stored; the provider retries |
| Duplicate or concurrent webhook | Processed once |
| Amount or currency mismatch | EXCEPTION + audit. No success event; billing is not credited |
| Request rolled back after the provider created a checkout | Orphan at the provider. Reconciliation reports `MISSING_INTERNALLY` if it was approved |
| No online provider configured | 503 `PAYMENT_PROVIDER_NOT_CONFIGURED`; staff take a manual payment instead |

Timeouts: every gateway has a `timeout_seconds` (default 10 s). The fake gateway simulates
it: a configured latency above the timeout raises `ProviderError`. Real HTTP adapters must
pass the timeout to their client (e.g. `httpx.Timeout`).

## Reconciliation

`GET /payments/reconciliation?date=` takes the business day in the location's timezone (from
restaurants settings). For each enabled provider it compares `list_transactions` with our
payments created in that window. Mismatch kinds:

- `STATUS_MISMATCH`: provider approved but we did not collect, or the reverse
- `AMOUNT_MISMATCH`, `REFUND_MISMATCH`
- `MISSING_INTERNALLY`: an approved provider charge with no payment on our side
- `MISSING_AT_PROVIDER`
- `STALE_PENDING`: we are PENDING but the checkout expired
- `UNRESOLVED_EXCEPTION`

The report also gives provider and internal totals, plus manual collections by method.
Payments near midnight can fall into different windows on each side; check the next day.

## Configuration

| Setting | Use |
|---|---|
| `SMARTSERVE_ENABLE_FAKE_PAYMENTS` | Enables the fake provider and its endpoints. Refused in production |
| `SMARTSERVE_FAKE_PAYMENT_WEBHOOK_SECRET` | HMAC secret for fake webhooks |
| `SMARTSERVE_PUBLIC_WEB_URL` | Base of the fake `redirect_url` (`{public_web_url}/fake-pay/{ref}`). The web app should render that page with the fake-provider API |

`PENDING_HOLD` (15 min) and the gateway timeout (10 s) are module constants.

## Tests

```
SMARTSERVE_MODULES=identity,restaurants,payments uv run pytest modules/payments tests
SMARTSERVE_MODULES=identity,restaurants,tables,payments uv run pytest modules/payments tests
```

- Unit tests (no DB): state machines; amount, tip and refund limits; the payable bound;
  provider amount matching; reconciliation classification; webhook signatures (valid,
  tampered, wrong secret, expired/future, malformed, rotation, payload mapping).
- API/integration tests (Postgres): the happy path, where a redirect or poll does not pay
  and the webhook does, with exactly one `payment.succeeded.v1` validated against the
  contract. Also: idempotent replay and key reuse (422), amount and bill validation,
  in-flight reservation, bill of another session or tenant (404), unauthenticated (401),
  duplicate webhook, bad signatures leaving no change, decline, stale decline, outage and
  timeout (503 FAILED), amount mismatch (EXCEPTION + audit), webhook for an unknown payment,
  fake provider disabled, staff list/get/permissions/wrong tenant, refunds (limits, 403 by
  role, idempotency, audit, outage, pending → webhook, provider-initiated refund),
  manual cash/terminal payments with refund, and reconciliation mismatches plus a saved run.
- Billing is replaced with an in-memory `get_payable_bill` (monkeypatched on
  `modules.billing.public`). The table session is overridden through the dependency above.
  `test_real_table_session.py` uses the real tables flow when tables is enabled.

## Known limitations

- Only the fake provider exists; a real adapter must implement `PaymentGateway`.
- EXCEPTION payments have no resolution workflow yet; staff use the audit log and
  reconciliation. There is no dispute/chargeback handling.
- Pending payments are not expired by a job. They stop reserving the balance after
  `PENDING_HOLD`, and reconciliation flags them as `STALE_PENDING`.
- The refund cap includes the tip. How billing treats refunds (balance unchanged) is billing's
  concern. The `total − collected` bound assumes billing does not reopen a balance after a
  refund.
- `redirect_url` is returned only at creation (and on idempotent replay); it is not stored.
