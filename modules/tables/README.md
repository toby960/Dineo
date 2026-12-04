# tables

Owner: Agent B. Spec: `docs/architecture/MODULE_CATALOG.md#tables`, CLAUDE.md §7.4.

## Purpose
Physical tables, QR tokens, customer table sessions (the customer identity for all
`/api/v1/customer/*` routes) and the table lifecycle that the floor staff work from.

Non-goals (R1): reservations, table merging/splitting, server assignment, LED/hardware
projections, idle-session sweeping (`table_session_idle_timeout_minutes` is not enforced yet;
token TTL `table_token_ttl_seconds` bounds a device's access).

## Entities
| Table | Notes |
|---|---|
| `tables_tables` | label (unique per location), capacity, status, status_changed_at, `version` (bumped per transition = event `aggregate_version`), `qr_token` (256-bit `new_opaque_token`, globally unique), qr_rotated_at, assistance flag/reason, out_of_service_reason, `current_session_id` |
| `tables_sessions` | OPEN/CLOSED, opened/closed_at, close_reason, closed_by; partial unique index: one OPEN session per table |
| `tables_session_devices` | opaque random device ids that joined a session |
| `tables_status_history` | every transition with actor and reason |

`current_session_id` is the most recent session; it stays set after the session closes
(VACATED/CLEANING, so cleaning tasks can be matched) and is cleared on AVAILABLE/OUT_OF_SERVICE.

## Lifecycle (`domain/lifecycle.py`)
`AVAILABLE → SESSION_OPEN → ORDERING → ACTIVE_DINING → PAYMENT_PENDING → PAID_AWAITING_CLEARANCE → VACATED → CLEANING → AVAILABLE`
* SESSION_OPEN/ORDERING/ACTIVE_DINING → PAYMENT_PENDING (bill opened); ORDERING and
  ACTIVE_DINING re-enter themselves (no-op, no event).
* Any occupied state → VACATED (staff; closes the session). VACATED → AVAILABLE allowed
  (cleaning completed without "start").
* Any non-OUT_OF_SERVICE state → OUT_OF_SERVICE (service also requires no open session) → AVAILABLE.
* `PAYMENT_EXCEPTION` reserved (no inbound transition). Assistance is a flag, not a state.
* **Payment never makes a table AVAILABLE**: PAID_AWAITING_CLEARANCE only leads to VACATED.

Orderable: SESSION_OPEN, ORDERING, ACTIVE_DINING. Joinable: those + PAYMENT_PENDING.

## Customer API
* `POST /api/v1/tables/qr/{qr_token}/sessions` — no auth; rate-limited 30/min per client IP
  and 20/min per token. Unknown/malformed token (length outside 20–100 or any character outside
the URL-safe base64 alphabet, e.g. `%00`) ⇒ 404 "Not found" without touching the database. AVAILABLE ⇒ opens
  (201); open session ⇒ joins (200) if `shared_table_sessions`, else 409 `TABLE_OCCUPIED`
  (a device already holding a token for that session may always re-scan); other states
  ⇒ 409 `TABLE_NOT_AVAILABLE`. Returns `{table_session_id, table_label, location_id,
  location_name, token, csrf_token, joined}` and sets `ss_table` (httpOnly) + `ss_table_csrf`.
* `GET /api/v1/customer/session`, `POST /api/v1/customer/assistance {reason}` (enum
  help|allergy_question|payment|order_issue|other; 5/min per session; emits once while pending).

`require_table_session()` accepts `X-Table-Session` (no CSRF) or the `ss_table` cookie
(unsafe methods need `X-CSRF-Token` == `ss_table_csrf`, else 403 `CSRF_FAILED`). The token
("table" kind; claims tid/lid/tbl/sid/dev) must match an OPEN session that is the table's
current session in the same tenant/location, else 401 (`TABLE_SESSION_REQUIRED`,
`TOKEN_INVALID`, `TOKEN_EXPIRED`, `TABLE_SESSION_CLOSED`).

## Staff API (`/api/v1/locations/{location_id}/tables`)
`tables.manage`: `POST /`, `PATCH /{id}`, `GET /{id}/qr` (`{url, svg}`; url =
`{public_web_url}/t/{token}`), `POST /{id}/qr/rotate` (old token stops working immediately;
open session unaffected; audited), `POST /{id}/out-of-service {reason?}` (409
`TABLE_HAS_OPEN_SESSION`), `POST /{id}/return-to-service`.
`tables.operate`: `GET /` (floor view: status, minutes in status, current session + device
count, assistance flag; never the QR token), `GET /{id}`, `GET /{id}/history`,
`POST /{id}/vacate {reason?}` (audited), `/cleaning/start`, `/cleaning/complete`,
`/assistance/clear`, `POST /{id}/session/close {reason}` (force-close + vacate; 409 `NO_OPEN_SESSION`).

## Events
Emitted (aggregate = table): `table.status_changed.v1` (every real transition),
`table.session_opened.v1`, `table.session_closed.v1`, `table.vacated.v1`,
`table.available.v1`, `table.assistance_requested.v1`, `table.assistance_cleared.v1`
(staff clear, or session closed while a request was pending), `table.payment_completed.v1`
(with `table_label`).

Consumed (`application/consumers.py`; ignored unless the event's session is the table's
current OPEN session, always tenant-scoped, state-checked so duplicates/late events are no-ops):
| Event | Effect |
|---|---|
| order.submitted | SESSION_OPEN → ORDERING |
| order.served | ORDERING → ACTIVE_DINING (steps through ORDERING if submitted not yet applied) |
| bill.created | orderable → PAYMENT_PENDING |
| bill.settled | → PAID_AWAITING_CLEARANCE (+ table.payment_completed once); steps through PAYMENT_PENDING if needed |
| task.completed CLEAN_TABLE | VACATED/CLEANING → AVAILABLE if `auto_available_after_cleaning` |
| task.completed ASSIST_TABLE | clears assistance flag |

## Public interface
`require_table_session`, `get_table_session` (NotFound for unknown/other tenant),
`assert_session_accepts_orders` (takes a FOR SHARE lock on the table row so an order cannot
race a bill being opened; 409 `TABLE_SESSION_NOT_ORDERABLE`).

## Dependencies
`identity.public` (staff auth, `get_location_info`), `restaurants.public.get_location_settings`
(`shared_table_sessions`, `auto_available_after_cleaning`), `shared_kernel` (tokens, ratelimit, events, audit).

## Tests
`tests/unit/test_lifecycle.py` (all transitions incl. invalid ones), `tests/api/test_tables_api.py`
(auth/403/404 wrong tenant/422/404, QR + rotation, rate limit, open/join/occupied, CSRF,
closed-session 401, cross-table isolation, staff operations, public queries),
`tests/api/test_tables_consumers.py` (full event-driven lifecycle, duplicates, out-of-order,
stale session, other tenant, auto-available setting), `tests/api/test_tables_qa.py` (token
alphabet/entropy/rotation, expired and closed-session token reuse, two devices, invalid staff
transitions incl. OUT_OF_SERVICE, NUL/oversize reasons, wrong tenant on every staff route) and
`tests/api/test_route_sweep.py`.

## Known limitations
* Rate limiter is in-process (single instance); client IP is the direct peer (configure
  proxy headers before deploying behind a load balancer).
* No idle-session expiry job; abandoned sessions are closed by staff (`/session/close`).
* Self-transitions (another order while ORDERING) record no history/event.
* There is no `bill.voided`/`bill.reopened` event: if a bill is voided while the table is
  PAYMENT_PENDING, the table cannot return to ORDERING (staff must vacate). Needs a contract.
* A deactivated location blocks new scans but does not revoke already-issued customer tokens.
