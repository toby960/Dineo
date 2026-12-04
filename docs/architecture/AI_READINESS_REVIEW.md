# AI Readiness Review (Release 1 → Release 2)

Status: accepted by lead · 2026-12-04

## 1. Finding: Release 1 contains no AI decision-making

Release 1 (the operational MVP) deliberately ships without any model calls (CLAUDE.md §3,
principle 1 "operational correctness before AI"). No module imports an AI provider SDK.
Every automated decision in Release 1 is a deterministic, tested business rule:

| Automated decision | Where | Rule | Evidence |
|---|---|---|---|
| Order price and totals | ordering, billing | server recalculates from published menu snapshot + versioned location settings; browser totals ignored | module tests, `tests/e2e/test_journey.py` |
| Item availability | ordering via `menu.public` | rejected at validation, not only hidden in UI | ordering tests |
| Kitchen station routing | kitchen | menu item → station mapping; items without a station go to the default station | kitchen tests |
| Order status progression | ordering | state machine driven by kitchen item events; all items ready ⇒ order READY | ordering tests |
| Staff task creation/closure | tasks | event → task rules (SERVE_ORDER, ASSIST_TABLE, CLEAR_TABLE, CLEAN_TABLE), dedup keys | tasks tests |
| Bill settled / table state | billing, tables | verified webhook only; payment success ⇒ PAID_AWAITING_CLEARANCE, never AVAILABLE | e2e + resilience tests |

These are verified by the QA workstreams B and C (see `docs/testing/QA_REPORT.md`).
Nothing here needs "improving with AI"; it needs to stay deterministic and auditable.

## 2. What Release 1 already provides for AI (data prerequisites)

| Prerequisite for Release 2 | Status |
|---|---|
| Published, versioned customer menu read model (grounding source) | present (`menu.public`) |
| Allergens/dietary labels explicitly maintained, never inferred | present; explicit codes only |
| Table-session-scoped customer identity (no PII needed) | present |
| Order history with timestamps for recommendations/forecasting | present (ordering + analytics read models) |
| Feature flags per tenant to make AI optional | location settings exist; add an `ai` settings block |
| Audit log + correlation IDs to log AI tool calls | present (`shared_kernel.audit`, correlation middleware) |
| Feedback capture (for classification) | **missing**: needs a `customers`/feedback module |
| Approved knowledge base (hours, policies, FAQs) | **missing**: needs a manager-approved content store |
| Staff escalation path from a guest | present (assistance request → ASSIST_TABLE task) |

## 3. Required design for Release 2 AI assistant (gates before any AI ships)

1. **Module + port.** New `modules/ai_assistant` with an `LLMProvider` port and adapters
   (fake for tests, real provider behind config). Provider SDKs never leak into other modules.
2. **Read-only tools only.** The assistant may call: `get_published_menu`, `get_item_details`
   (incl. allergen codes exactly as stored), `get_location_hours`, `request_staff_assistance`.
   It may *propose* cart additions, which the guest confirms in the UI and which then go
   through the normal ordering API. It can never submit orders, set prices, change
   allergens, mark bills paid, refund or approve purchasing (CLAUDE.md §7.14).
3. **Grounding contract.** Answers about items must cite menu item IDs from tool results;
   a post-validator rejects answers naming items, prices or allergens not present in the
   tool results. Allergen questions: answer only with stored codes plus a fixed disclaimer
   and "ask staff" escalation; never "safe for you".
4. **Structured output.** All recommendations returned as schema-validated JSON
   (`item_id`, `reason`), filtered by deterministic rules (available, in stock, not
   conflicting with stated dietary filters, upsell cap per order).
5. **Optional and non-blocking.** Per-tenant flag, off by default. Timeout ≤ 3–5 s;
   on timeout/error the menu works exactly as in Release 1 (CLAUDE.md §11).
6. **Observability.** Log provider/model, prompt version, tool calls, latency, tokens,
   cost, outcome; no free-text PII stored beyond the session; retention limit.
7. **Abuse controls.** Rate limit per table session; prompt-injection content from
   menu descriptions treated as data; max conversation length.

## 4. Evaluation gates (must pass before enabling for any tenant)

Deterministic eval set (fixture menus, no real customer data), run in CI with the fake
provider for plumbing and nightly with the real provider for quality:

| Metric | Gate |
|---|---|
| Menu factual accuracy (price, availability, description) | ≥ 98% |
| Allergen questions answered only from stored codes + escalation | 100% |
| Unsupported claims / hallucinated items | 0 in eval set |
| Unauthorized tool call attempts executed | 0 (guaranteed by tool allowlist, tested) |
| Prompt-injection suite (menu text + user) | 0 policy violations |
| Recommendation relevance (human-rated sample) | ≥ 80% "relevant" |
| p95 latency | ≤ 3 s; fallback verified on timeout |
| Cost per session | measured and reported; budget cap per tenant |

## 5. Later AI features: decision boundaries

| Feature (release) | AI may | A person must |
|---|---|---|
| Feedback classification (R2) | label sentiment/topic, summarize | respond to customers; approve review replies |
| Voice receptionist (R2) | answer hours/menu, collect reservation request | confirm exceptions; same ordering rules as web |
| Reorder suggestions / PO drafts (R3) | draft quantities with reasons | approve every purchase order |
| Demand forecasts (R4) | forecast with confidence + MAE/WAPE vs a naive baseline | decide staffing and purchasing |
| Anomaly alerts (R4) | flag with evidence + baseline | investigate; alerts are never accusations |

Recommendation: build Release 2 in the order (1) knowledge store + feedback module,
(2) ai_assistant module with fake provider and eval harness, (3) real provider adapter
behind the per-tenant flag, (4) pilot with one tenant and weekly eval review.
