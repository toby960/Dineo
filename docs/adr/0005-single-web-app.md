# ADR-0005: One Next.js app with role areas instead of four apps
Status: accepted (2026-12-04)
Context: CLAUDE.md suggests customer/staff/kitchen/admin apps. At pilot scale four builds,
four deploys and duplicated auth/client code add cost without benefit.
Decision: `apps/web` (Next.js App Router, TypeScript) with route areas `/t/[token]`
(customer), `/kitchen`, `/staff`, `/admin`, sharing a typed API client generated from the
OpenAPI schema. `/api/*` is proxied to FastAPI (same origin ⇒ cookies, no CORS).
Consequences: areas can be split into separate apps later; code in each area must not
import another area's components (shared UI lives in `src/components/ui`).
