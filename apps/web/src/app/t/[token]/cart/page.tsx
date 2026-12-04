"use client";

import clsx from "clsx";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useRef, useState } from "react";
import { Alert, Button, EmptyState } from "@/components/ui";
import { api, newIdempotencyKey } from "@/lib/api/client";
import type { CustomerOrderOut as OrderOut } from "@/lib/api/types";
import { cartCount, cartEstimate, emptyCart, ensureSubmissionKey, removeItems, removeLine, setQuantity, toOrderBody } from "@/lib/customer/cart";
import { type CustomerError, customerError } from "@/lib/customer/errors";
import { formatMoney } from "@/lib/money";
import { useCustomer } from "../context";

export default function CartPage() {
  const { cart, updateCart, menu, base, orderingOpen, refreshMenu, refreshInfo } = useCustomer();
  const router = useRouter();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<CustomerError | null>(null);
  const inflight = useRef(false);
  const currency = menu?.currency ?? "USD";
  const flagged = new Set(error?.unavailableIds ?? []);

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
      <div className="flex flex-col gap-4">
        <h1 className="text-lg font-semibold">Your order</h1>
        <EmptyState title="Your cart is empty">
          <Link href={base} className="text-brand-700 underline">
            Browse the menu
          </Link>
        </EmptyState>
      </div>
    );
  }

  const isFlagged = (l: (typeof cart.lines)[number]) =>
    flagged.has(l.menu_item_id) || l.modifier_option_ids.some((id) => flagged.has(id));

  return (
    <div className="flex flex-col gap-4">
      <h1 className="text-lg font-semibold">Your order</h1>
      <ul className="flex flex-col gap-2">
        {cart.lines.map((l) => {
          const bad = isFlagged(l);
          return (
            <li
              key={l.key}
              className={clsx("rounded-xl border bg-white p-3 shadow-sm", bad ? "border-red-400 ring-2 ring-red-200" : "border-ink-300/70")}
            >
              <div className="flex items-start justify-between gap-2">
                <div className="min-w-0">
                  <p className="font-medium">{l.name}</p>
                  {l.modifier_names.length > 0 && <p className="text-sm text-ink-500">{l.modifier_names.join(", ")}</p>}
                  {l.special_instructions && <p className="text-sm italic text-ink-700">“{l.special_instructions}”</p>}
                  {bad && <p className="mt-1 text-sm font-medium text-red-700">No longer available</p>}
                </div>
                <p className="shrink-0 text-sm font-medium">{formatMoney(l.unit_price_minor * l.quantity, currency)}</p>
              </div>
              <div className="mt-2 flex items-center justify-between">
                <div className="flex items-center rounded-lg border border-ink-300" role="group" aria-label={`Quantity of ${l.name}`}>
                  <button
                    type="button"
                    className="h-10 w-10"
                    aria-label={`Decrease ${l.name}`}
                    onClick={() => updateCart((c) => setQuantity(c, l.key, l.quantity - 1))}
                  >
                    −
                  </button>
                  <span className="w-8 text-center text-sm">{l.quantity}</span>
                  <button
                    type="button"
                    className="h-10 w-10"
                    aria-label={`Increase ${l.name}`}
                    onClick={() => updateCart((c) => setQuantity(c, l.key, l.quantity + 1))}
                  >
                    +
                  </button>
                </div>
                <Button variant="ghost" size="sm" aria-label={`Remove ${l.name}`} onClick={() => updateCart((c) => removeLine(c, l.key))}>
                  Remove
                </Button>
              </div>
            </li>
          );
        })}
      </ul>

      <div className="flex items-baseline justify-between rounded-xl bg-white p-3">
        <span className="text-sm text-ink-700">
          Estimated subtotal ({cartCount(cart)} item{cartCount(cart) === 1 ? "" : "s"})
        </span>
        <span className="font-semibold">{formatMoney(cartEstimate(cart), currency)}</span>
      </div>
      <p className="-mt-2 text-xs text-ink-500">Taxes and the final total are calculated by the restaurant and shown on your bill.</p>

      <div aria-live="assertive">
        {error && (
          <Alert tone={error.kind === "retry" ? "warning" : "danger"}>
            <strong>{error.title}.</strong> {error.message}
          </Alert>
        )}
      </div>
      {error?.kind === "unavailable" && flagged.size > 0 && (
        <Button
          variant="secondary"
          onClick={() => {
            updateCart((c) => removeItems(c, new Set(c.lines.filter(isFlagged).map((l) => l.menu_item_id))));
            setError(null);
          }}
        >
          Remove unavailable items
        </Button>
      )}

      {!orderingOpen ? (
        <Alert tone="info">This table isn&apos;t taking new orders right now. Please ask a member of staff.</Alert>
      ) : (
        <Button size="lg" onClick={() => void submit()} loading={busy}>
          {error?.kind === "retry" ? "Retry sending order" : "Send order to kitchen"}
        </Button>
      )}
      <Link href={base} className="text-center text-sm text-brand-700 underline">
        Add more items
      </Link>
    </div>
  );
}
