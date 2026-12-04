# Event Catalog

Source of truth for payload schemas: `packages/contracts/events.py` (`EVENT_SCHEMAS`).
Envelope: `shared_kernel.events.EventEnvelope` (CLAUDE.md §8). Producers emit with
`shared_kernel.events.emit(session, "<type>", tenant_id=..., location_id=..., aggregate_id=...,
payload=<ContractModel>, actor=...)` inside the same transaction as the state change.

Additions beyond the CLAUDE.md initial catalogue (approved by lead):
`table.status_changed.v1`, `table.assistance_requested.v1`, `table.available.v1`,
`order.ready.v1`, `order.status_changed.v1`, `bill.settled.v1`, `table.assistance_cleared.v1`,
`task.cancelled.v1`, `kitchen.ticket_updated.v1` (realtime hint only). `table.payment_completed.v1`
gained optional `table_label`.

| Event | Producer | Consumers (consumer name) |
|---|---|---|
| table.session_opened.v1 | tables | analytics |
| table.session_closed.v1 | tables | analytics |
| table.status_changed.v1 | tables | (realtime hint only) |
| table.assistance_requested.v1 | tables | tasks (ASSIST_TABLE), notifications |
| table.payment_completed.v1 | tables | tasks (CLEAR_TABLE), notifications |
| table.vacated.v1 | tables | tasks (complete CLEAR_TABLE, create CLEAN_TABLE) |
| table.available.v1 | tables | tasks (complete open CLEAN_TABLE) |
| table.assistance_cleared.v1 | tables | tasks (complete open ASSIST_TABLE) |
| kitchen.ticket_updated.v1 | kitchen | (realtime hint only) |
| task.cancelled.v1 | tasks | (realtime hint only) |
| order.submitted.v1 | ordering | kitchen (tickets), tables (→ORDERING), analytics, notifications |
| order.accepted.v1 | ordering | kitchen (activate tickets), notifications |
| order.rejected.v1 | ordering | kitchen (void tickets), notifications, analytics |
| order.status_changed.v1 | ordering | (realtime hint only) |
| order.item_preparation_started.v1 | kitchen | ordering (→IN_PREPARATION) |
| order.item_ready.v1 | kitchen | ordering (item READY; all ready ⇒ order READY) |
| order.ready.v1 | ordering | tasks (SERVE_ORDER), notifications, analytics |
| order.served.v1 | ordering | tasks (complete SERVE_ORDER), kitchen (served_at), tables (→ACTIVE_DINING), analytics |
| order.cancelled.v1 | ordering | kitchen (void items), analytics, notifications |
| bill.created.v1 | billing | tables (→PAYMENT_PENDING) |
| bill.settled.v1 | billing | tables (→PAID_AWAITING_CLEARANCE, emits table.payment_completed), ordering (SERVED→COMPLETED), analytics |
| payment.initiated.v1 | payments | analytics |
| payment.succeeded.v1 | payments | billing (apply payment), analytics, notifications |
| payment.failed.v1 | payments | notifications, analytics |
| payment.refunded.v1 | payments | billing (record refund), analytics |
| task.created.v1 | tasks | notifications |
| task.completed.v1 | tasks | tables (CLEAN_TABLE ⇒ AVAILABLE if auto; ASSIST_TABLE ⇒ clear flag) |

## Consumer rules

- Register with `registry.subscribe(event_type, "<module>.<purpose>", handler)`; handler
  signature `(session: Session, event: EventEnvelope) -> None`. Do not commit inside.
- Parse payloads with the contract model: `OrderSubmittedV1.model_validate(event.payload)`.
- The dispatcher guarantees at-most-once *successful* processing per consumer (inbox), but
  events may arrive late or out of order: check current state, never assume it.
- Always scope lookups by `event.tenant_id`.
- Raising an exception rolls back the handler's writes and schedules a retry with backoff;
  after `outbox_max_attempts` the delivery is dead-lettered. Only raise for transient
  problems; for permanently invalid input, log and return.
