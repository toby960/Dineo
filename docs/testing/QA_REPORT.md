# SmartServe AI: Release 1 QA Report

Date: 2026-12-04 · Plan: `docs/testing/QA_PLAN.md` · Load details: `docs/testing/LOAD_TEST_REPORT.md`

## Verdict

**Ready for a supervised pilot** (one location, up to about 30 tables) on the configuration
described below. All Critical and High findings are fixed and covered by regression tests.
The remaining items are Medium or Low; each is listed in the backlog with the reason it is
acceptable for a pilot. Two things must happen before a *public* launch:

- an external security review / penetration test;
- a production payment provider adapter with its own contract tests (only the fake provider exists).

## Final regression (all on the final code)

| Check | Result |
|---|---|
| Backend tests (`uv run pytest`, run twice) | 2,779 passed, 1 skipped, 0 failed (each run) |
| Lint / format / types (ruff, mypy) | clean (repo-wide) |
| Dependency audit (pip-audit on locked deps, pnpm audit) | no known vulnerabilities |
| Static security scan (bandit, medium+) | 0 findings |
| Web lint, typecheck, unit tests (vitest), production build | clean; 45/45 |
| Browser tests (Playwright, desktop + mobile, every screen, axe a11y, console-error guard) | 126/126 passed on a freshly migrated and seeded stack |
| Migrations | empty→heads, full down/up round trip, per-module downgrade, catalog-level drift: pass |
| Backup / restore drill | 282k rows restored and verified in under 4 s; API healthy on the restored DB |
| Load smoke (`python -m tests.load --quick`, 2 API workers) | 0 5xx; every money/ledger/report check passed |
| Load, full Pilot profile (30 tables, 100 devices, s1–s7 incl. 6-min soak), default config, 1 API worker | **PASS**: 0 5xx in ~20k requests; 862 orders all routed; 317 bills settled exactly once; report = database |

## Findings by workstream

Totals: **2 Critical** (double collection of a bill; production build without styles), **about 20 High**, and roughly 50 Medium/Low findings across the six workstreams. Every Critical and High is fixed with a regression test.

### Critical / High (all fixed)

| ID | Area | Finding |
|---|---|---|
| B1 | Payments | **Critical:** a pending checkout reserved the balance for 15 min but stayed payable for 30, so a second guest could pay and the bill be collected twice. Hold now ≥ checkout lifetime + 5 min. |
| B2 | Payments | Webhook amounts were truncated with `int()` (5500.9 matched 5500); malformed signed payloads caused 500s. Strict types now. |
| B3, B4 | Billing | NUL characters or overflow-sized discounts caused 500s. |
| A-01 | Identity | A manager could reset, deactivate or demote an admin (account takeover). |
| A-02, C3, WS-A-1 | Auth | Non-ASCII CSRF / bootstrap / webhook-signature headers caused 500s (`compare_digest` on str). |
| C1, C2 | Tables, menu, kitchen, tasks | QR tokens or text fields containing NUL caused 500s. |
| UI-01 | Web | **Critical:** production build shipped **without CSS** (Tailwind loader missing). |
| UI-09/11/12/18 | Web | No role landing; expired sessions left broken screens; kitchen users saw admin forms; offline state not shown and no resync after reconnect. |
| DB-O1 | Events | One failing consumer in backoff could stall every newer event (kitchen included) for minutes. |
| DB-M1 | Migrations | `downgrade -1` (and similar) silently dropped **every** module's tables. The CLI now refuses these without `--yes-drop-all`. |
| LT-1 | API | **The Pilot profile failed on the default config:** concurrent requests exhausted the DB pool and returned 500s. Fixed with admission control (bounded in-flight requests, `503 SERVER_BUSY` instead of errors) and a larger default pool. |
| Lead | Billing/tables | An order accepted in the gap between "bill opened" and the asynchronous `bill.created` consumer could be settled unbilled. The table now closes to orders in the same transaction that opens the bill. |
| R4 | Identity | `must_change_password` was enforced only in the UI. The API now refuses everything except me/password/logout until the temporary password is changed, and the web app has a "Set your password" screen. |

### Notable Medium fixes

- Login and onboarding brute-force limits (per account across IPs), request body limit (413), security headers, production config guards, log redaction (tokens, hashes, emails, Postgres `DETAIL` values).
- Items whose required option group is fully 86'd are no longer orderable; duplicate menu names rejected; concurrent station creation no longer 500s.
- Split-bill policy enforced for guests; audit entries for orders changed after settlement and for overpayment; late kitchen events no longer revive cancelled orders.
- DB statement/lock/idle timeouts; DB outage returns `503` with `Retry-After`; database constraint errors return 409/422 instead of 500.
- Retention job for delivered events and idempotency keys; hot-path indexes (KDS, open tasks, reports, membership FK), verified used by the planner.
- Realtime hints now cross processes (Postgres LISTEN/NOTIFY), so several API workers or a separate worker are supported; order-number allocation and payment provider calls no longer hold locks.
- Web accessibility: no serious/critical axe violations on any screen; dialogs return focus; mobile overflow fixed; open redirect on `?next=` fixed.

## Performance (laptop, single Postgres container; not production hardware)

| Scenario | Before QA | After QA (default config) |
|---|---|---|
| 100 simultaneous order submits (Pilot) | 40 × 500, p95 11.4 s | 0 errors; p50 0.85 s, p95 1.4 s (requests queue instead of failing) |
| KDS while orders flow (Pilot) | p50 30 s, 143 × 5xx, server stalled | 0 5xx, p95 142 ms |
| 6-minute soak, full journeys (Pilot) | — | p50 15 ms, p95 36 ms, p99 70 ms, 0 5xx |
| Payment webhook burst incl. duplicates | — | p95 412 ms; 30 duplicates absorbed, no double settlement |
| Live hints to KDS with 2 API workers | 47% delivered | 100% (0 orders unseen) |

An instant burst of 100 submits is far beyond a 30-table restaurant's real arrival pattern;
the soak (82 orders/min) is the realistic figure.

**Not claimed:** capacity beyond the measured Pilot profile. The Small-operator profile
(3 × 60 tables, 250 devices) was not re-measured after the fixes and must be re-run on
production-like hardware before onboarding a multi-location customer.

## AI

Release 1 contains no AI decision-making by design (`CLAUDE.md` principle 1). Every automated
decision (prices, availability, routing, task creation, payment and table state) is a
deterministic rule, and this QA pass verified those rules (money invariants checked across 300
seeded scenarios each). `docs/architecture/AI_READINESS_REVIEW.md` defines the guardrails,
tool allowlist, and measurable evaluation gates the Release 2 AI assistant must pass before it
can be enabled for any tenant.

## Accepted risks and backlog (before or soon after pilot)

| Item | Sev | Why acceptable for a pilot / next step |
|---|---|---|
| External penetration test not done | — | Required before public launch. |
| Only the fake payment provider exists | — | A real provider adapter + contract tests are required before taking real payments. |
| Small-operator profile not re-measured | Med | Re-run `tests/load` on production-like hardware before multi-location customers. |
| Refunds still call the provider while holding the payment row lock | Med | Low volume; apply the same three-step pattern as initiation. |
| Abandoned payment initiations expire lazily (next payment on the bill) | Low | Reconciliation flags them; add a periodic job. |
| Staff PII anonymisation and special-instruction retention policy | Med | Needs a product/legal decision on retention periods. |
| Outbox marks an event done for the consumers registered in *that* process | Med | Run API and worker with the same module set (runbook); per-consumer delivery state later. |
| Table-utilisation metric not implemented; no `bill.voided` event | Med | Needs table count / opening hours interface and a contract addition. |
| Logout clears cookies only; bearer tokens live up to 12 h | Low | Use "sign out everywhere" (revokes all tokens) when needed. |
| Location managers cannot manage users | Low | By design (tenant-wide permission); UI hides the screen. |
| Text-sanitising helper duplicated in three modules | Low | Move to `shared_kernel` in a refactor. |
| `__Host-` cookie names in production | Low | Change API and web together. |

## Deployment requirements surfaced by QA

- Run the API behind a load balancer that **overwrites** `X-Forwarded-For`, and start uvicorn
  with `--forwarded-allow-ips=<proxy IP>`; otherwise per-IP rate limits are either shared by
  all guests or spoofable.
- Budget DB connections: per API process 20 + 10 (pool) + 2–10 (order-number pool); keep the
  total under PostgreSQL `max_connections`.
- With more than one API process or a separate worker, realtime fan-out must be `postgres`
  (automatic when `SMARTSERVE_EVENT_DISPATCH=worker`).
- Use only branch-qualified downgrades (`<module>@<revision>`); see `docs/operations/RUNBOOK.md`.
- Backups: `scripts/backup_db.sh` / `scripts/restore_db.sh`, RPO 15 min / RTO 2 h targets.
