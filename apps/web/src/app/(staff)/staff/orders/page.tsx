"use client";

import { useState } from "react";
import { Alert, Badge, Button, Card, ConfirmDialog, EmptyState, Field, Input, LiveDot, PageHeader, Segmented, Spinner, StatusBadge } from "@/components/ui";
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
    const res = await action.run(`${verb}-${order.id}`, () =>
      api<OrderOut>(loc(`/orders/${order.id}/${verb}`), { method: "POST", body }),
    );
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

  return (
    <div className="flex flex-col gap-4">
      <PageHeader title="Orders" actions={<LiveDot connected={live.connected} />} />
      <Segmented
        label="Order status"
        value={filter}
        onChange={setFilter}
        options={[
          { value: "active", label: "Active" },
          { value: "served", label: "Served" },
          { value: "closed", label: "Rejected / cancelled" },
          { value: "all", label: "All" },
        ]}
      />
      <p className="sr-only" aria-live="polite">
        {notice}
      </p>
      {action.error && !dialog && <Alert>{action.error}</Alert>}
      {live.error != null && <Alert>{staffError(live.error)}</Alert>}
      {live.loading && !live.data ? (
        <div className="flex justify-center p-10">
          <Spinner />
        </div>
      ) : orders.length === 0 ? (
        <EmptyState title="No orders here" />
      ) : (
        <ul className="grid grid-cols-1 gap-3 md:grid-cols-2 xl:grid-cols-3">
          {orders.map((o) => {
            const b = (v: string) => action.busy === `${v}-${o.id}`;
            const placed = o.submitted_at ?? o.submitted_at;
            return (
              <li key={o.id}>
                <Card className="flex h-full flex-col gap-3 p-4">
                  <div className="flex items-start justify-between gap-2">
                    <div>
                      <h2 className="text-lg font-semibold">
                        #{o.number}
                        {o.table_label && <span className="ml-2 font-normal text-ink-700">Table {o.table_label}</span>}
                      </h2>
                      <p className="text-xs text-ink-500">
                        {placed ? `${formatTime(placed)} · ${minutesSince(placed)} min ago` : ""} · {o.source === "staff" ? "Staff" : "Guest QR"}
                      </p>
                    </div>
                    <StatusBadge meta={orderStatus(o.status)} />
                  </div>
                  <ul className="flex flex-col gap-2 text-sm">
                    {o.items.map((i) => (
                      <li key={i.id} className="flex flex-col">
                        <div className="flex justify-between gap-2">
                          <span className={i.status === "CANCELLED" ? "line-through opacity-60" : ""}>
                            <strong>{i.quantity}×</strong> {i.name}
                          </span>
                          <span className="flex items-center gap-2">
                            <Badge tone={itemStatus(i.status).tone}>{itemStatus(i.status).label}</Badge>
                            <span className="tabular-nums">{formatMoney(i.line_total_minor, o.currency)}</span>
                          </span>
                        </div>
                        {i.modifiers.length > 0 && (
                          <span className="ml-5 text-xs text-ink-500">{i.modifiers.map((m) => m.name).join(", ")}</span>
                        )}
                        {i.special_instructions && (
                          <span className="ml-5 rounded bg-amber-50 px-1 text-xs text-amber-900">Note: {i.special_instructions}</span>
                        )}
                      </li>
                    ))}
                  </ul>
                  <p className="text-sm text-ink-700">
                    Subtotal <span className="font-medium tabular-nums">{formatMoney(o.subtotal_minor, o.currency)}</span>
                  </p>
                  {o.status_reason && <p className="text-xs text-red-700">Reason: {o.status_reason}</p>}
                  {canManage && (
                    <div className="mt-auto flex flex-wrap gap-2">
                      {o.status === "SUBMITTED" && (
                        <>
                          <Button loading={b("accept")} onClick={() => void act(o, "accept")}>
                            Accept
                          </Button>
                          <Button variant="secondary" onClick={() => setDialog({ kind: "reject", order: o })}>
                            Reject
                          </Button>
                        </>
                      )}
                      {o.status === "READY" && (
                        <Button loading={b("serve")} onClick={() => void act(o, "serve")}>
                          Mark served
                        </Button>
                      )}
                      {(o.status === "SUBMITTED" || o.status === "ACCEPTED") && (
                        <Button variant="ghost" onClick={() => setDialog({ kind: "cancel", order: o })}>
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
