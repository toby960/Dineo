# Module Catalog (Release 1)

Each module: `modules/<name>/` with `public.py` (only importable surface), `domain/`,
`application/`, `infrastructure/models.py`, `api/routes.py`, `migrations/versions/`
(branch label = module name, first revision `down_revision=None`), `tests/{unit,api}/`,
`README.md`. Tables prefixed `<module>_`. No cross-module foreign keys.

Conventions every module follows:
- Staff routes: `/api/v1/locations/{location_id}/...` with
  `Depends(require_location_staff(Permission.X))` from `modules.identity.public`.
  Use `ctx.tenant_id`, `ctx.location_id`, `ctx.actor`.
- Customer routes: `/api/v1/customer/...` with `Depends(require_table_session())` from
  `modules.tables.public`. Tenant/location/session come ONLY from that context.
- DB session: `db: DbSession` (`shared_kernel.db`). One transaction per request; do not
  call `commit()` in routes/services (flush is fine).
- Errors: raise `shared_kernel.errors.*` with a stable `code=` (e.g. `ORDER_ITEM_UNAVAILABLE`).
  Wrong-tenant/other-location resources ⇒ `NotFound`.
- Retryable creates take an `Idempotency-Key` header and use
  `shared_kernel.idempotency.run_idempotent`.
- Money: integer `*_minor` fields everywhere in APIs and DB (`BigInteger`).
- Timestamps: `DateTime(timezone=True)` via `shared_kernel.clock.utcnow`.
- Sensitive actions: `shared_kernel.audit.record_audit` in the same transaction.
- State machines: `shared_kernel.state_machine.StateMachine`.
- Response schemas are explicit Pydantic models, never ORM objects.

Testing: fixtures from `packages/test_fixtures/plugin.py` (`client`, `tenant`,
`other_tenant`, `db`, `dispatch`, `run_jobs`; `tenant.staff("server")`, `tenant.url(path)`).
Run your module with e.g.
`SMARTSERVE_MODULES=identity,restaurants,menu,tables uv run pytest modules/menu modules/tables tests`.
Every API needs tests for: auth required, wrong permission (403), wrong tenant (404),
invalid schema (422), missing resource (404), happy path, idempotency where relevant.

---

## identity (lead — done)
Tenants, locations registry, users, memberships (role per location or tenant-wide),
login/logout/logout-all, password change/reset, staff token + CSRF.
Public: `require_staff`, `require_location_staff`, `StaffContext`, `StaffPrincipal`,
`get_location_info`, `create_tenant`.

## restaurants (lead — done)
Location settings (versioned): currency, timezone, tax rates per category, prices include
tax, service charge, tip options, order acceptance auto/manual, payment timing, split
policy, shared table sessions, customer cancel window, auto-available-after-cleaning.
Public: `get_location_settings(session, tenant_id, location_id) -> VersionedSettings`
(`.version`, `.data: LocationSettingsData`), `get_location_settings_version`.

---

## menu (Agent B)
Entities: Category(name, sort, is_active), MenuItem(category, name, description,
price_minor, tax_category default "standard", image_url, allergens: list of enumerated
codes, allergen_info_verified: bool, dietary_labels, station_ids: list[UUID] (opaque; kitchen
falls back to its default station for unknown/empty), sort, is_active),
ModifierGroup(name, min_select, max_select, options: ModifierOption(name, price_delta_minor,
is_available, sort)), item↔group links (ordered).
Draft vs published: staff edit the draft; `POST .../menu/publish` creates an immutable
MenuVersion (incrementing number, full JSON snapshot, published_by, published_at).
Live availability (86'ing) for items and modifier options is a separate overlay that does
NOT need republishing.
Rules: unavailable enforced at `get_orderable_items` (ordering validates); allergens are
explicit data only — the customer menu shows `allergen_info_verified=false` items with
"ask staff" and never infers; price ≥ 0; min ≤ max; max ≥ 1.
API (staff, MENU_MANAGE unless noted): CRUD categories/items/modifier-groups/options,
attach groups to items, `POST /menu/publish`, `GET /menu/versions`, `GET /menu/draft`;
`PATCH /menu/items/{id}/availability` and `PATCH /menu/modifier-options/{id}/availability`
(MENU_MANAGE **or** KITCHEN_OPERATE). Reads need MENU_READ.
Customer: `GET /api/v1/customer/menu` (published version + live availability).
Public: implement `modules/menu/application/public_queries.get_orderable_items` exactly as
the stub in `modules/menu/public.py` documents.
Events: none required in R1.

## tables (Agent B)
Entities: Table(label unique per location, capacity, status, qr_token (≥256-bit
`shared_kernel.ids.new_opaque_token`, unique), qr_rotated_at, assistance_requested_at,
current_session_id), TableSession(status OPEN/CLOSED, opened_at, closed_at, close_reason,
devices), status history rows.
Lifecycle (StateMachine): AVAILABLE→SESSION_OPEN→ORDERING→ACTIVE_DINING→PAYMENT_PENDING→
PAID_AWAITING_CLEARANCE→VACATED→CLEANING→AVAILABLE; any non-OUT_OF_SERVICE state with no
open session → OUT_OF_SERVICE and back to AVAILABLE; staff may vacate from any occupied
state (closes the session with reason). ORDERING/ACTIVE_DINING may re-enter themselves.
`PAYMENT_EXCEPTION` reserved. Assistance is a flag, not a lifecycle state.
Customer: `POST /api/v1/tables/qr/{qr_token}/sessions` (no auth; rate-limited per client IP
and per token; unknown token ⇒ 404 without detail) opens a session on an AVAILABLE table or
joins the OPEN one (if `shared_table_sessions`; else 409 `TABLE_OCCUPIED`); tables in
PAID_AWAITING_CLEARANCE/VACATED/CLEANING/OUT_OF_SERVICE ⇒ 409 `TABLE_NOT_AVAILABLE`.
Returns `{table_session_id, table_label, location_id, location_name, token, csrf_token}`
and sets `ss_table` (httpOnly) + `ss_table_csrf` cookies. Token = `sign_token("table", ...)`
with claims tenant/location/table/session/device, TTL `table_token_ttl_seconds`.
`GET /api/v1/customer/session`, `POST /api/v1/customer/assistance {reason}`.
Staff: `GET/POST /tables`, `PATCH /tables/{id}`, `GET /tables/{id}/qr` (svg via `segno`
+ url `{public_web_url}/t/{token}`, TABLES_MANAGE), `POST /tables/{id}/qr/rotate`
(TABLES_MANAGE; old token stops working; open session unaffected), `/out-of-service`,
`/return-to-service` (TABLES_MANAGE), `/vacate`, `/cleaning/start`, `/cleaning/complete`,
`/assistance/clear`, `/session/close` (TABLES_OPERATE). Floor view `GET /tables` includes
status, current session, assistance flag, minutes in status.
Public: implement `require_table_session`, `get_table_session`,
`assert_session_accepts_orders` per `modules/tables/public.py` (`api/dependencies.py`,
`application/public_queries.py`). Orderable table statuses: SESSION_OPEN, ORDERING,
ACTIVE_DINING.
Emits: table.session_opened/closed, status_changed (every transition), assistance_requested,
payment_completed, vacated, available.
Consumes: order.submitted (SESSION_OPEN→ORDERING), order.served (ORDERING→ACTIVE_DINING),
bill.created (→PAYMENT_PENDING), bill.settled (→PAID_AWAITING_CLEARANCE + emit
table.payment_completed), task.completed (CLEAN_TABLE: VACATED/CLEANING→AVAILABLE if
settings.auto_available_after_cleaning; ASSIST_TABLE: clear flag). Ignore events whose
session is no longer the table's current session.
Never mark AVAILABLE because payment succeeded.

## ordering (Agent C)
Entities: Order(number, table_session_id, table_id, table_label, source, status,
menu_version_id, currency, subtotal_minor, placed_by actor, timestamps per status),
OrderItem(menu_item_id, name snapshot, quantity 1..50, unit_price_minor, line_total_minor,
tax_category, station_ids, special_instructions ≤200 chars, status QUEUED/PREPARING/READY/
CANCELLED), OrderItemModifier snapshots, OrderStatusHistory(from,to,actor,reason,at).
Order number: per location per business day counter (`ordering_counters`, row lock).
Lifecycle: SUBMITTED→ACCEPTED→IN_PREPARATION→READY→SERVED→COMPLETED; SUBMITTED→REJECTED;
SUBMITTED/ACCEPTED→CANCELLED; CANCEL_REQUESTED reserved; PARTIALLY_FULFILLED when some
items cancelled after preparation started and the rest served.
Submit validation (server recalculates everything): session orderable
(`tables.public.assert_session_accepts_orders`), items via `menu.public.get_orderable_items`
(missing/unavailable ⇒ 409 `ORDER_ITEM_UNAVAILABLE` with details per item), modifier options
must belong to the item's groups, be available, and satisfy min/max per group (422
`INVALID_MODIFIERS`), currency must equal settings currency, empty cart ⇒ 422. Browser
prices/totals are never accepted (schema has no price fields; `extra="forbid"`).
`order_acceptance=auto` ⇒ immediately ACCEPTED (emit submitted with
`requires_acceptance=false`, then accepted). `payment_timing=before_preparation` is NOT
supported in R1: submission returns 409 `PAYMENT_TIMING_UNSUPPORTED` (document).
API customer: `POST /api/v1/customer/orders` (Idempotency-Key required; scope per table
session), `GET /api/v1/customer/orders`, `GET /api/v1/customer/orders/{id}`,
`POST /api/v1/customer/orders/{id}/cancel` (only SUBMITTED/ACCEPTED, within
`customer_cancel_window_seconds`, else 409 `CANCEL_WINDOW_CLOSED`).
API staff: `GET /orders?status=&table_session_id=` (ORDERS_READ), `GET /orders/{id}`,
`POST /orders` staff-assisted order for a `table_session_id` (ORDERS_CREATE, Idempotency-Key,
source "staff"), `/orders/{id}/accept`, `/reject {reason}`, `/cancel {reason,
order_item_ids?}`, `/serve` (ORDERS_MANAGE). Audit cancel/reject.
Consumes: order.item_preparation_started (ACCEPTED→IN_PREPARATION; item PREPARING),
order.item_ready (item READY; when all non-cancelled items READY ⇒ order READY + emit
order.ready), bill.settled (SERVED orders of that session ⇒ COMPLETED). Out-of-order safe.
Emits: order.submitted/accepted/rejected/ready/served/cancelled + status_changed.
Public: implement `list_billable_orders`, `has_unfinished_orders`
(`application/public_queries.py`).

## billing (Agent C)
Entities: Bill(table_session_id unique for non-void bills, table_id, location, currency,
settings_version, lines snapshot, subtotal, discount, service_charge, tax, total, paid,
tips, refunded, status OPEN/PARTIALLY_PAID/SETTLED/VOID), BillLine, BillDiscount(type
percent|amount, value, reason, by), BillPayment(payment_id unique, amount, tip),
BillRefund(refund_id unique, amount).
Calculation (pure domain function, exhaustively unit tested): lines from
`ordering.public.list_billable_orders`; discount applied to subtotal (pro-rated across
lines for tax); service charge = percent of discounted subtotal (taxable only if
setting); tax per line by category (`prices_include_tax` ⇒ tax is the included portion,
not added). Round half-up per line; document the order of operations. Invariant:
total = subtotal − discount + service_charge + (exclusive tax); balance = total − paid.
API customer: `GET /api/v1/customer/bill/preview` (no persistence), `POST
/api/v1/customer/bill` (creates or returns the session's open bill; emits bill.created
on creation), `GET /api/v1/customer/bill`, `POST /api/v1/customer/bill/split
{mode: "equal", parts}` ⇒ allocations summing exactly to balance (remainder to first
parts), only if split policy allows.
API staff: `GET /bills?status=`, `GET /bills/{id}`, `POST
/table-sessions/{table_session_id}/bill` (BILLING_READ), `POST /bills/{id}/discounts`
(BILLING_MANAGE, only while paid=0, audited).
Consumes: payment.succeeded (apply once per payment_id; paid ≥ total ⇒ SETTLED + emit
bill.settled; overpayment recorded and audited, never raises), payment.refunded (record
once per refund_id).
Public: implement `get_payable_bill` (`application/public_queries.py`).

## payments (Agent D)
Port `PaymentGateway` (application/ports.py): `create_checkout(...)
-> CheckoutSession(provider_reference, redirect_url)`, `refund(provider_reference,
amount_minor, idempotency_key) -> RefundResult`, `verify_webhook(headers, raw_body)
-> ProviderEvent(provider_event_id, type, provider_reference, amount_minor, currency)`
(raises on bad/expired signature). Adapter `FakePaymentGateway` (infrastructure/adapters/)
persisting its own provider-side state in `payments_fake_checkouts`; HMAC-SHA256 signature
header `X-Fake-Signature: t=<unix>,v1=<hex>` over `"{t}.{body}"` using
`settings.fake_payment_webhook_secret`, 5-minute tolerance. All gateway calls have
timeouts; provider errors ⇒ payment FAILED (reason PROVIDER_UNAVAILABLE) + 503, never success.
Entities: Payment(bill_id, table_session_id, amount_minor, tip_minor, currency, provider,
provider_reference, method, status PENDING/SUCCEEDED/FAILED/EXCEPTION/REFUNDED/
PARTIALLY_REFUNDED, failure_reason), Refund(status PENDING/SUCCEEDED/FAILED),
WebhookEvent(provider, provider_event_id unique, received_at, processed_at, outcome),
reconciliation records. Never store card data.
API customer: `POST /api/v1/customer/payments {bill_id, amount_minor, tip_minor}`
(Idempotency-Key; bill must belong to caller's session via `billing.public.get_payable_bill`;
0 < amount ≤ balance; 0 ≤ tip ≤ amount; bill not SETTLED/VOID) ⇒ `{payment_id, status,
redirect_url}`; `GET /api/v1/customer/payments/{id}`. A redirect/return is NOT proof.
Webhook: `POST /api/v1/payments/webhooks/{provider}` — verify signature, dedupe by provider
event id, map to payment, amount/currency mismatch ⇒ EXCEPTION (no success event), success ⇒
emit payment.succeeded; failure ⇒ payment.failed; refund success ⇒ payment.refunded.
Fake provider (only when `settings.enable_fake_payments`): `GET
/api/v1/payments/fake-provider/checkouts/{ref}` and `POST .../{ref}/complete {outcome:
"approve"|"decline"}` which signs and posts the webhook through the same handler.
API staff: `GET /payments?status=`, `GET /payments/{id}`, `POST /payments/{id}/refunds
{amount_minor, reason}` (PAYMENTS_REFUND, Idempotency-Key, audited, ≤ refundable),
`POST /bills/{bill_id}/manual-payments {amount_minor, tip_minor, method:
"cash"|"external_terminal"}` (PAYMENTS_RECORD_MANUAL, Idempotency-Key, audited; immediate
success — human fallback), `GET /payments/reconciliation?date=YYYY-MM-DD` (PAYMENTS_READ)
comparing provider records vs internal payments and listing mismatches.

## kitchen (Agent E)
Entities: Station(name, is_default, sort, is_active) — each location gets a default
"Kitchen" station lazily if none exists; Ticket(order_id, order_number, table_label,
station_id, status, priority, timestamps queued/accepted/started/ready/bumped/served),
TicketItem(order_item_id, name, quantity, modifiers, sanitized special_instructions,
status QUEUED/PREPARING/READY/VOID).
Routing: on order.submitted create one ticket per station referenced by the items
(item with several stations appears on each; unknown/empty ⇒ default station). Tickets of
orders with `requires_acceptance=true` are PENDING_ACCEPTANCE (hidden) until
order.accepted; rejected ⇒ VOID. order.cancelled ⇒ void those items (ticket VOID if
none left). order.served ⇒ served_at.
Rule: emit order.item_preparation_started when the first ticket line of an order item
starts; emit order.item_ready only when that order item is READY on **every** ticket it
appears on. A station action never touches other stations' items.
API (KITCHEN_OPERATE): `GET /kitchen/stations`, `POST/PATCH /kitchen/stations`
(SETTINGS_MANAGE), `GET /kitchen/tickets?station_id=&view=active|recent` (authoritative
snapshot for reconnect; includes server time), `POST /kitchen/tickets/{id}/start`,
`/ready`, `/bump`, `/recall`, `POST /kitchen/ticket-items/{id}/start`, `/ready`.
Repeated actions are idempotent (no duplicate events).

## tasks (Agent E)
Entities: Task(kind SERVE_ORDER/ASSIST_TABLE/CLEAR_TABLE/CLEAN_TABLE/OTHER, status
OPEN→ACKNOWLEDGED→IN_PROGRESS→COMPLETED, CANCELLED, table_id, table_label,
table_session_id, order_id, title, assigned_to, dedup_key unique, timestamps for created/
acknowledged/started/completed), TaskEvent history (assign, reassign, release...).
Consumers: order.ready ⇒ SERVE_ORDER (dedup order_id); order.served ⇒ complete open
SERVE_ORDER (completed_by "system:order.served"); table.assistance_requested ⇒
ASSIST_TABLE; table.payment_completed ⇒ CLEAR_TABLE; table.vacated ⇒ complete CLEAR_TABLE
+ create CLEAN_TABLE; table.available ⇒ complete open CLEAN_TABLE.
API (TASKS_OPERATE): `GET /tasks?status=open|mine|all&kind=`, `POST /tasks/{id}/claim`,
`/start`, `/complete`, `/release`; `POST /tasks/{id}/reassign {user_id}` and `POST /tasks`
(OTHER) and `/cancel` need TASKS_MANAGE. Emits task.created, task.completed. No scoring or
disciplinary metrics.

## notifications (Agent G)
Entities: Notification(audience: staff|table_session, location, table_session_id, kind,
title, body, dedup_key unique, created_at), NotificationRead(user_id), Delivery(channel,
status PENDING/SENT/FAILED/DEAD, attempts, next_attempt_at, provider_message_id,
last_error). Port `NotificationChannel.send(...)` with `InAppChannel` (immediately SENT)
and `FakeExternalChannel` (configurable failures, for tests). Periodic job
(`registry.add_job`) sends pending external deliveries with backoff; dedup means a retried
send never produces a second customer message. Never include payment details.
Consumers: order.submitted/accepted/rejected/ready/cancelled, payment.succeeded/failed,
table.assistance_requested, table.payment_completed, task.created.
API: `GET /notifications` (staff, NOTIFICATIONS_READ, unread first), `POST
/notifications/{id}/read`; `GET /api/v1/customer/notifications` (own session only).

## analytics (Agent G)
Read models built only from events (never other modules' tables): order facts, item sales,
payment facts, refunds, table session durations, service times (submitted→ready,
ready→served). Business date computed in location timezone (via
`restaurants.public.get_location_settings`). Consumers are idempotent upserts.
API (REPORTS_READ): `GET /reports/sales?from=&to=` (dates in location tz), `/reports/items`,
`/reports/service-times` (avg, p50, p90 in seconds), `/reports/payments` (collected, tips,
refunds, net, by method, bills settled). README defines every metric: numerator,
denominator, timezone, exclusions, source events, freshness ("near-real-time; eventual").
