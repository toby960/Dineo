# billing module

Owner: Agent C. Spec: `docs/architecture/MODULE_CATALOG.md` § billing, CLAUDE.md §7.7.

## Purpose

Compute and keep the bill of a table session: lines from billable orders, discounts, service
charge, taxes, totals, payments applied, tips and refunds recorded. Emits `bill.created` (the
table stops taking orders) and `bill.settled` (the table can be cleared).

**Non-goals:** taking money (payments), table availability (tables; a settled bill never makes
a table AVAILABLE), splitting by items, voiding bills (status `VOID` is reserved), invoices.

## Layout

```
domain/calculation.py          pure bill calculation, proportional allocation, equal split
domain/model.py                BillStatus, BILL_LIFECYCLE, balance/overpayment/status rules
application/services.py        preview, create-or-get, recalculate, discounts, payments, refunds, split
application/public_queries.py  get_payable_bill (public.py contract)
application/consumers.py       subscribe(registry)
infrastructure/models.py       billing_* tables
api/                           routes, schemas, customer-session dependency
migrations/versions/           billing_0001 (branch label "billing")
```

## Entities (tables)

| Table | Purpose |
|---|---|
| `billing_bills` | Bill: table_session_id (**unique among non-VOID bills**), table_id/label, location, currency, `settings_version`, status, subtotal, discount, service_charge, tax (+`tax_included`), total, paid, tip, refunded, tax breakdown (JSON), allow_tips / allow_custom_tip / tip_options_percent (snapshot), version, opened_by, settled_at |
| `billing_bill_lines` | Line snapshot: order id/number, order_item_id, menu_item_id, name, quantity, unit price, line total, allocated discount, effective tax category + rate, tax, modifiers |
| `billing_bill_discounts` | kind `percent`/`amount`, value, reason, created_by |
| `billing_bill_payments` | One row per `payment_id` (unique): amount, tip, currency, method, provider, `applied` |
| `billing_bill_refunds` | One row per `refund_id` (unique): payment_id, amount |

All rows carry `tenant_id`; queries filter by tenant (and location / session).

## Calculation — order of operations

Pure function `domain.calculation.calculate_bill(lines, settings, discounts)`; integer minor
units; `Decimal` percents; **round half-up per line**.

1. **subtotal** = Σ line_total (unit price incl. modifiers × qty, from
   `ordering.public.list_billable_orders`; cancelled items/orders excluded).
2. **discount** = Σ percent discounts (each `round(subtotal × p / 100)`) + Σ amount discounts,
   capped at subtotal. It is **pro-rated across lines** in proportion to line_total by the
   largest-remainder method (floors, then leftover minor units to the largest fractional
   remainders, ties to the earlier line), so Σ line discounts == discount exactly.
3. **line net** = line_total − line discount.
4. **service charge** = `round((subtotal − discount) × service_charge_percent / 100)`.
5. **tax per line** on line net at the rate of its tax category (unknown category ⇒
   `standard`):
   - `prices_include_tax=false`: `round(net × r / 100)` — added to the total;
   - `prices_include_tax=true`: `round(net × r / (100 + r))` — already contained, not added.
   If `service_charge_taxable`, the service charge is taxed the same way at the `standard` rate.
6. **total** = subtotal − discount + service charge + (exclusive tax only).
   `balance_due = max(total − paid, 0)`; `overpaid = max(paid − total, 0)`.

Zero-decimal currencies (JPY, KRW) need nothing special: amounts are already whole minor units.
The tax breakdown (`taxes`) groups taxable base and tax per category (service-charge tax lands
in `standard`).

**Settings snapshot:** the bill stores the restaurants `settings_version` it was created with.
Every recalculation of that bill uses exactly that version
(`restaurants.public.get_location_settings_version`; version 0 = defaults), so later settings
changes never alter an existing bill. Tip options are snapshotted on the bill.

## Lifecycle & money rules

`OPEN → PARTIALLY_PAID → SETTLED`, `OPEN → SETTLED`, (`OPEN → VOID` reserved).

- `paid` = Σ applied payment `amount_minor` (tips excluded); `tip` = Σ payment `tip_minor`
  (not part of total).
- paid ≥ total (with ≥1 line) ⇒ SETTLED + `bill.settled.v1` exactly once. A fully comped bill
  (100% discount) or a bill of zero-priced items settles immediately.
- **Refunds do not increase the balance and never reopen a bill**; they only add to
  `refunded_minor` (+ audit `bill.refund_recorded`).
- Overpayment (incl. a payment after settlement) is applied, recorded and audited
  (`bill.overpayment`) — the consumer never raises. Currency mismatch or a VOID bill ⇒ the
  payment is recorded with `applied=false` and audited (`bill.payment_not_applied`).
- An ACTIVE bill (OPEN/PARTIALLY_PAID) is recalculated when an order of its session is
  submitted, cancelled (incl. single items) or rejected (audit `bill.recalculated` when the
  total changes). If a recalculation leaves the bill paid above its new total (an item cancelled
  after a partial payment), it settles and the overpayment is audited (`bill.overpayment`,
  `reason`) so a guest can be refunded.
- A SETTLED bill is an immutable snapshot and is never recalculated. An order arriving for it is
  audited `bill.order_after_settlement`; a paid order that is later cancelled or rejected is
  audited `bill.order_changed_after_settlement` (`change`, `order_id`, totals) for a refund.
- Discounts: only while OPEN with nothing paid (409 `BILL_HAS_PAYMENTS` / `BILL_NOT_OPEN`);
  audited `bill.discount_applied` with before/after totals. `amount_minor` ≤ 10^12; `reason` has
  control/invisible characters (incl. NUL) removed and must keep printable text (else 422).

### Concurrency

- Bill creation takes the same transaction-scoped advisory lock on the table session as
  ordering's submit, so an order and the bill are never created concurrently; the partial
  unique index guarantees one non-void bill per session.
- `bill.created` is applied by tables asynchronously; an order that slips in before tables
  moves the table to PAYMENT_PENDING is picked up by the `order.submitted` recalculation.
- Payment/refund consumers lock the bill row (`FOR UPDATE`) and dedupe by
  `payment_id` / `refund_id` (unique) in addition to the dispatcher inbox.

## API

Customer (table-session token; tenant/location/session come only from it):

| Method | Path | Notes |
|---|---|---|
| GET | `/api/v1/customer/bill/preview` | Read-only: never persists or emits. If the bill exists it is returned; otherwise a computed bill with `id: null, status: "PREVIEW"` (current settings, no discounts; zeros if nothing ordered) |
| POST | `/api/v1/customer/bill` | Request the bill: **201** on creation (emits `bill.created` ⇒ table PAYMENT_PENDING), **200** if it already exists. 409 `NOTHING_TO_BILL`, `CURRENCY_MISMATCH`, `TABLE_SESSION_CLOSED` |
| GET | `/api/v1/customer/bill` | 404 `BILL_NOT_FOUND` before it was requested |
| POST | `/api/v1/customer/bill/split` | `{mode: "equal", parts}` ⇒ `{bill_id, mode, parts, currency, balance_due_minor, allocations: [{part, amount_minor}]}`; Σ allocations == balance due (remainder to the first parts). 422 `SPLIT_DISABLED` (policy), `INVALID_SPLIT_PARTS` (not 2..20); 409 `BILL_NOTHING_DUE`. Nothing is stored |

Bill body (`BillOut`; customer `CustomerBillOut` adds `split_allowed`): `id, status,
table_session_id, table_id, table_label, currency, settings_version, subtotal_minor,
discount_minor, service_charge_minor, tax_minor, tax_included, total_minor, paid_minor,
tip_minor, refunded_minor, balance_due_minor, overpaid_minor, allow_tips, allow_custom_tip,
tip_options_percent, lines: [{order_id, order_number, order_item_id, menu_item_id, name,
quantity, unit_price_minor, line_total_minor, discount_minor, tax_category, tax_percent,
tax_minor, modifiers: [{name, price_delta_minor}]}], taxes: [{category, name, percent,
taxable_minor, tax_minor}], discounts: [{id, kind, percent, amount_minor, reason,
created_at}], created_at, settled_at`. Percents are decimal strings.

Staff, under `/api/v1/locations/{location_id}`:

| Method | Path | Permission | Notes |
|---|---|---|---|
| GET | `/bills?status=&limit=50&offset=0` | BILLING_READ | `{items, total, limit, offset}`, newest first |
| GET | `/bills/{id}` | BILLING_READ | |
| POST | `/table-sessions/{table_session_id}/bill` | BILLING_READ | create-or-get (201/200) for a session of this location |
| POST | `/bills/{id}/discounts` | BILLING_MANAGE | `{kind: "percent", percent: "10", reason}` or `{kind: "amount", amount_minor, reason}`; 201 with the bill |

Default roles: cashier and manager/admin can discount; server and auditor can read; kitchen
cannot read bills.

## Events

Emitted: `bill.created.v1` (on creation), `bill.settled.v1` (once, on settlement).
`aggregate_version` = bill version.

Consumed (consumer names): `payment.succeeded.v1` (`billing.apply_payment`),
`payment.refunded.v1` (`billing.record_refund`), `order.submitted.v1`
(`billing.order_submitted`), `order.cancelled.v1` (`billing.order_cancelled`),
`order.rejected.v1` (`billing.order_rejected`).

## Public interface (`public.py`)

`get_payable_bill(session, tenant_id, bill_id) -> PayableBill` — read-only; NotFound
(`BILL_NOT_FOUND`) for unknown/other-tenant bills. `balance_due_minor = max(total − paid, 0)`.

## Tests

```
SMARTSERVE_MODULES=identity,restaurants,menu,tables,kitchen,tasks,ordering,billing,payments,notifications,analytics \
  uv run pytest modules/ordering modules/billing tests
```

- Unit: tax exclusive/inclusive, multiple categories, per-line rounding, category fallback,
  percent & amount discounts pro-rated, discount cap, service charge taxable/non-taxable
  (exclusive & inclusive, after discount), JPY, empty bill, allocation and split invariants,
  status/balance rules.
- API (real menu/tables/ordering/payments modules): preview is read-only, create once +
  table PAYMENT_PENDING, nothing to bill, service charge + settings-version snapshot through
  recalculation, tax-inclusive prices, duplicate `payment.succeeded` applied once ⇒ SETTLED +
  one `bill.settled` ⇒ table PAID_AWAITING_CLEARANCE + orders COMPLETED, `get_payable_bill`
  contract, partial payments/overpayment/currency mismatch audits, refunds recorded once
  without reopening, real payment through the fake provider webhook, discount permissions /
  validation / audit / blocked after payment, full comp and zero-priced bills settle,
  equal split, staff endpoints/permissions/tenant isolation, recalculation after an order is
  cancelled, and a contract sweep of every `order.*`/`bill.*` event emitted.

## Known limitations

- Equal split only (no split by items or custom amounts); allocations are not persisted.
- No bill void / reopen workflow (`VOID` reserved). No invoices/receipts documents.
- Discounts are bill-level only (no line-level comps); they cannot be removed in R1.
- Service-charge tax uses the `standard` rate rather than a per-category blend.
- A refund is informational for billing; reconciliation of refunds lives in payments.
