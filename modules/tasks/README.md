# tasks (staff tasks)

Owner: Agent E. Operational task queue for floor staff: serve ready food, assist a table,
clear a paid table, clean a vacated table, plus manager-created ad-hoc tasks.

## Non-goals
- No performance scoring, rankings or disciplinary metrics; history is for operations and audit.
- No shift scheduling or automatic assignment.
- Does not change table or order state itself; other modules react to `task.completed`.

## Entities and invariants
| Table | Purpose |
|---|---|
| `tasks_tasks` | Task(kind, status, title, notes, table_id/label, table_session_id, order_id, assigned_to, dedup_key, created_by, completed_by, acknowledged/started/completed/cancelled timestamps). `(tenant_id, dedup_key)` unique. |
| `tasks_task_events` | Append-only history: created, claimed, assigned, reassigned, released, started, completed, cancelled (actor, from/to status, assignee, details). |
| `tasks_markers` | Facts that suppress stale tasks under late/out-of-order events (e.g. `serve:{order_id}` once served, `clear:{session}` once vacated, `table_available:{table_id}` with the latest time). |

Dedup keys: `serve:{order_id}`, `clear:{table_session_id}`, `clean:{table_session_id}` (or
`clean:{table_id}:{event_id}` if the vacated event has no session), `assist:{event_id}` (plus at
most one open ASSIST_TABLE per table session), `other:{uuid}`.

Assignment is never completion: a task is completed only by an explicit staff `complete` or by
a system fact (`order.served`, `table.vacated`, `table.available`), and `completed_by` records
which (`staff:{user_id}` or `system:<event>`).

## Lifecycle (`TASK_MACHINE`)
`OPEN → ACKNOWLEDGED (claim) → IN_PROGRESS (start) → COMPLETED`; `OPEN → IN_PROGRESS` (start
auto-claims); release/reassign go back to `OPEN`; any open state → `CANCELLED` (manager);
COMPLETED/CANCELLED are terminal. Reassign sets `assigned_to` but leaves the task `OPEN` until
the assignee claims (acknowledges) it.

Only the assignee may start/complete/release an assigned task; TASKS_MANAGE may act on any.

## API (`/api/v1/locations/{location_id}/tasks`)
| Method | Path | Permission |
|---|---|---|
| GET | `?status=open\|mine\|all&kind=` → `{server_time, tasks}` | TASKS_OPERATE |
| GET | `/{id}` (with history) | TASKS_OPERATE |
| POST | `/{id}/claim`, `/start`, `/complete`, `/release` | TASKS_OPERATE |
| POST | `` (kind OTHER; `Idempotency-Key` required) `{title, notes?, table_id?, table_label?}` | TASKS_MANAGE |
| POST | `/{id}/reassign {user_id}` (audited) | TASKS_MANAGE |
| POST | `/{id}/cancel {reason}` (audited) | TASKS_MANAGE |

Repeated claim/start/complete/cancel by the same actor are no-ops (no duplicate events).
Errors: 404 `TASK_NOT_FOUND` (also other tenant/location), 409 `TASK_ASSIGNED_TO_OTHER`,
`TASK_CLOSED`, 422 `IDEMPOTENCY_KEY_REQUIRED`.

## Events
Consumed:
| Event | Effect |
|---|---|
| `order.ready.v1` | create SERVE_ORDER (`serve:{order_id}`) |
| `order.served.v1` | complete open SERVE_ORDER (`system:order.served`); marker prevents a late ready creating one |
| `table.assistance_requested.v1` | create ASSIST_TABLE unless one is open for that session |
| `table.payment_completed.v1` | create CLEAR_TABLE (`clear:{session}`) |
| `table.vacated.v1` | complete open CLEAR_TABLE, create CLEAN_TABLE (skipped if the table became available later) |
| `table.available.v1` | complete open CLEAN_TABLE/CLEAR_TABLE for the table |

Emitted: `task.created.v1` on every creation, `task.completed.v1` on every completion (staff or
system), `task.cancelled.v1` on cancellation.

## Failure handling
Handlers never commit; parse with contract models; invalid payloads are logged and dropped.
Duplicates are absorbed by the dedup unique index (`INSERT … ON CONFLICT DO NOTHING`) and
idempotent completion. Staff actions lock the task row (`SELECT … FOR UPDATE`) so concurrent
claims resolve to one winner.

## Tests
`tests/unit` (lifecycle, dedup keys) and `tests/api` (each consumer, duplicates, out-of-order
served/vacated/payment, claim/start/complete, conflicts, release, reassign permissions,
history, idempotent manual create, cancel, `task.*` payload validation via
`contracts.events.validate_payload`, auth/403/404/422, tenant isolation), `tests/api/test_tasks_qa.py`
(concurrent claim by 6 staff and concurrent complete with forced overlap, terminal-state
actions, deactivated assignee, assignee-only rules, NUL/oversize input, direct redelivery) and
`tests/api/test_route_sweep.py`.

## Known limitations
- `reassign` verifies the assignee via `identity.public.get_staff_member` (active, member of the
  location); a user deactivated *after* assignment keeps the task until a manager reassigns it.
- No escalation (e.g. unclaimed SERVE_ORDER after N minutes) in R1.
- `GET` lists return at most 200 tasks (no pagination).
- `table.payment_completed.v1` carries no table label; the label is taken from an earlier task
  for the same table when available.
- Clearing assistance in the tables module emits `table.assistance_cleared.v1`, which completes
  the table's open ASSIST_TABLE task.
