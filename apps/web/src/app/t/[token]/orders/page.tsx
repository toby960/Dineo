"use client";

import clsx from "clsx";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { Suspense, useEffect, useState } from "react";
import { Alert, Button, ConfirmDialog, EmptyState, Icon, LiveDot, Skeleton, Spinner, StatusBadge } from "@/components/ui";
import { api, ApiError } from "@/lib/api/client";
import type { CustomerNotificationsOut, CustomerOrderList, CustomerOrderOut as OrderOut } from "@/lib/api/types";
import { canGuestCancel, nextCancelDeadline } from "@/lib/customer/cancel";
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

const ITEM_DOT: Record<string, string> = {
  neutral: "bg-ink-400",
  info: "bg-sky-500",
  success: "bg-emerald-500",
  warning: "bg-amber-500",
  danger: "bg-red-500",
  brand: "bg-brand-500",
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

  // Re-render when a cancel window closes so the button disappears on time.
  const [now, setNow] = useState(() => Date.now());
  const deadline = nextCancelDeadline(orders.data ?? [], now);
  useEffect(() => {
    if (deadline === null) return;
    const t = setTimeout(() => setNow(Date.now()), deadline + 50);
    return () => clearTimeout(t);
  }, [deadline]);

  const notEnabled = orders.error instanceof ApiError && orders.error.status === 404;
  const list = [...(orders.data ?? [])].sort((a, b) => b.submitted_at.localeCompare(a.submitted_at));

  return (
    <div className="flex flex-col gap-5">
      <div className="flex items-end justify-between gap-3">
        <div>
          <p className="text-[11px] font-semibold uppercase tracking-[0.16em] text-brand-700">Live tracking</p>
          <h1 className="mt-1 font-display text-[1.75rem] font-semibold tracking-[-0.02em] text-ink-900">My orders</h1>
        </div>
        <div className="pb-1.5">
          <LiveDot connected={orders.connected} />
        </div>
      </div>
      {placed !== null && (
        <div
          role="status"
          className="flex animate-fade-up items-center gap-3.5 rounded-2xl border border-emerald-200 bg-gradient-to-br from-emerald-50 to-white p-4 shadow-card"
        >
          <span aria-hidden="true" className="inline-flex h-11 w-11 shrink-0 items-center justify-center rounded-full bg-emerald-700 text-white ring-4 ring-emerald-100">
            <Icon name="check" className="h-5 w-5" strokeWidth={2.5} />
          </span>
          <p className="text-sm font-medium text-emerald-900">
            Thanks! Your order{placed ? ` #${placed}` : ""} has been sent to the kitchen.
          </p>
        </div>
      )}
      {orders.loading && !orders.data && !orders.error && (
        <div className="flex flex-col gap-3">
          <div className="flex justify-center text-brand-600">
            <Spinner />
          </div>
          <Skeleton className="h-40 w-full rounded-2xl" />
        </div>
      )}
      {notEnabled && <Alert tone="info">Order tracking isn&apos;t available right now. Please ask a member of staff about your order.</Alert>}
      {orders.error != null && !notEnabled && (
        <Alert tone="warning">
          {customerError(orders.error).title}. We&apos;ll keep trying to refresh.
        </Alert>
      )}
      {orders.data && list.length === 0 && (
        <EmptyState title="No orders yet" icon="clock">
          <Link href={base} className="font-semibold text-brand-700 underline underline-offset-2">
            Browse the menu
          </Link>
        </EmptyState>
      )}
      <ul className="flex flex-col gap-4" aria-live="polite">
        {list.map((o) => {
          const idx = stepIndex(o.status);
          const meta = orderStatus(o.status);
          const stopped = o.status === "CANCELLED" || o.status === "REJECTED";
          return (
            <li key={o.id} className="overflow-hidden rounded-2xl border border-ink-200 bg-white shadow-card">
              <div className="p-4">
                <div className="flex items-center justify-between gap-2">
                  <h2 className="font-display text-xl font-semibold tracking-[-0.01em] text-ink-900">Order #{o.number}</h2>
                  <StatusBadge meta={meta} />
                </div>
                {o.submitted_at && (
                  <p className="mt-0.5 inline-flex items-center gap-1 text-xs text-ink-500">
                    <Icon name="clock" className="h-3.5 w-3.5" />
                    Placed {formatTime(o.submitted_at)}
                  </p>
                )}
                {idx >= 0 && (
                  <ol className="mt-4 grid grid-cols-4" aria-label="Progress">
                    {STEPS.map((s, i) => {
                      const done = i < idx || (i === idx && i === STEPS.length - 1);
                      const current = i === idx && !done;
                      return (
                        <li key={s} className="relative flex flex-col items-center gap-1.5 text-center">
                          {i > 0 && (
                            <span
                              aria-hidden="true"
                              className={clsx(
                                "absolute right-1/2 top-3.5 h-0.5 w-full -translate-y-1/2",
                                i <= idx ? "bg-brand-600" : "bg-ink-200",
                              )}
                            />
                          )}
                          <span
                            aria-hidden="true"
                            className={clsx(
                              "relative z-[1] inline-flex h-7 w-7 items-center justify-center rounded-full",
                              done && "bg-brand-600 text-white",
                              current && "bg-white text-brand-600 ring-2 ring-brand-600",
                              !done && !current && "bg-white text-ink-400 ring-2 ring-ink-200",
                            )}
                          >
                            {done ? (
                              <Icon name="check" className="h-3.5 w-3.5" strokeWidth={3} />
                            ) : current ? (
                              <span className="h-2.5 w-2.5 animate-pulse-ring rounded-full bg-brand-600" />
                            ) : (
                              <span className="h-1.5 w-1.5 rounded-full bg-ink-300" />
                            )}
                          </span>
                          <span className={clsx("text-xs", i <= idx ? "font-semibold text-ink-900" : "text-ink-500")}>
                            {STEP_LABEL[s]}
                            {i === idx && <span className="sr-only"> (current)</span>}
                          </span>
                        </li>
                      );
                    })}
                  </ol>
                )}
                {o.status === "REJECTED" && (
                  <p className="mt-3 flex items-start gap-2 rounded-xl bg-red-50 px-3 py-2 text-sm text-red-800 ring-1 ring-inset ring-red-200">
                    <Icon name="alert" className="mt-0.5 h-4 w-4" strokeWidth={2} />
                    The restaurant couldn&apos;t accept this order. A member of staff can help.
                  </p>
                )}
              </div>
              <ul className={clsx("flex flex-col gap-2 border-t border-dashed border-ink-200 bg-ink-50/60 px-4 py-3 text-sm", stopped && "bg-ink-50")}>
                {o.items.map((it) => {
                  const st = itemStatus(it.status);
                  return (
                    <li key={it.id} className="flex items-start justify-between gap-3">
                      <span className={clsx("min-w-0", it.status === "CANCELLED" ? "text-ink-500 line-through" : "text-ink-900")}>
                        <span className="tabular font-semibold">{it.quantity}×</span> {it.name}
                        {it.modifiers.length > 0 && <span className="block text-xs text-ink-500">{it.modifiers.map((m) => m.name).join(", ")}</span>}
                      </span>
                      <span className="inline-flex shrink-0 items-center gap-1.5 text-xs font-medium text-ink-600">
                        <span aria-hidden="true" className={clsx("h-1.5 w-1.5 rounded-full", ITEM_DOT[st.tone])} />
                        {st.label}
                      </span>
                    </li>
                  );
                })}
              </ul>
              <div className="flex items-center justify-between gap-3 border-t border-ink-100 px-4 py-3">
                <span className="text-sm text-ink-500">Subtotal</span>
                <span className="tabular font-semibold text-ink-900">{formatMoney(o.subtotal_minor, o.currency)}</span>
              </div>
              {canGuestCancel(o, now) && (
                <div className="border-t border-ink-100 px-2 py-1.5">
                  <Button variant="ghost" size="sm" className="w-full text-red-700 hover:bg-red-50 hover:text-red-800" onClick={() => setCancelling(o)}>
                    <Icon name="x" className="h-4 w-4" strokeWidth={2} />
                    Cancel order
                  </Button>
                </div>
              )}
            </li>
          );
        })}
      </ul>

      {updates.data && updates.data.items.length > 0 && (
        <section aria-labelledby="updates-h" className="flex flex-col gap-3">
          <h2 id="updates-h" className="flex items-center gap-2 text-xs font-semibold uppercase tracking-wider text-ink-500">
            <Icon name="bell" className="h-4 w-4" />
            Updates
          </h2>
          <ul className="flex flex-col overflow-hidden rounded-2xl border border-ink-200 bg-white text-sm shadow-card">
            {updates.data.items.slice(0, 5).map((n) => (
              <li key={n.id} className="flex gap-3 border-t border-ink-100 px-4 py-3 first:border-t-0">
                <span aria-hidden="true" className="mt-1.5 h-2 w-2 shrink-0 rounded-full bg-brand-500" />
                <span className="min-w-0 flex-1">
                  <span className="font-semibold text-ink-900">{n.title}</span>
                  {n.body && <span className="text-ink-700"> — {n.body}</span>}
                  <span className="mt-0.5 block text-xs text-ink-500">{formatTime(n.created_at)}</span>
                </span>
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
