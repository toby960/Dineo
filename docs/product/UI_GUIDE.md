# Web UI guide (apps/web)

One Next.js app (ADR-0005). Client components fetch from `/api/*` (proxied to FastAPI).

## Areas and routes
| Route | Who | Notes |
|---|---|---|
| `/t/[token]` (+ `/cart`, `/orders`, `/bill`, `/payment/[id]`) | Guest | Opens/joins the table session from the QR token. Menu with search, item sheet (modifier min/max, allergens), cart in localStorage per table session, idempotent submit, live order tracker, call staff, bill preview → request bill (confirm; stops ordering), equal split, tips, pay. |
| `/fake-pay/[ref]` | Guest (dev only) | Hosted page of the FAKE payment provider. Approve/decline, then back to `?return=` (same-origin paths only). |
| `/login` | Staff | Cookie session + CSRF double-submit (ADR-0006). |
| `/staff`, `/staff/orders`, `/staff/tasks`, `/kitchen` | Floor, kitchen | Live via SSE hints + REST snapshot resync (`useLiveQuery`). |
| `/admin/menu`, `/tables`, `/settings`, `/users`, `/payments`, `/reports` | Managers | Actions hidden without permission (`useStaff().can`); 403 still handled. |

## Rules the UI follows
- The server is authoritative: no prices or totals are sent; cart totals are labelled estimates.
- Payment is shown as paid only when `GET /customer/payments/{id}` says `SUCCEEDED`
  (set by a verified webhook). A redirect back is never proof.
- Retryable writes (order submit, payment, refund, manual payment) use one Idempotency-Key per
  attempt, reused on retry until success (`lib/customer/cart.ensureSubmissionKey`,
  `lib/idempotency.createIdempotentAction`). Double taps share one request.
- Allergens: verified codes are listed as "Contains …"; unverified items always say
  "Allergen info not verified — please ask staff". Nothing implies an item is safe.
- Accessibility: one `h1` per page, labelled inputs, visible focus, `aria-live` for status changes,
  status colour always paired with text, large touch targets on KDS.
- Never `dangerouslySetInnerHTML`; QR SVGs render through `<img src="data:image/svg+xml,...">`.

## Development
```
make seed                     # demo tenant "Demo Bistro" (prints logins + table URLs)
cd apps/web && pnpm dev       # :3000
pnpm lint && pnpm typecheck && pnpm test && pnpm build
pnpm e2e                      # needs API + web running and the demo seed
pnpm gen:api                  # types from the running API; pnpm gen:api:file builds the schema in-process
```
