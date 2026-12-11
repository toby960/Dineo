"use client";

import clsx from "clsx";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useMemo, useRef, useState } from "react";
import { Alert, Button, EmptyState, Icon } from "@/components/ui";
import { api, newIdempotencyKey } from "@/lib/api/client";
import type { CustomerOrderOut as OrderOut } from "@/lib/api/types";
import {
  cartCount,
  emptyCart,
  ensureSubmissionKey,
  lineUnavailable,
  menuAvailability,
  orderableEstimate,
  removeLine,
  removeLines,
  setQuantity,
  toOrderBody,
} from "@/lib/customer/cart";
import { type CustomerError, customerError } from "@/lib/customer/errors";
import { formatMoney } from "@/lib/money";
import { useCustomer } from "../context";
import { DishTile, Stepper } from "../ItemSheet";

export default function CartPage() {
  const { cart, updateCart, menu, base, orderingOpen, refreshMenu, refreshInfo } = useCustomer();
  const router = useRouter();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<CustomerError | null>(null);
  const inflight = useRef(false);
  const currency = menu?.currency ?? "USD";
  const flagged = new Set(error?.unavailableIds ?? []);
  const avail = useMemo(() => menuAvailability(menu), [menu]);
  // Presentational only: which category each item belongs to (for its tile).
  const categoryOf = useMemo(() => {
    const m = new Map<string, string>();
    for (const c of menu?.categories ?? []) for (const i of c.items) m.set(i.id, c.name);
    return m;
  }, [menu]);

  async function submit() {
    if (inflight.current || cart.lines.length === 0) return; // double-tap safe
    inflight.current = true;
    setBusy(true);
    setError(null);
    // One key per distinct cart, persisted with the cart so a retry (even after reload)
    // re-sends the same key and the server never creates a duplicate order.
    const { cart: keyed, key } = ensureSubmissionKey(cart, newIdempotencyKey);
    updateCart(() => keyed);
    try {
      const order = await api<OrderOut>("/api/v1/customer/orders", {
        method: "POST",
        auth: "customer",
        body: toOrderBody(keyed),
        idempotencyKey: key,
      });
      updateCart(() => emptyCart());
      router.push(`${base}/orders?placed=${encodeURIComponent(order?.number ?? "")}`);
    } catch (e) {
      const c = customerError(e);
      setError(c);
      if (c.kind === "unavailable") void refreshMenu();
      if (c.kind === "not_orderable") void refreshInfo();
    } finally {
      inflight.current = false;
      setBusy(false);
    }
  }

  if (cart.lines.length === 0) {
    return (
      <div className="flex flex-col gap-5">
        <h1 className="font-display text-[1.75rem] font-semibold tracking-[-0.02em] text-ink-900">Your order</h1>
        <EmptyState title="Your cart is empty" icon="bag">
          <p className="mb-4">Pick something delicious and it will appear here.</p>
          <Link
            href={base}
            className="inline-flex h-11 items-center gap-2 rounded-full bg-ink-900 px-5 text-sm font-semibold text-white shadow-lift transition-colors hover:bg-ink-800"
          >
            <Icon name="utensils" className="h-4 w-4" />
            Browse the menu
          </Link>
        </EmptyState>
      </div>
    );
  }

  // Sold out per the server's last refusal, or per the menu as currently loaded.
  const isFlagged = (l: (typeof cart.lines)[number]) =>
    flagged.has(l.menu_item_id) || l.modifier_option_ids.some((id) => flagged.has(id)) || lineUnavailable(l, avail);
  const anyFlagged = cart.lines.some(isFlagged);
  const n = cartCount({ lines: cart.lines.filter((l) => !isFlagged(l)) });

  return (
    <div className="flex flex-col gap-5">
      <div>
        <p className="text-[11px] font-semibold uppercase tracking-[0.16em] text-brand-700">Review &amp; send</p>
        <h1 className="mt-1 font-display text-[1.75rem] font-semibold tracking-[-0.02em] text-ink-900">Your order</h1>
      </div>
      <ul className="flex flex-col gap-3">
        {cart.lines.map((l) => {
          const bad = isFlagged(l);
          return (
            <li
              key={l.key}
              className={clsx(
                "rounded-2xl border bg-white p-3.5 shadow-card transition-colors",
                bad ? "border-red-300 ring-2 ring-red-200" : "border-ink-200",
              )}
            >
              <div className="flex gap-3.5">
                <DishTile category={categoryOf.get(l.menu_item_id)} muted={bad} className="h-14 w-14 rounded-xl" iconClassName="h-6 w-6" />
                <div className="min-w-0 flex-1">
                  <div className="flex items-start justify-between gap-3">
                    <p className="font-semibold leading-snug tracking-[-0.01em] text-ink-900">{l.name}</p>
                    <p className="tabular shrink-0 font-semibold text-ink-900">{formatMoney(l.unit_price_minor * l.quantity, currency)}</p>
                  </div>
                  {l.modifier_names.length > 0 && <p className="mt-0.5 text-sm text-ink-500">{l.modifier_names.join(", ")}</p>}
                  {l.special_instructions && (
                    <p className="mt-1.5 rounded-lg bg-ink-50 px-2.5 py-1.5 text-sm italic text-ink-700 ring-1 ring-inset ring-ink-200">
                      “{l.special_instructions}”
                    </p>
                  )}
                  {bad && (
                    <p className="mt-1.5 inline-flex items-center gap-1.5 text-sm font-semibold text-red-700">
                      <Icon name="alert" className="h-4 w-4" strokeWidth={2} />
                      No longer available
                    </p>
                  )}
                </div>
              </div>
              <div className="mt-3 flex items-center justify-between border-t border-dashed border-ink-200 pt-3">
                <Stepper
                  value={l.quantity}
                  groupLabel={`Quantity of ${l.name}`}
                  decreaseLabel={`Decrease ${l.name}`}
                  increaseLabel={`Increase ${l.name}`}
                  onDecrease={() => updateCart((c) => setQuantity(c, l.key, l.quantity - 1))}
                  onIncrease={() => updateCart((c) => setQuantity(c, l.key, l.quantity + 1))}
                />
                <Button
                  variant="ghost"
                  size="sm"
                  className="rounded-full text-ink-600"
                  aria-label={`Remove ${l.name}`}
                  onClick={() => updateCart((c) => removeLine(c, l.key))}
                >
                  <Icon name="x" className="h-4 w-4" strokeWidth={2} />
                  Remove
                </Button>
              </div>
            </li>
          );
        })}
      </ul>

      <div className="rounded-2xl border border-ink-200 bg-white p-4 shadow-card">
        <div className="flex items-baseline justify-between gap-3">
          <span className="text-sm text-ink-700">
            Estimated subtotal ({n} item{n === 1 ? "" : "s"})
          </span>
          <span className="tabular font-display text-2xl font-semibold tracking-[-0.02em] text-ink-900">
            {formatMoney(orderableEstimate(cart, isFlagged), currency)}
          </span>
        </div>
        <p className="mt-2 flex items-start gap-1.5 border-t border-dashed border-ink-200 pt-2.5 text-xs text-ink-500">
          <Icon name="info" className="mt-px h-3.5 w-3.5" />
          Taxes and the final total are calculated by the restaurant and shown on your bill.
        </p>
        {anyFlagged && <p className="mt-1.5 text-xs text-red-700">Items that are no longer available are not included.</p>}
      </div>

      <div aria-live="assertive">
        {error && (
          <Alert tone={error.kind === "retry" ? "warning" : "danger"}>
            <strong>{error.title}.</strong> {error.message}
          </Alert>
        )}
      </div>
      {anyFlagged && (
        <Button
          variant="secondary"
          onClick={() => {
            updateCart((c) => removeLines(c, new Set(c.lines.filter(isFlagged).map((l) => l.key))));
            setError(null);
          }}
        >
          Remove unavailable items
        </Button>
      )}

      {!orderingOpen ? (
        <Alert tone="info">This table isn&apos;t taking new orders right now. Please ask a member of staff.</Alert>
      ) : (
        <Button size="lg" className="h-14 rounded-2xl text-base shadow-glow" onClick={() => void submit()} loading={busy}>
          {!busy && <Icon name={error?.kind === "retry" ? "refresh" : "flame"} className="h-5 w-5" />}
          {error?.kind === "retry" ? "Retry sending order" : "Send order to kitchen"}
        </Button>
      )}
      <Link
        href={base}
        className="inline-flex items-center justify-center gap-1.5 self-center rounded-full px-4 py-2 text-sm font-semibold text-brand-700 transition-colors hover:bg-brand-50"
      >
        <Icon name="plus" className="h-4 w-4" strokeWidth={2} />
        Add more items
      </Link>
    </div>
  );
}
