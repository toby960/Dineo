# Claude Code Project Instructions: SmartServe AI

> **Purpose:** This file is the implementation contract for Claude Code
> and any collaborating coding agents. Read it before changing code. It
> defines product scope, architecture, module boundaries, engineering
> standards, testing requirements, and delivery workflow.

## 1. Product mission

Build **SmartServe AI**, a modular restaurant operations platform that
helps restaurants digitize and automate customer ordering, kitchen
workflows, table lifecycle, payments, inventory, procurement, customer
service, analytics, and operational auditing.

The initial product must support a restaurant where a customer can scan
a table QR code, browse a live menu, place an order without waiting for
a server to take it, have the order routed to the appropriate kitchen
station, receive service, review the bill, pay securely, and leave the
table ready for staff clearance and cleaning.

The platform must not assume that every restaurant wants to remove human
interaction. It must support self-service and staff-assisted workflows
side by side. Staff remain available for accessibility needs, customer
assistance, exceptions, complaints, and operational tasks.

### Product principles

1.  **Operational correctness before AI.** Orders, prices, taxes,
    inventory movements, table status, and payment state must be
    deterministic and auditable.
2.  **AI assists; business rules decide.** AI may recommend, summarize,
    classify, forecast, or converse. It must not independently invent
    prices, claim payment success, confirm allergens without verified
    data, issue refunds, or make irreversible financial decisions.
3.  **Modular by design.** Each business capability is a bounded module
    with its own domain logic, tests, APIs, events, and documentation.
    Modules communicate through stable contracts.
4.  **Replaceable integrations.** Payment, messaging, POS, accounting,
    voice, and AI providers must be behind adapters.
5.  **Incremental delivery.** Deliver a useful end-to-end MVP before
    advanced AI and optimization.
6.  **Tenant isolation and least privilege.** Restaurant data must never
    leak across tenants.
7.  **Observable and recoverable.** Every important action must have an
    audit trail, correlation ID, retries where safe, and a defined
    failure path.
8.  **Human fallback.** Network, hardware, provider, or AI failures must
    not make the restaurant unable to serve customers.

## 2. Initial target market and feasibility assumptions

Design the first release for independent and medium-sized restaurants,
then support groups and franchises.

Use configurable limits rather than hard-coded capacity assumptions.
Initial planning profiles:

  ----------------------------------------------------------------------------
  Profile           Locations      Tables per Peak concurrent Typical usage
                                     location        sessions 
  ----------- --------------- --------------- --------------- ----------------
  Pilot                     1           5--30         25--100 One restaurant
                                                              validating
                                                              workflows

  Small                  1--3          10--60         50--250 Independent
  operator                                                    restaurant

  Growing               4--20         20--100      200--2,000 Regional
  group                                                       operator

  Larger             20--100+          Varies          2,000+ Multi-location
  group                                                       business
  ----------------------------------------------------------------------------

These are architecture planning profiles, not performance guarantees.
Load testing must establish actual capacity. Do not claim a supported
restaurant count until representative load tests, operational
monitoring, and cost measurements exist.

## 3. Scope and release boundaries

### Release 1: Operational MVP

Required: - Tenant, restaurant, location, user, role, and permission
management. - Menu categories, menu items, modifiers, availability,
pricing, and tax configuration. - Tables, table QR codes, secure table
sessions, and table lifecycle. - Customer mobile web menu and cart. -
Order creation, validation, status transitions, and kitchen routing. -
Kitchen display system (KDS) with station queues. - Staff dashboard for
serving, assistance, table clearing, and cleaning. - Bill calculation
and checkout. - Payment provider adapter, signed webhook verification,
idempotency, refunds/voids where supported, and reconciliation
records. - Notifications for order and table events. - Basic sales,
order, payment, and operational reporting. - Audit log, monitoring,
backup, and recovery procedures.

### Release 2: AI customer experience

-   AI menu assistant grounded only in published menu and approved
    knowledge.
-   Context-aware recommendations and optional add-ons.
-   Customer feedback classification and summaries.
-   AI voice receptionist / call handling behind a provider adapter.
-   Manager-approved review response drafts.

### Release 3: Inventory and procurement

-   Ingredient catalog, units, recipes/BOMs, stock locations, stock
    ledger.
-   Consumption deduction based on configured recipes and defined order
    events.
-   Receiving, waste, adjustments, transfers, stock counts.
-   Reorder points and supplier catalog.
-   Purchase order drafts and approval workflow.
-   Forecasting using historical demand and deterministic baselines.

### Release 4: Intelligence and AI audit

-   Demand forecasts with confidence and evaluation metrics.
-   Menu contribution-margin analysis.
-   Waste, discount, refund, cancellation, and payment anomaly
    detection.
-   Operational audit questionnaires and evidence collection.
-   ROI calculations with transparent assumptions.
-   Multi-location benchmarking with tenant-safe aggregation.
-   Advanced scheduling recommendations, not automatic employment
    decisions.

### Explicitly out of scope for initial MVP

-   Autonomous robots or physical food delivery.
-   Building proprietary payment processing.
-   Storing raw card numbers or CVV.
-   Unsupervised AI changes to menu prices, payroll, supplier orders,
    refunds, or employee status.
-   Computer vision surveillance or facial recognition.
-   Guaranteed labor reduction or guaranteed revenue increase.
-   Replacing a restaurant's existing POS before integration
    requirements are understood.

## 4. Architecture: modular monolith first, service extraction later

Start with a **modular monolith** unless a documented technical reason
proves otherwise. It is easier to deploy, test, operate, and coordinate
across multiple coding agents than premature microservices. Strong
module boundaries make future extraction possible.

### Recommended logical architecture

``` text
Customer Web App       Staff App       Kitchen Display       Admin Console
       |                   |                  |                    |
       +-------------------+------------------+--------------------+
                                   |
                             API / BFF Layer
                                   |
  -------------------------------------------------------------------------
  | Identity & Tenant | Menu | Table | Ordering | Kitchen | Billing/Pay |
  -------------------------------------------------------------------------
  | Staff & Tasks | Inventory | Procurement | Customer | Notifications |
  -------------------------------------------------------------------------
  | Analytics | AI Assistant | Forecasting | Audit & Anomaly Detection |
  -------------------------------------------------------------------------
                                   |
                    Domain Events / Outbox / Job Queue
                                   |
       PostgreSQL | Redis (optional) | Object Storage | Observability
                                   |
         Payment / POS / Accounting / SMS / Voice / AI Provider Adapters
```

### Architectural rules

-   Each module owns its domain entities, application services,
    validation, persistence mappings, events, API routes, and tests.
-   No module may directly modify another module's tables or import
    another module's internal implementation.
-   Cross-module communication uses public application interfaces or
    versioned domain events.
-   A module may read another module's published read model only through
    a documented interface.
-   Shared code is limited to technical primitives: IDs, clocks, money
    types, pagination, error envelopes, event metadata, and
    authentication context. Do not put business logic in `shared`.
-   Use a transactional outbox for events that must not be lost after a
    database commit.
-   Consumers must be idempotent and tolerate duplicate, delayed, and
    out-of-order events.
-   Keep deployment simple: one application and one database initially,
    with optional worker process.
-   Extract a module into a separate service only when scaling,
    reliability, team ownership, regulatory isolation, or deployment
    independence justifies it.

## 5. Suggested technology choices

The coding agent must inspect the existing repository before choosing or
changing frameworks. Do not replace a working stack without a written
ADR.

If the repository is greenfield, use a practical, maintainable stack:

-   Backend: Python 3.12+, FastAPI, Pydantic, SQLAlchemy 2, Alembic.
-   Database: PostgreSQL.
-   Background work: a queue abstraction; choose a suitable worker/queue
    implementation after checking hosting constraints.
-   Cache/realtime: Redis where needed; WebSockets or server-sent events
    for live KDS updates.
-   Frontend: TypeScript, React, Next.js, responsive web applications.
-   Testing: pytest, httpx, Playwright, frontend unit/component tests,
    contract tests.
-   Observability: structured logs, metrics, traces, error reporting.
-   Deployment: Docker, environment-based configuration, CI pipeline.

Do not add a technology solely because it is fashionable. Document every
infrastructure dependency and its operating cost.

## 6. Repository structure

Adapt to the existing repository, but preserve these boundaries. A
monorepo is recommended:

``` text
/
  CLAUDE.md
  README.md
  docs/
    product/
    architecture/
    adr/
    api/
    operations/
    security/
    testing/
  apps/
    api/
    customer-web/
    staff-web/
    kitchen-web/
    admin-web/
    worker/
  modules/
    identity/
    tenants/
    restaurants/
    menu/
    tables/
    ordering/
    kitchen/
    billing/
    payments/
    staff/
    tasks/
    inventory/
    procurement/
    customers/
    notifications/
    analytics/
    ai_assistant/
    forecasting/
    audit/
    integrations/
  packages/
    contracts/
    shared_kernel/
    ui/
    test_fixtures/
  infra/
    docker/
    deployment/
    monitoring/
  scripts/
```

Each backend module should follow a consistent structure:

``` text
modules/<module_name>/
  domain/
    entities.py
    value_objects.py
    events.py
    policies.py
    errors.py
  application/
    commands.py
    queries.py
    services.py
    ports.py
  infrastructure/
    models.py
    repositories.py
    adapters/
  api/
    routes.py
    schemas.py
    dependencies.py
  tests/
    unit/
    integration/
    contract/
  README.md
```

Do not force empty folders or ceremonial layers where they add no value.
Keep module internals private and expose a small public interface.

## 7. Module specifications and ownership

Each module must have one clear owner in the codebase and a module
README containing purpose, scope, entities, public API, events,
dependencies, data ownership, configuration, tests, and known
limitations.

### 7.1 Identity, access, and tenancy

Responsibilities: - Users, credentials or external identity, sessions,
roles, permissions. - Tenant and location membership. -
Restaurant-scoped authorization. - Admin, manager, kitchen, server,
cashier, inventory, and auditor roles. - Invitation, deactivation,
password reset, and session revocation.

Rules: - Every tenant-owned record must carry tenant/location ownership
as appropriate. - Authorization must be checked server-side for every
request. - Never trust tenant IDs supplied by a customer browser without
verifying the signed table session and resource ownership. - Enforce
tenant scoping in repositories and test cross-tenant access denial.

### 7.2 Restaurant configuration

Responsibilities: - Restaurant profile, locations, timezone, currency,
locale, business hours. - Tax, service charge, tip, receipt, payment,
and operational settings. - Feature flags and configurable workflows.

Rules: - Store timestamps in UTC; render using location timezone. -
Money must use decimal or integer minor units, never floating-point
arithmetic. - Tax and service-charge rules must be explicit and
versioned where historical bills need reproducibility.

### 7.3 Menu and catalog

Responsibilities: - Categories, items, descriptions, images, prices,
modifiers, options, allergens, dietary labels, availability, and menu
schedules. - Menu publication and versioning. - Customer-facing menu
read model.

Rules: - AI must only answer menu questions from approved, current menu
facts. - Allergen data must be explicitly maintained and never inferred
by the model. - A menu item being unavailable must be enforced at order
validation, not merely hidden in the UI. - Preserve the menu version
used when an order is placed.

### 7.4 Tables and QR sessions

Responsibilities: - Physical table records, table labels, QR token
issuance/rotation, table sessions, occupancy state, and lifecycle. -
Support multiple customer devices contributing to one table session when
configured. - Prevent QR token enumeration and unauthorized table
takeover.

Suggested lifecycle:
`AVAILABLE -> SESSION_OPEN -> ORDERING -> ACTIVE_DINING -> PAYMENT_PENDING -> PAID_AWAITING_CLEARANCE -> VACATED -> CLEANING -> AVAILABLE`

Allow configurable transitions and exception states such as
`ASSISTANCE_REQUIRED`, `PAYMENT_EXCEPTION`, and `OUT_OF_SERVICE`.

Rules: - QR code contains an opaque, signed or random high-entropy
token, not a sequential table ID. - QR token resolves to a
table/location through the backend. - Sessions expire and can be closed
or rotated by authorized staff. - Do not mark a table available merely
because payment succeeded. - Physical LED indicators are optional
projections of backend state, never the source of truth.

### 7.5 Ordering

Responsibilities: - Cart validation, order creation, order items,
modifiers, special instructions, order source, order revisions,
cancellation, and order status. - Validate menu availability, pricing,
tax configuration, table session, and idempotency. - Preserve immutable
order snapshots for price and item details.

Suggested order lifecycle:
`DRAFT -> SUBMITTED -> ACCEPTED -> IN_PREPARATION -> READY -> SERVED -> COMPLETED`
Exception states: `REJECTED`, `CANCEL_REQUESTED`, `CANCELLED`,
`PARTIALLY_FULFILLED`.

Rules: - The server recalculates totals; never trust browser-supplied
prices or totals. - Every create/submit request supports an idempotency
key. - Record who or what initiated each change. - Customer
modifications after submission must follow explicit restaurant policy.

### 7.6 Kitchen operations / KDS

Responsibilities: - Kitchen stations, routing rules, tickets, ticket
items, priorities, preparation timers, ready status, and bump/recall
actions. - Route items to one or more stations based on menu
configuration. - Show table/order context and safe, sanitized special
instructions.

Rules: - KDS state is derived from authoritative order and kitchen
events. - A station update must not accidentally mark unrelated items
ready. - Support reconnect, refresh, duplicate event delivery, and
stale-screen recovery. - Record timestamps for queue, accepted,
preparation start, ready, and served events.

### 7.7 Billing and payments

Keep billing and payment processing separate.

**Billing owns:** - Bill calculation, line items, taxes, service
charges, discounts, tips, split allocations, invoice/receipt records,
balances due, and bill snapshots.

**Payments owns:** - Payment intents/sessions, provider references,
authorizations, captures, failures, refunds, voids, disputes, and
webhook processing.

Rules: - Integrate a payment provider through a `PaymentGateway` port
and adapter. - Never store raw card number or CVV. - Verify webhook
signatures and provider event identity. - Use idempotency keys for
payment creation and webhook processing. - A redirect/success page is
not proof of payment. - Reconcile provider transactions against internal
bills. - Support partial payment and split bill only with clear
allocation invariants. - Payment success changes the balance; table
availability is a separate workflow. - Refunds and voids require
permissions and audit entries.

### 7.8 Staff and task management

Responsibilities: - Staff profiles, shifts or availability where needed,
station assignment, task queue, task claims, completion, and
escalation. - Serve-ready-food tasks, customer assistance, table
clearing, and cleaning tasks.

Rules: - Do not assume a task has been completed because it was
assigned. - Record assignment, acknowledgement, start, completion, and
reassignment. - Use transparent operational metrics; do not create
automatic disciplinary scores.

### 7.9 Inventory

Responsibilities: - Ingredients, units, stock locations, recipes/BOMs,
stock ledger, receipts, waste, adjustments, transfers, and stock
counts. - Ingredient consumption based on configured recipes and defined
order events.

Rules: - Use a ledger of stock movements rather than only overwriting a
quantity. - Support unit conversion explicitly. - Handle voids, refunds,
comps, and cancelled orders according to configurable
consumption/restock policies. - Distinguish theoretical consumption from
physical stock counts. - Do not claim real-time physical inventory
accuracy without validated receiving, waste, and stock-count processes.

### 7.10 Procurement and suppliers

Responsibilities: - Suppliers, supplier items, purchase requisitions,
purchase orders, approvals, receiving, invoice references, and delivery
discrepancies. - Reorder suggestions from thresholds and forecasts.

Rules: - AI may draft a purchase order; an authorized person approves
it. - Prevent duplicate purchase orders through idempotency and approval
checks. - Keep supplier integration adapters separate from procurement
domain logic.

### 7.11 Customer and feedback

Responsibilities: - Optional customer profiles, consent, order history,
feedback, preferences, loyalty integration boundary. - Guest checkout
must be possible without mandatory account creation.

Rules: - Collect the minimum customer data needed. - Consent must be
explicit for marketing. - Provide retention/deletion processes
appropriate to applicable law. - Never expose one customer's data to
another table session.

### 7.12 Notifications

Responsibilities: - Email, SMS, push/web notifications, kitchen alerts,
staff task alerts, and customer order updates. - Templates, delivery
attempts, provider responses, retry policy, and delivery status.

Rules: - Notifications are asynchronous and must not block order
creation. - Use deduplication keys. - Do not put sensitive payment
details in notification content.

### 7.13 Analytics and reporting

Responsibilities: - Sales, item mix, average order value, payment
reconciliation, service times, table utilization, inventory variance,
waste, and location summaries. - Read models/materialized aggregates,
with documented freshness.

Rules: - Every metric must define numerator, denominator, timezone,
exclusions, and data source. - Separate actual, estimated, and forecast
values. - Do not label correlation as causation. - Keep tenant and
location filters mandatory.

### 7.14 AI assistant

Responsibilities: - Customer menu Q&A, recommendations, add-on
suggestions, manager summaries, and approved knowledge retrieval. - Tool
calls into narrow, authorized application interfaces.

Rules: - AI never directly writes database records. - AI cannot set
prices, mark bills paid, issue refunds, change allergen facts, or
approve purchasing. - Validate all structured outputs with schemas and
deterministic business rules. - Ground menu answers in published catalog
data and identify uncertainty. - Provide safe fallback to staff. - Log
model/provider, prompt version, tool calls, latency, token/cost usage,
and outcome, while minimizing personal data. - Make AI features optional
per tenant.

### 7.15 Forecasting and recommendations

Responsibilities: - Demand forecast, ingredient demand, staffing
workload indicators, and menu recommendations. - Baseline models first;
compare AI/ML approaches against them.

Rules: - Every forecast includes horizon, timestamp,
confidence/uncertainty, training data window, and model version. - Track
forecast error (for example MAE/WAPE) over time. - Do not make
irreversible changes automatically. - Support low-data fallback and
explain when confidence is weak.

### 7.16 Audit and anomaly detection

Responsibilities: - Audit questionnaire, evidence, process observations,
findings, severity, estimated impact, recommendations, owners, and
follow-up. - Detect unusual patterns in refunds, voids, discounts,
cancellations, stock variance, and payment reconciliation.

Rules: - Alerts are investigation prompts, not accusations. - Show
evidence and comparison baseline. - Use role-based visibility for
sensitive staff/financial records. - ROI estimates must expose
assumptions and confidence.

### 7.17 Integrations

Responsibilities: - POS, payment, accounting, supplier, messaging,
voice, and external identity adapters. - Credential storage references,
connection health, webhook endpoints, sync cursors, retry/dead-letter
handling.

Rules: - Provider-specific payloads must not leak into core domain
entities. - Each adapter implements a stable port and contract tests. -
Store secrets in a secret manager or encrypted environment
configuration, never in source control. - Build integration health and
replay tooling.

## 8. Shared contracts and event design

Create a versioned contracts package. Every event includes:

``` json
{
  "event_id": "uuid",
  "event_type": "order.submitted.v1",
  "occurred_at": "ISO-8601 UTC",
  "tenant_id": "uuid",
  "location_id": "uuid",
  "aggregate_id": "uuid",
  "aggregate_version": 1,
  "correlation_id": "uuid",
  "causation_id": "uuid-or-null",
  "actor": {"type": "customer|staff|system", "id": "opaque-id"},
  "payload": {}
}
```

Initial event catalogue: - `table.session_opened.v1` -
`table.session_closed.v1` - `order.submitted.v1` - `order.accepted.v1` -
`order.rejected.v1` - `order.item_preparation_started.v1` -
`order.item_ready.v1` - `order.served.v1` - `order.cancelled.v1` -
`bill.created.v1` - `payment.initiated.v1` - `payment.succeeded.v1` -
`payment.failed.v1` - `payment.refunded.v1` -
`table.payment_completed.v1` - `table.vacated.v1` - `task.created.v1` -
`task.completed.v1` - `inventory.movement_recorded.v1` -
`inventory.reorder_suggested.v1` -
`purchase_order.submitted_for_approval.v1` -
`purchase_order.approved.v1` - `feedback.received.v1` -
`audit.finding_created.v1`

Event rules: - Events describe facts that have happened, not commands. -
Version schemas; do not silently change a published event. - Consumers
must be idempotent. - Use outbox/inbox patterns where delivery
guarantees matter. - Include correlation IDs in logs and traces. - Never
include secrets, raw payment credentials, or unnecessary personal data
in events.

## 9. API conventions

-   Version public APIs, for example `/api/v1`.
-   Use REST for ordinary resource operations; use WebSocket/SSE for
    live updates.
-   Use consistent pagination, filtering, sorting, and error envelopes.
-   Validate all inputs at the API boundary and again in domain
    invariants where necessary.
-   Use explicit authorization dependencies.
-   Use idempotency keys for order submission, payment initiation, and
    other retryable writes.
-   Document OpenAPI schemas and examples.
-   Do not expose internal database models directly as API schemas.

Example error envelope:

``` json
{
  "error": {
    "code": "ORDER_ITEM_UNAVAILABLE",
    "message": "One or more selected items are no longer available.",
    "details": [],
    "correlation_id": "uuid"
  }
}
```

## 10. Security, privacy, and compliance

Minimum requirements: - Tenant isolation tests for every tenant-owned
module. - Role-based authorization and least privilege. - Secure,
high-entropy QR tokens; rate limiting and abuse protection. -
CSRF/XSS/SQL injection protections appropriate to the stack. - Password
hashing with a current secure algorithm if local passwords are used. -
Secure cookies and session expiry. - Secrets outside source control. -
TLS in production. - Encryption at rest through infrastructure controls
where available. - Payment provider tokenization; no card data
storage. - Verified payment webhooks. - Audit logs for financial and
permission-sensitive actions. - Data backup and tested restore. - PII
minimization, consent, retention, and deletion procedures. - Dependency
and container vulnerability scanning. - Security review before public
launch.

Do not claim PCI, SOC 2, HIPAA, or other certification unless formally
assessed and achieved. The platform should minimize its payment-card
scope by using hosted/tokenized provider components.

## 11. Reliability and operational requirements

-   All external calls have timeouts.
-   Retries use exponential backoff and jitter where appropriate.
-   Never retry non-idempotent financial operations without an
    idempotency strategy.
-   Use dead-letter handling for repeatedly failing jobs.
-   KDS clients reconnect and resynchronize from an authoritative
    snapshot.
-   Order creation must not depend on an AI provider.
-   Customer ordering must degrade gracefully if recommendation/AI
    services are unavailable.
-   Payment provider outage must produce a clear pending/failed state,
    not false success.
-   Provide manual order entry and paper/phone fallback procedures.
-   Add health checks, structured logs, metrics, traces, and alerts.
-   Document backup frequency, RPO/RTO targets, and restore procedures
    before production.

## 12. Testing strategy: mandatory test pyramid

Every module must ship with tests. A feature is not complete because its
happy path works manually.

### 12.1 Unit tests

Test domain rules without database or network: - Valid and invalid state
transitions. - Price and tax calculations. - Money rounding. - Modifier
constraints. - Table lifecycle invariants. - Inventory unit conversions
and stock ledger arithmetic. - Permission policies. - Forecast metric
calculations. - AI output schema validation.

### 12.2 Repository and integration tests

Use a real PostgreSQL test database or an equivalent isolated test
service: - Migrations apply from empty database. - Repository tenant
scoping. - Transaction boundaries. - Unique constraints and
concurrency. - Outbox write in the same transaction as aggregate
changes. - Webhook idempotency. - Background worker retry and
dead-letter behavior.

### 12.3 API tests

For every endpoint: - Authentication and authorization. - Valid
request. - Invalid schema. - Missing resource. - Wrong tenant. -
Duplicate idempotency key. - Concurrent requests where relevant. -
Correct response contract. - No sensitive data leakage.

### 12.4 Contract tests

-   Each module's public interface matches its published schema.
-   Event producers emit valid versioned events.
-   Consumers handle duplicate and unknown future event fields safely.
-   Provider adapters satisfy their ports.
-   Frontend API clients match OpenAPI contracts.

### 12.5 End-to-end tests

Mandatory critical journeys: 1. Manager creates menu item and publishes
menu. 2. Manager creates table and QR code. 3. Customer scans QR and
opens the correct table session. 4. Customer adds items/modifiers and
submits an order. 5. Duplicate submission does not create duplicate
orders. 6. KDS receives and displays the order. 7. Kitchen marks items
preparing and ready. 8. Staff marks order served. 9. Customer opens bill
and pays through payment test adapter. 10. Signed webhook confirms
payment. 11. Bill becomes paid and table becomes
paid-awaiting-clearance. 12. Staff confirms vacancy, cleaning, and
availability. 13. Manager sees the correct sales and payment report.

### 12.6 Failure and resilience tests

-   AI provider timeout does not block ordering.
-   Payment redirect without verified webhook does not mark bill paid.
-   Duplicate payment webhook is processed once.
-   Webhook arrives before redirect.
-   KDS disconnects and reconnects without losing orders.
-   Notification provider fails and retries without duplicate customer
    messages.
-   Worker crashes after event consumption and resumes safely.
-   Inventory event is delivered twice without double deduction.
-   Database transaction rollback does not publish a phantom event.
-   Tenant A cannot access Tenant B's menu, orders, tables, bills,
    reports, or files.

### 12.7 Performance and load tests

Create realistic datasets and test: - Customer menu browsing. -
Concurrent cart submissions. - Order submission burst during peak
periods. - KDS event fan-out. - Payment webhook bursts. - Manager
dashboard aggregation. - Multi-location reports.

Test the planning profiles in Section 2 and report: - Throughput. -
p50/p95/p99 latency. - Error rate. - Database connection use. - Queue
lag. - CPU/memory. - Cost per location and per order.

Do not optimize based on guesses. Establish baseline measurements first.

### 12.8 AI evaluation tests

AI features need deterministic evaluation sets: - Menu factual
accuracy. - Allergen refusal/grounding behavior. - Unsupported claim
detection. - Recommendation relevance. - Upsell appropriateness. -
Tool-call authorization. - Prompt injection resistance. - PII leakage. -
Hallucination rate. - Latency and cost.

Use approved test fixtures. AI must not be allowed to execute
unauthorized tools even if a prompt asks it to.

## 13. Module completion definition (Definition of Done)

A module is complete only when all applicable items are true:

-   [ ] Purpose and non-goals documented.
-   [ ] Domain entities and invariants documented.
-   [ ] Database schema and migration added.
-   [ ] Public API/interface documented.
-   [ ] Events and schemas documented.
-   [ ] Authorization and tenant scoping implemented.
-   [ ] Unit tests pass.
-   [ ] Integration/API/contract tests pass.
-   [ ] Failure paths and idempotency considered.
-   [ ] Logs, metrics, and audit trail added where required.
-   [ ] No direct access to another module's internal tables.
-   [ ] README and examples updated.
-   [ ] No secrets or real customer data in fixtures.
-   [ ] CI passes and changes are reviewed.

## 14. Multi-agent development workflow

Multiple coding agents may implement separate modules in parallel, but
they must not independently invent shared contracts.

### 14.1 Roles

Suggested agent assignments: - **Lead architect / integrator:** owns
architecture, shared contracts, ADRs, integration, and release
acceptance. - **Agent A:** identity, tenant, restaurant configuration. -
**Agent B:** menu and tables/QR sessions. - **Agent C:** ordering and
billing. - **Agent D:** payments adapter and webhook handling. - **Agent
E:** kitchen display and staff tasks. - **Agent F:** inventory and
procurement. - **Agent G:** analytics and audit. - **Agent H:** customer
and admin frontends. - **Agent I:** AI assistant and evaluation suite.

For a small team, combine related modules. Do not assign two agents to
edit the same module simultaneously.

### 14.2 Required module handoff contract

Before coding, each agent must submit: 1. Module purpose and exclusions.
2. Owned directories/files. 3. Entities and state transitions. 4.
Database tables and migration names. 5. Public functions/API endpoints.
6. Events consumed and emitted. 7. Dependencies on other modules. 8.
Unit, integration, contract, and E2E tests. 9. Risks and unresolved
questions.

The lead approves the interface before implementation begins.

### 14.3 Parallelization rules

-   Establish shared contracts and skeleton first.
-   Assign disjoint directories to agents.
-   Shared schema, event names, and API contracts are changed only
    through an agreed review.
-   Agents must not modify another module's internals to make their
    tests pass.
-   Use feature branches and small pull requests.
-   Integrate frequently.
-   Run full CI after merging.
-   If a contract changes, notify every affected module owner and update
    contract tests.
-   Use mocks/fakes for modules not yet implemented, then replace them
    with contract-compatible adapters.

### 14.4 Agent task prompt template

``` text
You are implementing the <MODULE_NAME> module in SmartServe AI.

Read CLAUDE.md and the module's docs before coding.
Own only: <DIRECTORIES>.
Do not edit: <PROTECTED_DIRECTORIES>.
Public contract: <LINK_OR_FILE>.
Dependencies: <APPROVED_DEPENDENCIES>.

Implement:
- Domain model and invariants
- Application services
- Persistence and migrations
- API/interface
- Events
- Authorization and tenant scoping
- Unit, integration, contract, and failure tests
- Module README

Rules:
- Do not bypass module boundaries.
- Do not invent or change shared contracts without approval.
- Do not add unrelated dependencies.
- Do not store secrets or real customer data.
- Do not claim completion until tests run and results are reported.

Before coding, summarize your interpretation and identify contract gaps.
After coding, report changed files, design decisions, tests executed, test results, known limitations, and follow-up work.
```

## 15. Development sequence and dependency graph

Recommended implementation order:

``` text
Foundation
  ├── Identity / Tenant / Restaurant configuration
  ├── Shared contracts / event envelope / audit primitives
  └── CI / database / observability
          |
          v
  Menu ---------------- Tables / QR sessions
          \               /
           \             /
             Ordering
                |
          Kitchen / KDS
                |
          Billing / Payments
                |
        Staff tasks / table clearance
                |
         End-to-end MVP pilot
                |
      Inventory / Procurement
                |
       Analytics / AI assistant
                |
      Forecasting / AI audit
```

Some frontend work can proceed in parallel using approved API contracts
and mock servers.

## 16. CI/CD and repository quality gates

Every pull request must run: - Formatting and linting. - Static type
checks. - Unit tests. - Relevant integration and contract tests. -
Migration validation. - Dependency/security scan. - Frontend build and
backend build. - E2E smoke tests for critical flows on integration
branches.

Protect main branch. Require review for payment, authorization, tenant
isolation, and financial calculation changes.

## 17. Documentation deliverables

Maintain: - `README.md`: setup and developer onboarding. -
`docs/product/PRD.md`: product requirements. -
`docs/product/USER_FLOWS.md`: customer, staff, kitchen, manager
journeys. - `docs/architecture/SYSTEM_ARCHITECTURE.md`: components and
boundaries. - `docs/architecture/MODULE_CATALOG.md`: module ownership
and contracts. - `docs/architecture/EVENT_CATALOG.md`: event
definitions. - `docs/security/SECURITY_MODEL.md`: threat model and
controls. - `docs/operations/RUNBOOK.md`: incidents, recovery, provider
failures. - `docs/testing/TEST_STRATEGY.md`: test pyramid and test
data. - `docs/adr/`: architecture decision records. - Individual module
README files.

## 18. Required first tasks for Claude Code

Do not immediately generate the entire application.

### Task 1: Repository reconnaissance

-   Inspect all existing files and current stack.
-   Identify existing conventions and reusable code.
-   Report gaps against this specification.
-   Do not delete or rewrite working code.

### Task 2: Architecture proposal

-   Propose the final directory layout.
-   Define module boundaries and dependency rules.
-   Define core entities, lifecycle state machines, event contracts, and
    API conventions.
-   Identify unresolved product decisions.
-   Write ADRs for major technology and architecture choices.

### Task 3: Foundation implementation

-   Establish linting, typing, tests, CI, migrations, configuration,
    logging, and health checks.
-   Implement identity/tenant/location foundations and shared contracts.
-   Add tenant-isolation test fixtures.

### Task 4: Thin vertical slice

Build one complete path end to end: - Create restaurant, menu, and
table. - Generate QR. - Open customer session. - Submit order. - Show
KDS ticket. - Mark ready and served. - Create bill. - Complete payment
using a sandbox/fake provider. - Confirm signed webhook. - Close and
clear table.

Only after this vertical slice is reliable should the team expand each
module.

## 19. Product decisions that must remain configurable

Do not hard-code: - Payment before ordering vs after dining. - Tax and
service-charge rules. - Tip options. - Split-bill policies. - Order
acceptance: automatic vs kitchen acknowledgement. - Whether multiple
devices share a table session. - Whether a server is assigned to a
table. - Kitchen station routing. - Preparation priority rules. -
Cancellation and refund policy. - Inventory deduction timing. - Table
clearance and cleaning process. - Customer identity requirement. - AI
assistant availability and tone. - Menu availability schedules. -
Restaurant timezone, currency, and locale.

## 20. Final instruction to coding agents

Build a reliable restaurant operations product, not a collection of
disconnected demos. Preserve module autonomy, keep core business rules
deterministic, use AI only where it creates measurable value, and prove
every critical workflow through automated tests. Prefer a small,
integrated, production-quality vertical slice over a large unfinished
codebase.
