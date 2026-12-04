# ADR-0003: Transactional outbox + inbox dispatcher, inline mode for dev/test
Status: accepted (2026-12-04)
Decision: producers write events to `platform_outbox` in the business transaction. A
dispatcher delivers to subscribed consumers, each in its own transaction with an inbox row
(exactly-once effect), retries with exponential backoff + jitter, dead-letters after N.
`EVENT_DISPATCH=inline` drains after each write request (deterministic tests/dev); the
API also runs a background polling thread; `apps/worker` can run dispatch separately.
No Redis/broker until load tests justify it. Realtime SSE hints come from the dispatcher
(single API instance for MVP; LISTEN/NOTIFY fan-out is the documented follow-up).
