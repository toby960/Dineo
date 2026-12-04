# analytics

Event-built read models and Release 1 reports (CLAUDE.md §7.13).

## Purpose / non-goals
- Purpose: sales, item mix, service times and payment reports per location, built **only**
  from domain events (never other modules' tables).
- Non-goals (R1): forecasts/estimates (only *actual* values are reported), multi-location
  roll-ups, inventory variance, exports, tax reporting (order events carry pre-tax subtotals).

## Read models (tables, keyed by `(tenant_id, <aggregate id>)`)
| Table | Built from |
|---|---|
| `analytics_order_facts` | order.submitted / rejected / ready / served / cancelled |
| `analytics_order_item_facts` | order.submitted (items), order.cancelled (item ids) |
| `analytics_payment_facts` | payment.initiated / succeeded / failed |
| `analytics_refund_facts` | payment.refunded (keyed by refund_id) |
| `analytics_bill_facts` | bill.settled |
| `analytics_table_session_facts` | table.session_opened / closed |

Consumers (`analytics.<purpose>`) are idempotent upserts: `INSERT … ON CONFLICT DO NOTHING`
then `SELECT … FOR UPDATE`; first fact wins for each timestamp/value, so redelivery or two
events describing the same fact (e.g. two `payment.succeeded` for one `payment_id`) count once.
Columns fill independently, so out-of-order arrival (served before submitted, initiated after
succeeded, cancel before submit) is handled; a payment's `SUCCEEDED` status is final.
Invalid payloads/events without location are logged and skipped.

**Business date**: an event's `occurred_at` converted to the location timezone
(`restaurants.public.get_location_settings`) at processing time; orders use submission
time, payments the success (else failure) time, refunds the refund time, bills the settle
time, table sessions the open time. Later timezone changes do not rewrite stored dates.

## API (all `REPORTS_READ`, `GET /api/v1/locations/{location_id}/reports/...`)
Query: `from`, `to` = business dates (inclusive, location timezone, `YYYY-MM-DD`). Missing
both ⇒ today; one ⇒ that single day. `to < from` or span > 366 days ⇒ 422
`REPORT_RANGE_INVALID`. Every response includes `location_id, date_from, date_to, timezone,
currency, generated_at, freshness`.
- `/sales` — `totals` + zero-filled `days[]`.
- `/items` — per menu item, sorted by quantity then net sales.
- `/service-times` — `submitted_to_ready`, `ready_to_served`, `submitted_to_served`,
  `table_session_duration`, each `{count, avg_seconds, p50_seconds, p90_seconds}`.
- `/payments` — totals, `by_method[]`, refunds, failed payments, settled bills.

## Metric definitions
Common to all metrics: scope = one tenant **and** one location (mandatory); timezone = the
location timezone; money = integer minor units in the location currency (facts in other
currencies are excluded); values are **actual** (no estimates); freshness =
"near-real-time; eventual" (event-driven, typically seconds behind; a fact appears once its
event is dispatched). "Counted order" = order with `order.submitted` in range that is neither
rejected nor wholly cancelled.

| Metric | Numerator | Denominator | Exclusions | Source events |
|---|---|---|---|---|
| orders_count | # counted orders | – | rejected, wholly cancelled, other currency, orders never submitted | order.submitted, .rejected, .cancelled |
| net_sales_minor | Σ `line_total_minor` of non-cancelled items of counted orders (pre-tax, pre-service-charge, pre-discount) | – | cancelled items, excluded orders | order.submitted, order.cancelled |
| items_sold | Σ quantity of non-cancelled items of counted orders | – | as above | order.submitted, order.cancelled |
| average_order_value_minor | net_sales_minor | orders_count | 0 when no orders; rounded half-up to a minor unit | as above |
| cancelled_orders_count | # wholly cancelled (not rejected) orders submitted in range | – | – | order.cancelled (whole_order) |
| rejected_orders_count | # rejected orders submitted in range | – | – | order.rejected |
| cancelled_items_count | # cancelled item lines on counted orders | – | – | order.cancelled |
| item quantity_sold / net_sales_minor / orders_count | per `menu_item_id`: Σ qty / Σ line total / # distinct orders | – | cancelled items, excluded orders | order.submitted, order.cancelled |
| submitted_to_ready | `ready_at − submitted_at` (first ready) per counted order | # orders with both | negative durations, orders without both timestamps | order.submitted, order.ready |
| ready_to_served | `served_at − ready_at` | # orders with both | as above | order.ready, order.served |
| submitted_to_served | `served_at − submitted_at` | # orders with both | as above | order.submitted, order.served |
| table_session_duration | `closed_at − opened_at` of sessions opened in range | # closed sessions | open sessions, negative | table.session_opened/closed |
| avg_seconds | Σ durations | count | – ; rounded half-up to whole seconds | – |
| p50 / p90 | nearest-rank: value at rank ⌈p/100·n⌉ of ascending durations | – | rounded half-up | – |
| payments_count | # payments with status SUCCEEDED, success date in range | – | failed/initiated-only, other currency | payment.succeeded |
| amount_minor | Σ `amount_minor` (applied to bill balances) of succeeded payments | – | as above | payment.succeeded |
| tips_minor | Σ `tip_minor` of succeeded payments | – | as above | payment.succeeded |
| collected_minor | amount_minor + tips_minor | – | as above | payment.succeeded |
| refunds_count / refunds_minor | # / Σ refunds by refund date (keyed by refund_id) | – | other currency | payment.refunded |
| net_collected_minor | collected_minor − refunds_minor | – | refunds are dated by refund date, not by the original payment | payment.succeeded, payment.refunded |
| failed_payments_count | # payments whose final status is FAILED, failure date in range | – | payments that later succeeded | payment.failed |
| bills_settled_count / bills_settled_total_minor | # / Σ `total_minor` of bills settled in range | – | other currency | bill.settled |
| by_method | the payment metrics above grouped by `method` | – | – | payment.succeeded |

## Dependencies
`identity.public` (staff auth), `restaurants.public` (timezone, currency), contracts,
shared_kernel. Emits no events.

## Tests
`SMARTSERVE_MODULES=identity,restaurants,notifications,analytics uv run pytest modules/analytics tests`
- unit: business date across midnight/DST in America/New_York, AOV rounding, nearest-rank
  percentiles, duration stats, range validation.
- api/integration: a synthetic day (duplicates, out-of-order, cross-midnight order, partial
  and whole cancellation, rejection, other currency, payments/tips/refunds/bills), redelivery
  idempotency, 401/403 (kitchen, server)/404 cross-tenant/422, default range.

- `test_reports_qa.py`: hand-computed sales/AOV/item mix across both 2026 DST changes (23h and
  25h business days), nearest-rank percentiles, two-location scoping (incl. location-scoped staff),
  range edges (366 days, invalid dates), empty ranges; `test_route_sweep.py`.

## Known limitations
- **Table utilization** (CLAUDE.md §7.13) is not reported: it needs the number of tables and the
  open hours per location, which no public interface exposes to analytics yet. Only
  `table_session_duration` exists.
- Aggregation is done per request (Python percentiles over per-order rows); fine for pilot
  volumes, materialised daily aggregates are a follow-up once load tests justify them.
- Read models only see events dispatched after the module was enabled; no replay/backfill
  tool yet. Refund amounts are not attributed to payment methods.
- Business dates are fixed at processing time; a later timezone change does not re-date facts.
