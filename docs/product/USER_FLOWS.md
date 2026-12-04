# User Flows (Release 1)

**Guest:** scan table QR → `/t/{token}` opens/joins table session → browse published menu
(verified allergens only; otherwise "ask staff") → cart with modifiers & notes → submit
(idempotent) → live order status → call staff any time → request bill → optional split /
tip → pay via provider checkout → status shows paid only after verified webhook.

**Kitchen:** `/kitchen` per station → new tickets appear live → start / ready per item or
ticket → bump; recall if needed. Items on several stations become "ready" only when every
station is done.

**Server/floor:** `/staff` floor map (status, minutes in status, assistance flags) → tasks
(serve ready orders, assist, clear, clean) claim → complete → mark orders served → after
payment confirm vacated → start/finish cleaning → table available.

**Cashier:** bills, discounts (audited), cash/external-terminal payments when provider is
down, refunds (manager permission).

**Manager/admin:** menu editing + publish, 86 items, tables + QR print/rotate, settings
(tax, service charge, tips, acceptance mode), users & roles, reports (sales, items, service
times, payments/reconciliation).
