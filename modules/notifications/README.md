# notifications

Asynchronous staff and customer notifications built from domain events (CLAUDE.md §7.12).

## Purpose / non-goals
- Purpose: turn operational facts (orders, payments, assistance, tasks) into a staff feed
  per location, a customer feed per table session, and optional external deliveries
  (SMS/push/pager adapters) with retry, backoff and dead-lettering.
- Non-goals (R1): real SMS/push/email providers, templates per tenant/locale, user
  preferences, marketing messages. Notifications never drive business state.

## Rules
- Only consumes events, so it can never block or fail order creation.
- **Dedup**: every notification has a `dedup_key` = `<fact>:<subject id>:<audience>`
  (e.g. `order.ready:<order_id>:staff`), unique per tenant. Redelivered events (dispatcher
  inbox) *and* distinct events describing the same fact create one notification.
  Exception: `table.assistance_requested` has no request id, so its subject is the event id.
  Keys are bounded to the 255-char column: a longer subject (e.g. the item set of a large
  partial cancellation) is replaced by its SHA-256 (deterministic, so dedup still holds).
- **No payment details**: content never includes amounts, tips, methods, providers,
  provider references or failure reasons; no customer personal data.
- **External delivery**: created `PENDING`; the periodic job `notifications.deliver_due`
  (every 2 s) sends due deliveries (`FOR UPDATE SKIP LOCKED`). Failure ⇒ `FAILED` with
  `next_attempt_at = now + 5s·2^(attempts-1)` (cap 900 s, +0–25 % jitter); after
  `max_attempts` (default 5) ⇒ `DEAD` (terminal, needs operator attention, logged at ERROR).
  Every attempt of a delivery sends the same provider idempotency key
  (`ss-notif-<delivery_id>`), so a retry after an ambiguous failure (provider accepted, response
  lost, or crash before commit) never produces a second customer message.
- In-app deliveries are `SENT` at creation (the row is the message).

## Entities (tables)
| Table | Purpose |
|---|---|
| `notifications_notifications` | id, tenant, location, audience (`staff`/`table_session`), table_session_id, kind, title, body, dedup_key (unique per tenant), source_event_id, created_at |
| `notifications_reads` | (notification_id, user_id) read receipts for staff |
| `notifications_deliveries` | per (notification, channel): status `PENDING/SENT/FAILED/DEAD`, attempts, next_attempt_at, provider_message_id, last_error, sent_at |

Delivery states: `PENDING → SENT`, `PENDING/FAILED → FAILED → … → SENT | DEAD`.

## Events consumed (consumer name `notifications.<purpose>`)
| Event | Staff | Customer (table session) |
|---|---|---|
| order.submitted.v1 | New order (awaiting acceptance if manual) | Order received |
| order.accepted.v1 | – | Order accepted |
| order.rejected.v1 | – | Could not be accepted (generic, ask staff) |
| order.ready.v1 | Ready to serve | Order ready |
| order.cancelled.v1 | Order/items cancelled (each partial item set is its own fact) | Order/part cancelled |
| payment.succeeded.v1 | – | Payment received (no amount) |
| payment.failed.v1 | – | Payment not completed (no reason) |
| table.assistance_requested.v1 | Table needs assistance (reason category) | – |
| table.payment_completed.v1 | Table paid, awaiting clearance | – |
| task.created.v1 | New task: kind | – |

Orders without a table session (phone/manual) produce staff notifications only.
Invalid payloads are logged and skipped (not retried); emits no events.

## API
- `GET /api/v1/locations/{location_id}/notifications?unread_only=&limit=&offset=` —
  `NOTIFICATIONS_READ`; staff feed of the location, unread (for the caller) first, then newest.
  Returns `Page[{id, kind, title, body, created_at, table_session_id, read}]`.
- `POST /api/v1/locations/{location_id}/notifications/{id}/read` — `NOTIFICATIONS_READ`;
  idempotent; 404 for unknown, other-tenant/location or customer notifications.
- `GET /api/v1/customer/notifications` — table-session auth; latest 50 notifications of the
  caller's own session only: `{items: [{id, kind, title, body, created_at}]}`.

## Customer-session dependency wiring
`api/routes.py` holds one module-level object `customer_session_dependency`.
`public.register` calls `customer_router(tables_enabled="tables" in registry.modules)`,
which binds it once to `modules.tables.public.require_table_session()` when tables is
enabled (tables must be registered before notifications), otherwise to a fail-closed
placeholder (401 `TABLE_SESSION_REQUIRED`). The tables implementation is not imported when
tables is disabled, because importing it registers its ORM models. Tests override
`routes.customer_session_dependency` via `app.dependency_overrides` (try/finally).

## Channels / configuration
Port: `application/ports.NotificationChannel.send(OutboundMessage) -> SendResult`
(raise `ChannelError`). Adapters: `InAppChannel`, `FakeExternalChannel` (tests; configurable
failures, provider-side idempotency). `infrastructure.channels.channel_config.configure(channel,
audiences, max_attempts=)` routes audiences to extra channels; default is in-app only.
Real adapters must enforce timeouts and pass the idempotency key to the provider.

## Dependencies
`identity.public` (staff auth), `tables.public` (customer auth), contracts, shared_kernel.

## Tests
`SMARTSERVE_MODULES=identity,restaurants,notifications,analytics uv run pytest modules/notifications tests`
- unit: backoff, dead-after-max, dedup keys, templates (no payment details), fake channel.
- api/integration: feed ordering/read state per user, dedup of duplicate facts, 401/403/404/422,
  cross-tenant 404, customer sees only own session, external failure→retry→exactly one SENT,
  ambiguous failure without duplicate message, dead-letter after max attempts.
- `test_notifications_qa.py`: bounded dedup keys (40-item partial cancel), redelivery bypassing
  the inbox, provider outage → backoff → exactly one message each, no payment details or
  free-text reasons in any template, pagination limits, wrong tenant; `test_route_sweep.py`.

## Known limitations
- Channel configuration is process-local; in-app only until real adapters are configured.
- External sends happen inside the job's DB transaction (row lock held during the call);
  provider idempotency keys make a rollback-after-send safe, but a slow provider holds locks.
- No retention/cleanup job for old notifications yet; no operator API to requeue `DEAD`.
- Customer feed has no read receipts; staff texts are English-only.
