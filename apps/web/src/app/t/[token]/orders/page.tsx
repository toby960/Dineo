"use client";

import clsx from "clsx";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { Suspense, useState } from "react";
import { Alert, Button, ConfirmDialog, EmptyState, LiveDot, Spinner, StatusBadge } from "@/components/ui";
import { api, ApiError } from "@/lib/api/client";
import type { CustomerNotificationsOut, CustomerOrderList, CustomerOrderOut as OrderOut } from "@/lib/api/types";
import { customerError } from "@/lib/customer/errors";
import { useLiveQuery } from "@/lib/live";
import { formatMoney } from "@/lib/money";
import { itemStatus, orderStatus } from "@/lib/status";
import { formatTime } from "@/lib/time";
import { CUSTOMER_SSE, useCustomer } from "../context";

const STEPS = ["SUBMITTED", "IN_PREPARATION", "READY", "SERVED"] as const;
const STEP_LABEL: Record<(typeof STEPS)[number], string> = {
  SUBMITTED: "Received",
  IN_PREPARATION: "Preparing",
  READY: "Ready",
  SERVED: "Served",
};

function stepIndex(status: string): number {
  if (status === "ACCEPTED" || status === "SUBMITTED") return 0;
  if (status === "IN_PREPARATION") return 1;
  if (status === "READY") return 2;
  if (status === "SERVED" || status === "COMPLETED" || status === "PARTIALLY_FULFILLED") return 3;
  return -1;
}

function asList(r: CustomerOrderList): OrderOut[] {
  return r.items ?? [];
}

function OrdersInner() {
  const { base } = useCustomer();
  const params = useSearchParams();
  const placed = params.get("placed");
  const orders = useLiveQuery(
    async (signal) => asList(await api<CustomerOrderList>("/api/v1/customer/orders", { auth: "customer", signal })),
    { sseUrl: CUSTOMER_SSE, fallbackMs: 8000 },
  );
  const updates = useLiveQuery(
    (signal) => api<CustomerNotificationsOut>("/api/v1/customer/notifications", { auth: "customer", signal }),
    { sseUrl: null, fallbackMs: 15000 },
  );
  const [cancelling, setCancelling] = useState<OrderOut | null>(null);
  const [cancelBusy, setCancelBusy] = useState(false);
  const [cancelError, setCancelError] = useState<string | null>(null);

  async function cancel() {
    if (!cancelling || cancelBusy) return;
    setCancelBusy(true);
    setCancelError(null);
    try {
      await api(`/api/v1/customer/orders/${cancelling.id}/cancel`, { method: "POST", auth: "customer", body: {} });
      setCancelling(null);
      void orders.refresh();
    } catch (e) {
      const c = customerError(e);
      setCancelError(`${c.title}. ${c.message}`);
    } finally {
      setCancelBusy(false);
    }
  }

  const notEnabled = orders.error instanceof ApiError && orders.error.status === 404;
  const list = [...(orders.data ?? [])].sort((a, b) => b.submitted_at.localeCompare(a.submitted_at));

  return (
    <div className="flex flex-col gap-4">
      <div className="flex items-center justify-between">
        <h1 className="text-lg font-semibold">My orders</h1>
        <LiveDot connected={orders.connected} />
      </div>
      {placed !== null && (
        <Alert tone="success">
          Thanks! Your order{placed ? ` #${placed}` : ""} has been sent to the kitchen.
        </Alert>
      )}
      {orders.loading && !orders.data && !orders.error && (
        <div className="flex justify-center py-10">
          <Spinner />
        </div>
      )}
      {notEnabled && <Alert tone="info">Order tracking isn&apos;t available right now. Please ask a member of staff about your order.</Alert>}
      {orders.error != null && !notEnabled && (
        <Alert tone="warning">
          {customerError(orders.error).title}. We&apos;ll keep trying to refresh.
        </Alert>
      )}
      {orders.data && list.length === 0 && (
        <EmptyState title="No orders yet">
          <Link href={base} className="text-brand-700 underline">
            Browse the menu
          </Link>
        </EmptyState>
      )}
      <ul className="flex flex-col gap-3" aria-live="polite">
        {list.map((o) => {
          const idx = stepIndex(o.status);
          const meta = orderStatus(o.status);
          return (
            <li key={o.id} className="rounded-xl border border-ink-300/70 bg-white p-3 shadow-sm">
              <div className="flex items-center justify-between gap-2">
                <h2 className="font-semibold">Order #{o.number}</h2>
                <StatusBadge meta={meta} />
              </div>
              {o.submitted_at && <p className="text-xs text-ink-500">Placed {formatTime(o.submitted_at)}</p>}
              {idx >= 0 && (
                <ol className="mt-3 grid grid-cols-4 gap-1" aria-label="Progress">
                  {STEPS.map((s, i) => (
                    <li key={s} className="flex flex-col items-center gap-1 text-center">
                      <span className={clsx("h-1.5 w-full rounded-full", i <= idx ? "bg-brand-600" : "bg-ink-100")} />
                      <span className={clsx("text-xs", i <= idx ? "font-medium text-ink-900" : "text-ink-500")}>
                        {STEP_LABEL[s]}
                        {i === idx && <span className="sr-only"> (current)</span>}
                      </span>
                    </li>
                  ))}
                </ol>
              )}
              {o.status === "REJECTED" && (
                <p className="mt-2 text-sm text-red-700">The restaurant couldn&apos;t accept this order. A member of staff can help.</p>
              )}
              <ul className="mt-3 flex flex-col gap-1 border-t border-ink-100 pt-2 text-sm">
                {o.items.map((it) => (
                  <li key={it.id} className="flex items-start justify-between gap-2">
                    <span className={clsx(it.status === "CANCELLED" && "line-through text-ink-500")}>
                      {it.quantity}× {it.name}
                      {it.modifiers.length > 0 && <span className="block text-xs text-ink-500">{it.modifiers.map((m) => m.name).join(", ")}</span>}
                    </span>
                    <span className="shrink-0 text-xs text-ink-500">{itemStatus(it.status).label}</span>
                  </li>
                ))}
              </ul>
              <div className="mt-2 flex items-center justify-between text-sm">
                <span className="text-ink-500">Subtotal</span>
                <span className="font-medium">{formatMoney(o.subtotal_minor, o.currency)}</span>
              </div>
              {(o.status === "SUBMITTED" || o.status === "ACCEPTED") && (
                <Button variant="ghost" size="sm" className="mt-2" onClick={() => setCancelling(o)}>
                  Cancel order
                </Button>
              )}
            </li>
          );
        })}
      </ul>

      {updates.data && updates.data.items.length > 0 && (
        <section aria-labelledby="updates-h" className="flex flex-col gap-2">
          <h2 id="updates-h" className="text-sm font-semibold text-ink-700">
            Updates
          </h2>
          <ul className="flex flex-col gap-1 text-sm">
            {updates.data.items.slice(0, 5).map((n) => (
              <li key={n.id} className="rounded-lg bg-white px-3 py-2">
                <span className="font-medium">{n.title}</span>
                {n.body && <span className="text-ink-700"> — {n.body}</span>}
                <span className="block text-xs text-ink-500">{formatTime(n.created_at)}</span>
              </li>
            ))}
          </ul>
        </section>
      )}

      <ConfirmDialog
        open={cancelling !== null}
        title={`Cancel order #${cancelling?.number ?? ""}?`}
        confirmLabel="Cancel order"
        tone="danger"
        busy={cancelBusy}
        error={cancelError}
        onConfirm={() => void cancel()}
        onCancel={() => {
          setCancelling(null);
          setCancelError(null);
        }}
      >
        <p>Orders can only be cancelled before the kitchen starts on them.</p>
      </ConfirmDialog>
    </div>
  );
}

export default function OrdersPage() {
  return (
    <Suspense>
      <OrdersInner />
    </Suspense>
  );
}
