"use client";

import clsx from "clsx";
import { useState } from "react";
import {
  Alert,
  Badge,
  Button,
  Card,
  ConfirmDialog,
  EmptyState,
  Field,
  Icon,
  Input,
  LiveDot,
  PageHeader,
  Segmented,
  Skeleton,
  StatusBadge,
} from "@/components/ui";
import { api, ApiError } from "@/lib/api/client";
import type { OrderOut } from "@/lib/api/types";
import { staffError } from "@/lib/errors";
import { useLiveQuery } from "@/lib/live";
import { formatMoney } from "@/lib/money";
import { itemStatus, orderStatus } from "@/lib/status";
import { useStaff } from "@/lib/staff/context";
import { formatTime, minutesSince } from "@/lib/time";
import { useAction } from "@/lib/useAction";

type Filter = "active" | "served" | "closed" | "all";
const FILTERS: Record<Filter, Set<string> | null> = {
  active: new Set(["SUBMITTED", "ACCEPTED", "IN_PREPARATION", "READY"]),
  served: new Set(["SERVED", "COMPLETED", "PARTIALLY_FULFILLED"]),
  closed: new Set(["REJECTED", "CANCELLED", "CANCEL_REQUESTED"]),
  all: null,
};

const ACCENT: Record<string, string> = {
  success: "bg-emerald-500",
  info: "bg-sky-500",
  brand: "bg-brand-500",
  warning: "bg-amber-500",
  danger: "bg-red-500",
  neutral: "bg-ink-300",
};

type Dialog = { kind: "reject" | "cancel"; order: OrderOut } | null;

class ModuleDisabled extends Error {}

export default function OrdersPage() {
  const { loc, can } = useStaff();
  const allowed = can("orders.read");
  const canManage = can("orders.manage");
  const [filter, setFilter] = useState<Filter>("active");
  const live = useLiveQuery(
    async (signal) => {
      try {
        const res = await api<OrderOut[] | { items: OrderOut[] }>(loc("/orders"), { signal });
        return Array.isArray(res) ? res : (res?.items ?? []);
      } catch (e) {
        if (e instanceof ApiError && e.status === 404 && e.code === "NOT_FOUND") throw new ModuleDisabled();
        throw e;
      }
    },
    { sseUrl: allowed ? loc("/realtime") : null, fallbackMs: 15_000, enabled: allowed },
  );
  const action = useAction();
  const [dialog, setDialog] = useState<Dialog>(null);
  const [reason, setReason] = useState("");
  const [notice, setNotice] = useState("");

  async function act(order: OrderOut, verb: "accept" | "reject" | "serve" | "cancel", body?: unknown) {
    const res = await action.run(`${verb}-${order.id}`, () => api<OrderOut>(loc(`/orders/${order.id}/${verb}`), { method: "POST", body }));
    if (res) {
      live.setData((d) => (d ? d.map((o) => (o.id === res.id ? { ...o, ...res } : o)) : d));
      setNotice(`Order ${order.number}: ${orderStatus(res.status ?? "").label}`);
      setDialog(null);
      setReason("");
    }
    void live.refresh();
  }

  if (!allowed) {
    return (
      <>
        <PageHeader title="Orders" />
        <Alert tone="warning">You don&apos;t have permission to view orders.</Alert>
      </>
    );
  }

  if (live.error instanceof ModuleDisabled) {
    return (
      <>
        <PageHeader title="Orders" />
        <EmptyState title="Ordering service is not enabled on this server">
          Orders will appear here once the ordering module is switched on.
        </EmptyState>
      </>
    );
  }

  const set = FILTERS[filter];
  const orders = (live.data ?? [])
    .filter((o) => !set || set.has(o.status))
    .sort((a, b) => (a.submitted_at ?? a.submitted_at ?? "").localeCompare(b.submitted_at ?? b.submitted_at ?? ""));

  const all = live.data ?? [];
  const countFor = (f: Filter) => all.filter((o) => !FILTERS[f] || FILTERS[f]!.has(o.status)).length;
  const withCount = (f: Filter, label: string) =>
    live.data ? (
      <span className="inline-flex items-center gap-1.5">
        {label}
        <span aria-hidden="true" className="tabular rounded-md bg-ink-200/70 px-1.5 text-xs leading-5 text-ink-700">
          {countFor(f)}
        </span>
      </span>
    ) : (
      label
    );

  return (
    <div className="flex flex-col gap-5">
      <PageHeader eyebrow="Service" title="Orders" actions={<LiveDot connected={live.connected} />} />
      <div className="scroll-rail -mx-1 overflow-x-auto px-1">
        <Segmented
          label="Order status"
          value={filter}
          onChange={setFilter}
          options={[
            { value: "active", label: withCount("active", "Active") },
            { value: "served", label: withCount("served", "Served") },
            { value: "closed", label: withCount("closed", "Rejected / cancelled") },
            { value: "all", label: withCount("all", "All") },
          ]}
        />
      </div>
      <p className="sr-only" aria-live="polite">
        {notice}
      </p>
      {action.error && !dialog && <Alert>{action.error}</Alert>}
      {live.error != null && <Alert>{staffError(live.error)}</Alert>}
      {live.loading && !live.data ? (
        <ul aria-hidden="true" className="grid grid-cols-1 gap-4 md:grid-cols-2 xl:grid-cols-3">
          {[0, 1, 2].map((i) => (
            <li key={i} className="rounded-2xl border border-ink-200 bg-white p-4 shadow-card">
              <Skeleton className="h-6 w-32" />
              <Skeleton className="mt-2 h-3 w-40" />
              <Skeleton className="mt-5 h-4 w-full" />
              <Skeleton className="mt-2 h-4 w-3/4" />
            </li>
          ))}
        </ul>
      ) : orders.length === 0 ? (
        <EmptyState title="No orders here" icon="orders" />
      ) : (
        <ul className="grid grid-cols-1 gap-4 md:grid-cols-2 xl:grid-cols-3">
          {orders.map((o) => {
            const b = (v: string) => action.busy === `${v}-${o.id}`;
            const placed = o.submitted_at ?? o.submitted_at;
            const age = placed ? minutesSince(placed) : 0;
            const meta = orderStatus(o.status);
            const late = placed && age >= 15 && FILTERS.active!.has(o.status);
            const hasActions = canManage && (o.status === "SUBMITTED" || o.status === "READY" || o.status === "ACCEPTED");
            return (
              <li key={o.id} className="min-w-0">
                <Card
                  className={clsx(
                    "relative flex h-full flex-col overflow-hidden transition-[box-shadow,transform] duration-200 hover:-translate-y-0.5 hover:shadow-lift",
                    o.status === "READY" && "border-emerald-300 ring-1 ring-emerald-200",
                  )}
                >
                  <span aria-hidden="true" className={clsx("absolute inset-x-0 top-0 h-1", ACCENT[meta.tone])} />
                  <div className="flex flex-col gap-2 px-4 pb-3 pt-5">
                    <div className="flex items-start justify-between gap-3">
                      <h2 className="tabular min-w-0 text-xl font-semibold tracking-[-0.02em] text-ink-900">
                        #{o.number}
                        {o.table_label && (
                          <span className="ml-2 inline-block max-w-full text-base font-medium tracking-normal text-ink-600">
                            Table {o.table_label}
                          </span>
                        )}
                      </h2>
                      <StatusBadge meta={meta} className="mt-0.5 shrink-0 whitespace-nowrap" />
                    </div>
                    <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-ink-500">
                      {placed && (
                        <span
                          className={clsx("tabular inline-flex items-center gap-1 font-medium", late ? "text-red-700" : "text-ink-600")}
                        >
                          <Icon name="clock" className="h-3.5 w-3.5" />
                          {formatTime(placed)} · {age} min ago
                        </span>
                      )}
                      <span className="inline-flex items-center gap-1">
                        <Icon name={o.source === "staff" ? "user" : "qr"} className="h-3.5 w-3.5" />
                        {o.source === "staff" ? "Staff" : "Guest QR"}
                      </span>
                    </div>
                  </div>
                  <ul className="flex flex-col divide-y divide-ink-100 border-y border-ink-100 text-sm">
                    {o.items.map((i) => {
                      const cancelled = i.status === "CANCELLED";
                      const im = itemStatus(i.status);
                      return (
                        <li key={i.id} className="flex gap-3 px-4 py-2.5">
                          <span className="tabular inline-flex h-6 min-w-7 shrink-0 items-center justify-center rounded-md bg-ink-100 px-1 text-xs font-bold text-ink-800">
                            {i.quantity}×
                          </span>
                          <div className="flex min-w-0 flex-1 flex-col gap-1">
                            <div className="flex items-start justify-between gap-2">
                              <span className={clsx("font-medium", cancelled ? "text-ink-500 line-through" : "text-ink-900")}>
                                {i.name}
                              </span>
                              <span className="tabular shrink-0 font-semibold text-ink-900">
                                {formatMoney(i.line_total_minor, o.currency)}
                              </span>
                            </div>
                            {i.modifiers.length > 0 && (
                              <span className="text-xs text-ink-500">{i.modifiers.map((m) => m.name).join(", ")}</span>
                            )}
                            {i.special_instructions && (
                              <span className="flex items-start gap-1.5 rounded-lg bg-amber-50 px-2 py-1 text-xs text-amber-900 ring-1 ring-inset ring-amber-200">
                                <Icon name="note" className="mt-px h-3.5 w-3.5" />
                                <span>Note: {i.special_instructions}</span>
                              </span>
                            )}
                            <span>
                              <Badge tone={im.tone} dot className="text-[11px]">
                                {im.label}
                              </Badge>
                            </span>
                          </div>
                        </li>
                      );
                    })}
                  </ul>
                  <div className="flex flex-col gap-2 px-4 py-3">
                    <p className="flex items-baseline justify-between text-sm text-ink-600">
                      Subtotal{" "}
                      <span className="tabular text-base font-semibold text-ink-900">{formatMoney(o.subtotal_minor, o.currency)}</span>
                    </p>
                    {o.status_reason && (
                      <p className="rounded-lg bg-red-50 px-2.5 py-1.5 text-xs text-red-800 ring-1 ring-inset ring-red-200">
                        Reason: {o.status_reason}
                      </p>
                    )}
                  </div>
                  {hasActions && (
                    <div className="mt-auto flex flex-wrap items-center gap-2 border-t border-ink-100 bg-ink-50/60 px-4 py-3">
                      {o.status === "SUBMITTED" && (
                        <>
                          <Button loading={b("accept")} onClick={() => void act(o, "accept")}>
                            <Icon name="check" className="h-4 w-4" strokeWidth={2} />
                            Accept
                          </Button>
                          <Button variant="secondary" onClick={() => setDialog({ kind: "reject", order: o })}>
                            Reject
                          </Button>
                        </>
                      )}
                      {o.status === "READY" && (
                        <Button loading={b("serve")} onClick={() => void act(o, "serve")}>
                          <Icon name="utensils" className="h-4 w-4" />
                          Mark served
                        </Button>
                      )}
                      {(o.status === "SUBMITTED" || o.status === "ACCEPTED") && (
                        <Button variant="ghost" className="ml-auto" onClick={() => setDialog({ kind: "cancel", order: o })}>
                          Cancel order
                        </Button>
                      )}
                    </div>
                  )}
                </Card>
              </li>
            );
          })}
        </ul>
      )}

      <ConfirmDialog
        open={dialog !== null}
        title={dialog ? `${dialog.kind === "reject" ? "Reject" : "Cancel"} order #${dialog.order.number}?` : ""}
        confirmLabel={dialog?.kind === "reject" ? "Reject order" : "Cancel order"}
        tone="danger"
        busy={!!dialog && action.busy === `${dialog.kind}-${dialog.order.id}`}
        error={action.error}
        onCancel={() => {
          setDialog(null);
          setReason("");
          action.setError(null);
        }}
        onConfirm={() => {
          if (!dialog) return;
          if (!reason.trim()) {
            action.setError("A reason is required.");
            return;
          }
          void act(dialog.order, dialog.kind, { reason: reason.trim() });
        }}
      >
        <p>The guest will be told the order could not go ahead. This is recorded in the audit log.</p>
        <Field label="Reason (required)">
          {(id) => <Input id={id} value={reason} maxLength={200} onChange={(e) => setReason(e.target.value)} />}
        </Field>
      </ConfirmDialog>
    </div>
  );
}
