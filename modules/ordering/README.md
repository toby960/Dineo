# ordering module

Owner: Agent C. Spec: `docs/architecture/MODULE_CATALOG.md` § ordering, CLAUDE.md §7.5.

## Purpose

Turn a customer's (or a server's) cart into an immutable, server-priced order for a table
session, route it to the kitchen through events, and track its lifecycle until it is served and
paid for.

**Non-goals:** carts (they live in the browser in R1), bills/taxes/service charge (billing),
kitchen tickets (kitchen), table lifecycle (tables), payments. No pay-before-preparation flow
in R1 (see limitations).

## Layout

```
domain/model.py               statuses, ORDER_LIFECYCLE, pure rules: modifier validation,
                              line pricing, text sanitizing, business date, order number
application/services.py       submit / accept / reject / cancel / serve, kitchen-event effects
application/public_queries.py list_billable_orders, has_unfinished_orders (public.py contract)
application/consumers.py      subscribe(registry)
infrastructure/models.py      ordering_* tables
api/                          routes, schemas, customer-session dependency
migrations/versions/          ordering_0001 (branch label "ordering")
```

## Entities (tables)

| Table | Purpose |
|---|---|
| `ordering_orders` | Order: number, business_date, table_session_id, table_id, table_label, source (`customer_qr`/`staff`), status, menu_version_id, currency, subtotal_minor (non-cancelled items; 0 once the order is cancelled), requires_acceptance, placed_by (actor), status_reason, version, timestamps per status (submitted/accepted/rejected/preparation_started/ready/served/completed/cancelled) |
| `ordering_order_items` | Immutable snapshot: menu_item_id, name, quantity 1..50, base/unit/line price, tax_category, station_ids, sanitized special_instructions (≤200), status QUEUED/PREPARING/READY/CANCELLED + timestamps |
| `ordering_item_modifiers` | Snapshot of chosen options: group id/name, option id/name, price delta |
| `ordering_status_history` | from → to, actor, reason, details, at (item-level cancellations are recorded as same-status rows with details) |
| `ordering_counters` | (location_id, business_date) → last order number |

Every row has `tenant_id`; every query filters by tenant (and location / table session).
Other tenants' or other sessions' orders return 404.

## Order number

Per location, per **business day in the location's timezone** (restaurants settings). Allocated by
one atomic `INSERT … ON CONFLICT DO UPDATE SET last_value = last_value + 1 RETURNING` on
`ordering_counters`, run in **its own autocommit statement** on a small dedicated pool
(`infrastructure/counters.py`), after validation. The counter row is locked for that single
statement only, so submits of one location are not serialized until commit (load test LT-4).
Numbers are unique per `(location_id, business_date, number)` and increase in allocation order,
formatted zero-padded to four digits (`"0001"`, `"12345"` past 9999). A submit that fails after
allocating leaves a gap. Idempotent replays return the stored response (same number).

## Lifecycle

```
SUBMITTED ─► ACCEPTED ─► IN_PREPARATION ─► READY ─► SERVED ─────────────► COMPLETED
   │  ╲          │  ╲            │  ╲           │ ╲                            ▲
   │   ╲► REJECTED  ╲► SERVED*     ╲► SERVED*     ╲► PARTIALLY_FULFILLED ──────┘
   ▼                                 ▲
CANCELLED ◄── ACCEPTED / IN_PREPARATION / READY (staff only)
```

- `order_acceptance=auto`: submit emits `order.submitted` (`requires_acceptance=false`) and
  `order.accepted` in the same transaction. `manual`: SUBMITTED until staff accept/reject.
- `ACCEPTED → IN_PREPARATION` on the first `order.item_preparation_started` **or**
  `order.item_ready` (out-of-order safe). `→ READY` when every non-cancelled item is READY;
  `order.ready` is emitted exactly once (guarded by the transition).
- `SERVED*`: staff may serve an ACCEPTED/IN_PREPARATION order (paper / KDS-down fallback);
  the history row has reason `served_before_ready`.
- `PARTIALLY_FULFILLED`: served after preparation started with some items cancelled.
- SERVED / PARTIALLY_FULFILLED → COMPLETED on `bill.settled` for the session.
- `DRAFT` and `CANCEL_REQUESTED` are reserved (no transitions in R1).
- Every transition writes a history row and emits `order.status_changed.v1`.

## Submit rules (server recalculates everything)

1. `payment_timing=before_preparation` ⇒ 409 `PAYMENT_TIMING_UNSUPPORTED`.
2. Transaction-scoped advisory lock on the table session (same key billing uses when creating
   the bill), then `tables.public.assert_session_accepts_orders` (shared row lock on the table)
   ⇒ 409 `TABLE_SESSION_NOT_ORDERABLE` (e.g. PAYMENT_PENDING).
3. `menu.public.get_orderable_items` (published version + live availability): missing or 86'd
   items ⇒ 409 `ORDER_ITEM_UNAVAILABLE`, `details=[{menu_item_id, reason: not_on_menu|unavailable}]`.
   No published menu ⇒ 404 `MENU_NOT_PUBLISHED` (from menu).
4. Modifiers: options must belong to the item's groups, be available, not repeat, and satisfy
   each group's min/max ⇒ 422 `INVALID_MODIFIERS`, `details=[{line, menu_item_id, reason,
   modifier_option_id|modifier_group_id}]` (reasons `unknown_option`, `option_unavailable`,
   `duplicate_option`, `too_few_selected`, `too_many_selected`).
5. Menu currency must equal the location currency ⇒ 409 `CURRENCY_MISMATCH`.
6. Price: `unit = base + Σ option deltas` (floored at 0), `line = unit × quantity`,
   `subtotal = Σ lines`. Request schemas have no price fields and `extra="forbid"` (422).
7. `special_instructions`: ≤200 chars (422 above), then NUL/control/invisible-format characters
   are removed, tabs/newlines become spaces, trimmed, empty ⇒ null. Same text goes to events.
   Escaping for display is the UI's job.

Idempotency: `Idempotency-Key` header required (8–200 chars). Scope: the table session
(customer) or the location (staff). Same key + same body ⇒ the same order (stored response);
same key + different body ⇒ 422 `IDEMPOTENCY_KEY_REUSED`; concurrent duplicates block on the
key row and replay.

## API

Customer (`X-Table-Session` header or `ss_table` cookie + CSRF; tenant/location/session come
only from the token):

| Method | Path | Notes |
|---|---|---|
| POST | `/api/v1/customer/orders` | Body `{items: [{menu_item_id, quantity=1 (1..50), modifier_option_ids=[] (≤30), special_instructions?}] (1..50)}`. Idempotency-Key. 201 `CustomerOrderOut` |
| GET | `/api/v1/customer/orders` | `{items: [CustomerOrderOut]}` — all orders of the session (all devices), newest first |
| GET | `/api/v1/customer/orders/{id}` | 404 for other sessions |
| POST | `/api/v1/customer/orders/{id}/cancel` | Only SUBMITTED/ACCEPTED and within `customer_cancel_window_seconds` of submission; else 409 `CANCEL_WINDOW_CLOSED`. Repeat on a cancelled order ⇒ 200 |

`OrderOut`: `id, number, status, source, table_session_id, table_id, table_label, currency,
subtotal_minor, requires_acceptance, menu_version_id, status_reason, submitted_at, accepted_at,
rejected_at, preparation_started_at, ready_at, served_at, completed_at, cancelled_at,
items: [{id, menu_item_id, name, quantity, unit_price_minor, line_total_minor, tax_category,
status, special_instructions, modifiers: [{modifier_option_id, group_name, name,
price_delta_minor}]}]`. `CustomerOrderOut` adds `cancellable_until` (null when the customer can
no longer cancel). `StaffOrderOut` adds `placed_by_type, placed_by_id, history: [{from_status,
to_status, actor_type, actor_id, reason, occurred_at}]`.

Staff, under `/api/v1/locations/{location_id}`:

| Method | Path | Permission | Notes |
|---|---|---|---|
| GET | `/orders?status=&table_session_id=&limit=50&offset=0` | ORDERS_READ | `{items: [OrderOut], total, limit, offset}`; `status` repeatable or comma-separated; unknown ⇒ 422 |
| GET | `/orders/{id}` | ORDERS_READ | `StaffOrderOut` |
| POST | `/orders` | ORDERS_CREATE | `{table_session_id, items}` + Idempotency-Key; source `staff`; 201 `StaffOrderOut` |
| POST | `/orders/{id}/accept` | ORDERS_MANAGE | SUBMITTED only (repeat ⇒ 200) |
| POST | `/orders/{id}/reject` | ORDERS_MANAGE | `{reason}`; SUBMITTED only; audited |
| POST | `/orders/{id}/cancel` | ORDERS_MANAGE | `{reason, order_item_ids?}`; whole order (SUBMITTED…READY) or items (409 `ORDER_NOT_CANCELLABLE` once served); cancelling the last live item cancels the order; audited |
| POST | `/orders/{id}/serve` | ORDERS_MANAGE | ACCEPTED/IN_PREPARATION/READY ⇒ SERVED or PARTIALLY_FULFILLED; else 409 `ORDER_NOT_SERVABLE`; repeat ⇒ 200 |

Default roles: server and manager/admin manage orders; kitchen can read but not accept/serve
(403); cashier/auditor read.

## Events

Emitted (payloads in `contracts.events`, via the outbox in the same transaction):
`order.submitted.v1`, `order.accepted.v1`, `order.rejected.v1`, `order.ready.v1`,
`order.served.v1`, `order.cancelled.v1` (`whole_order`, `order_item_ids`),
`order.status_changed.v1` (every transition). `aggregate_version` = order version.

Consumed (consumer names): `order.item_preparation_started.v1`
(`ordering.item_preparation_started`), `order.item_ready.v1` (`ordering.item_ready`),
`bill.settled.v1` (`ordering.complete_on_bill_settled`). All are idempotent, check current
state, ignore unknown orders/items (logged), and never move an order backwards. Kitchen events
for REJECTED/CANCELLED orders are ignored (their items are never flipped back to
PREPARING/READY).

## Public interface (`public.py`)

- `list_billable_orders(session, tenant_id, table_session_id)` — orders not
  DRAFT/REJECTED/CANCELLED, oldest first, cancelled items removed.
- `has_unfinished_orders(session, tenant_id, table_session_id)` — any
  SUBMITTED/ACCEPTED/IN_PREPARATION/READY.

## Dependencies

`menu.public.get_orderable_items`, `tables.public.assert_session_accepts_orders` /
`require_table_session`, `restaurants.public.get_location_settings`, `identity.public`
(staff auth). Customer routes depend on the single object
`modules.ordering.api.dependencies.customer_session_dependency` (lazy delegate to
`tables.public.require_table_session()`), so tests/integrations can override it with
`app.dependency_overrides[...]`.

## Tests

```
SMARTSERVE_MODULES=identity,restaurants,menu,tables,kitchen,tasks,ordering,billing,payments,notifications,analytics \
  uv run pytest modules/ordering modules/billing tests
```

- Unit (`tests/unit`): lifecycle valid/invalid transitions, modifier validation, pricing,
  sanitizing, business date, numbering, cancel window, readiness.
- API (`tests/api`, real menu/tables/kitchen modules): server pricing + auto-accept + events,
  sanitizing, idempotency (replay, reuse 422, missing key), concurrent duplicate submit,
  browser price fields 422, unavailable/unknown items 409, invalid modifiers 422,
  PAYMENT_PENDING session 409, pay-before-preparation 409, auth/tenant/session isolation,
  manual accept/reject with permissions + audit, kitchen role cannot serve, serve rules,
  customer cancel window, staff item/whole cancellation + audit, out-of-order and duplicate
  kitchen events (`order.ready` once), KDS UI flow, staff list/filters/history, staff-assisted
  order, public queries. Every fetched event is validated with `contracts.events.validate_payload`.

## Known limitations

- `payment_timing=before_preparation` is rejected (409 `PAYMENT_TIMING_UNSUPPORTED`).
- No customer modification of a submitted order (cancel + reorder within the window).
- `CANCEL_REQUESTED` (customer asks staff to cancel) is reserved, not implemented.
- Orders still unfinished when the bill settles are not auto-completed later (they stay
  SERVED/READY…); a sweep can be added if needed.
- Kitchen "recall" does not move an order back from READY.
- Order numbers can have gaps (rolled-back submits) and are only unique per location per day.
