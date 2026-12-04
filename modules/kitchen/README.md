# kitchen (KDS)

Owner: Agent E. Kitchen display system: stations, per-station tickets built from ordering
events, and station actions (start / ready / bump / recall) that report progress back to
ordering through events.

## Non-goals
- Does not own order status, prices or totals (ordering does). KDS state is a projection of
  ordering events plus station actions; it never edits ordering data.
- No printing, prep-time prediction, load balancing between stations, or course pacing (R1).
- No customer-facing data. No AI.

## Entities and invariants
| Table | Purpose |
|---|---|
| `kitchen_stations` | Station(name unique per location, `is_default`, sort, is_active). Exactly one default per location (partial unique index), created lazily as "Kitchen". The default cannot be deactivated or un-defaulted; move the default instead. |
| `kitchen_orders` | Kitchen's per-order projection of lifecycle facts (submitted/accepted/rejected/cancelled items/served). Makes consumers idempotent and order-independent, and is the row lock that serialises all station actions for one order. |
| `kitchen_tickets` | One ticket per (order, station). Timestamps: queued, accepted, started, ready, bumped, recalled, served, voided. |
| `kitchen_ticket_items` | One line per (ticket, order item): name/modifiers snapshot, sanitised special instructions, status, started/ready/voided timestamps. |

- Routing: each order item goes to each of its `station_ids` that is an active station of the
  location (deduplicated); unknown/inactive/empty ⇒ the default station. An item on several
  stations appears on each station's ticket.
- Special instructions and names are sanitised: control/format characters (incl. bidi
  overrides) stripped, whitespace collapsed, capped at 200 chars. KDS clients must render as
  plain text (never HTML).
- A station action only touches that ticket's own lines.

## State machines (`shared_kernel.state_machine`)
Ticket: `PENDING_ACCEPTANCE → QUEUED → IN_PROGRESS → READY → BUMPED` (`BUMPED → READY` = recall;
`QUEUED → READY` allowed; any → `VOID`). Status is derived from lines: no live lines ⇒ VOID;
all live READY ⇒ READY; any started ⇒ IN_PROGRESS; a started ticket never goes back to QUEUED;
PENDING_ACCEPTANCE/BUMPED are explicit gates kept until acted on.

Line: `QUEUED → PREPARING → READY`, `QUEUED → READY`, any → `VOID`.

## API (`/api/v1/locations/{location_id}/kitchen`)
| Method | Path | Permission |
|---|---|---|
| GET | `/stations` | KITCHEN_OPERATE |
| POST | `/stations` `{name, sort?, is_default?}` | SETTINGS_MANAGE (audited) |
| PATCH | `/stations/{id}` `{name?, sort?, is_active?, is_default?}` | SETTINGS_MANAGE (audited) |
| GET | `/tickets?station_id=&view=active\|recent` | KITCHEN_OPERATE |
| POST | `/tickets/{id}/start`, `/ready`, `/bump`, `/recall` | KITCHEN_OPERATE |
| POST | `/ticket-items/{id}/start`, `/ready` | KITCHEN_OPERATE |

`GET /tickets` is the authoritative snapshot for reconnect/resync: `{server_time, view,
station_id, tickets:[...with items]}`. `active` = QUEUED/IN_PROGRESS/READY ordered by priority
then queue time; `recent` = BUMPED/VOID tickets updated in the last 12h (max 50), excluding
tickets that were never visible. Clients replace local state with the snapshot and use realtime
messages only as "refetch" hints.

Actions are idempotent: repeating start/ready/bump/recall returns 200 and emits nothing new.
Errors: 404 `TICKET_NOT_FOUND`/`TICKET_ITEM_NOT_FOUND`/`STATION_NOT_FOUND` (also for other
tenants/locations), 409 `TICKET_NOT_ACCEPTED`, `TICKET_VOID`, `TICKET_ITEM_VOID`,
`TICKET_NOT_READY` (bump), `TICKET_NOT_BUMPED` (recall), `STATION_NAME_TAKEN`,
`DEFAULT_STATION_REQUIRED`.

## Events
Consumed: `order.submitted.v1` (create tickets; PENDING_ACCEPTANCE if `requires_acceptance`),
`order.accepted.v1` (→ QUEUED), `order.rejected.v1` (→ VOID), `order.cancelled.v1` (void the
listed lines, or all if `whole_order`; ticket VOID if nothing left), `order.served.v1`
(served_at; READY tickets → BUMPED).

Emitted (aggregate_id = order_id, actor = the staff member):
- `order.item_preparation_started.v1` — the first time any line of an order item starts, on
  any station (marking a line ready directly also counts as its start and emits this first).
- `order.item_ready.v1` — only when the order item is READY on **every** ticket it appears on;
  `ticket_id`/`station_id` are the ones that completed it. Emitted exactly once per item.

## Failure handling
- Consumers parse with the contract models; invalid payloads / missing `location_id` are logged
  and dropped (retry cannot fix them). They never commit.
- Out of order: accepted/rejected/cancelled/served arriving before submitted are recorded on
  `kitchen_orders` and applied when tickets are created. Duplicate submitted ⇒ no-op.
- Concurrency: every action and consumer locks the `kitchen_orders` row, so two stations
  finishing the same item at once cannot both (or neither) emit `order.item_ready`.
- If the default station insert races, the request/consumer fails and is retried.
- Two managers creating/renaming stations to the same name at once: the loser gets 409
  `STATION_NAME_TAKEN` (unique index, savepoint), never a 500.

## Tests
`modules/kitchen/tests/unit` (state machines, status derivation, routing, item-ready rule,
sanitising) and `tests/api` (routing/snapshot, duplicates, acceptance gating, rejection,
out-of-order, partial cancel, cross-station ready rule and event counts via `platform_outbox`,
bump/recall, served, permissions, tenant isolation), `tests/api/test_kitchen_qa.py` (station
isolation, ready twice, concurrent cross-station ready and bump/recall with forced overlap,
cancel/reject during preparation, snapshot convergence under duplicate/out-of-order delivery,
malformed input, tenant isolation, station-name race) and `tests/api/test_route_sweep.py`.

```
SMARTSERVE_MODULES=identity,restaurants,kitchen,tasks uv run pytest modules/kitchen tests
```

## Known limitations
- Bump/recall/start emit no event when they are not "first start"/"item ready", so other KDS
  screens learn about them only by refetching the snapshot (poll or on any hint).
- `priority` exists but has no API to change it yet (R1: FIFO).
- Order revisions/added items arrive as new orders; a ticket's lines are fixed at creation.
- Station deletion is not supported (deactivate instead); tickets keep their station.
