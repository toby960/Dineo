"use client";

import clsx from "clsx";
import { useEffect, useMemo, useState } from "react";
import { Alert, Badge, Button, Card, ConfirmDialog, EmptyState, Field, Input, LiveDot, PageHeader, Spinner, StatusBadge } from "@/components/ui";
import { api } from "@/lib/api/client";
import type { TableOut } from "@/lib/api/types";
import { staffError } from "@/lib/errors";
import { useLiveQuery } from "@/lib/live";
import { ASSISTANCE_REASON_LABEL, tableStatus } from "@/lib/status";
import { useStaff } from "@/lib/staff/context";
import { useAction } from "@/lib/useAction";

const OCCUPIED = new Set(["SESSION_OPEN", "ORDERING", "ACTIVE_DINING", "PAYMENT_PENDING", "PAID_AWAITING_CLEARANCE"]);
const STATUS_ORDER = [
  "AVAILABLE",
  "SESSION_OPEN",
  "ORDERING",
  "ACTIVE_DINING",
  "PAYMENT_PENDING",
  "PAID_AWAITING_CLEARANCE",
  "VACATED",
  "CLEANING",
  "OUT_OF_SERVICE",
];

const STRIPE: Record<string, string> = {
  success: "border-l-emerald-500",
  info: "border-l-sky-500",
  brand: "border-l-brand-500",
  warning: "border-l-amber-500",
  danger: "border-l-red-500",
  neutral: "border-l-ink-300",
};

type Pending =
  | { kind: "vacate"; table: TableOut }
  | { kind: "close"; table: TableOut }
  | { kind: "oos"; table: TableOut }
  | null;

export default function FloorPage() {
  const { loc, can } = useStaff();
  const allowed = can("tables.operate");
  const canManage = can("tables.manage");
  const live = useLiveQuery(
    async (signal) => {
      const tables = await api<TableOut[]>(loc("/tables"), { signal });
      return { tables, fetchedAt: Date.now() };
    },
    { sseUrl: allowed ? loc("/realtime") : null, fallbackMs: 15_000, enabled: allowed },
  );
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const t = setInterval(() => setNow(Date.now()), 30_000);
    return () => clearInterval(t);
  }, []);
  const action = useAction();
  const [pending, setPending] = useState<Pending>(null);
  const [reason, setReason] = useState("");
  const [announce, setAnnounce] = useState("");

  const tables = useMemo(
    () => [...(live.data?.tables ?? [])].sort((a, b) => a.label.localeCompare(b.label, undefined, { numeric: true })),
    [live.data],
  );
  const counts = useMemo(() => {
    const c: Record<string, number> = {};
    for (const t of tables) c[t.status] = (c[t.status] ?? 0) + 1;
    return c;
  }, [tables]);
  const assistance = tables.filter((t) => t.assistance_requested).length;

  async function act(table: TableOut, key: string, path: string, body?: unknown, label?: string) {
    const res = await action.run(`${key}-${table.id}`, () =>
      api<TableOut>(loc(`/tables/${table.id}${path}`), { method: "POST", body }),
    );
    if (res) {
      live.setData((d) => (d ? { ...d, tables: d.tables.map((t) => (t.id === res.id ? res : t)) } : d));
      setAnnounce(`Table ${res.label}: ${label ?? tableStatus(res.status).label}`);
      setPending(null);
      setReason("");
    }
    void live.refresh();
    return res;
  }

  if (!allowed) {
    return (
      <>
        <PageHeader title="Floor" />
        <Alert tone="warning">You don&apos;t have permission to operate tables.</Alert>
      </>
    );
  }

  const elapsedSinceFetch = Math.max(0, Math.floor((now - (live.data?.fetchedAt ?? now)) / 60000));

  return (
    <div className="flex flex-col gap-4">
      <PageHeader title="Floor" subtitle="Live table status" actions={<LiveDot connected={live.connected} />} />
      <div className="flex flex-wrap gap-2" aria-label="Table counts by status">
        {assistance > 0 && <Badge tone="danger">Needs assistance: {assistance}</Badge>}
        {STATUS_ORDER.filter((s) => counts[s]).map((s) => (
          <StatusBadge key={s} meta={{ ...tableStatus(s), label: `${tableStatus(s).label}: ${counts[s]}` }} />
        ))}
      </div>
      <p className="sr-only" aria-live="polite">
        {announce}
      </p>
      {action.error && !pending && <Alert>{action.error}</Alert>}
      {live.error != null && <Alert>{staffError(live.error)}</Alert>}
      {live.loading && !live.data ? (
        <div className="flex justify-center p-10">
          <Spinner />
        </div>
      ) : tables.length === 0 ? (
        <EmptyState title="No tables yet">{canManage ? "Create tables under Tables & QR." : "Ask a manager to create tables."}</EmptyState>
      ) : (
        <ul className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4">
          {tables.map((t) => {
            const meta = tableStatus(t.status);
            const minutes = t.minutes_in_status + elapsedSinceFetch;
            const open = t.current_session?.status === "OPEN";
            const b = (k: string) => action.busy === `${k}-${t.id}`;
            return (
              <li key={t.id}>
                <Card className={clsx("flex h-full flex-col gap-3 border-l-4 p-4", STRIPE[meta.tone], t.assistance_requested && "ring-2 ring-red-300")}>
                  <div className="flex items-start justify-between gap-2">
                    <div>
                      <h2 className="text-lg font-semibold">Table {t.label}</h2>
                      <p className="text-xs text-ink-500">Seats {t.capacity}</p>
                    </div>
                    <div className="flex flex-col items-end gap-1">
                      <StatusBadge meta={meta} />
                      <span className="text-xs text-ink-500">{minutes} min in status</span>
                    </div>
                  </div>
                  {t.assistance_requested && (
                    <Badge tone="danger" className="self-start">
                      Assistance: {ASSISTANCE_REASON_LABEL[t.assistance_reason ?? ""] ?? t.assistance_reason ?? "requested"}
                    </Badge>
                  )}
                  {t.current_session && open && (
                    <p className="text-xs text-ink-500">
                      Session open · {t.current_session.device_count} device{t.current_session.device_count === 1 ? "" : "s"}
                    </p>
                  )}
                  {t.status === "OUT_OF_SERVICE" && t.out_of_service_reason && (
                    <p className="text-xs text-ink-500">Reason: {t.out_of_service_reason}</p>
                  )}
                  <div className="mt-auto flex flex-wrap gap-2">
                    {t.assistance_requested && (
                      <Button size="sm" variant="secondary" loading={b("assist")} onClick={() => void act(t, "assist", "/assistance/clear", undefined, "assistance cleared")}>
                        Clear assistance
                      </Button>
                    )}
                    {OCCUPIED.has(t.status) && (
                      <Button size="sm" variant={t.status === "PAID_AWAITING_CLEARANCE" ? "primary" : "secondary"} onClick={() => setPending({ kind: "vacate", table: t })}>
                        Vacate
                      </Button>
                    )}
                    {t.status === "VACATED" && (
                      <Button size="sm" loading={b("cstart")} onClick={() => void act(t, "cstart", "/cleaning/start")}>
                        Start cleaning
                      </Button>
                    )}
                    {(t.status === "VACATED" || t.status === "CLEANING") && (
                      <Button size="sm" variant={t.status === "CLEANING" ? "primary" : "secondary"} loading={b("cdone")} onClick={() => void act(t, "cdone", "/cleaning/complete")}>
                        Cleaning done
                      </Button>
                    )}
                    {open && OCCUPIED.has(t.status) && (
                      <Button size="sm" variant="ghost" onClick={() => setPending({ kind: "close", table: t })}>
                        Close session
                      </Button>
                    )}
                    {canManage && t.status !== "OUT_OF_SERVICE" && !open && (
                      <Button size="sm" variant="ghost" onClick={() => setPending({ kind: "oos", table: t })}>
                        Out of service
                      </Button>
                    )}
                    {canManage && t.status === "OUT_OF_SERVICE" && (
                      <Button size="sm" variant="secondary" loading={b("rts")} onClick={() => void act(t, "rts", "/return-to-service")}>
                        Return to service
                      </Button>
                    )}
                  </div>
                </Card>
              </li>
            );
          })}
        </ul>
      )}

      <ConfirmDialog
        open={pending?.kind === "vacate"}
        title={`Vacate table ${pending?.table.label ?? ""}?`}
        confirmLabel="Vacate table"
        tone={pending?.table.status === "PAID_AWAITING_CLEARANCE" ? "primary" : "danger"}
        busy={!!pending && action.busy === `vacate-${pending.table.id}`}
        error={action.error}
        onCancel={() => {
          setPending(null);
          action.setError(null);
        }}
        onConfirm={() => pending && void act(pending.table, "vacate", "/vacate", {}, "vacated")}
      >
        <p>This closes the guests&apos; table session. Guests will no longer be able to order or view their bill from this QR session.</p>
        {pending && pending.table.status !== "PAID_AWAITING_CLEARANCE" && (
          <Alert tone="warning">This table has not finished paying. Only vacate if the guests have left or settled another way.</Alert>
        )}
      </ConfirmDialog>

      <ConfirmDialog
        open={pending?.kind === "close"}
        title={`Close session at table ${pending?.table.label ?? ""}?`}
        confirmLabel="Close session"
        tone="danger"
        busy={!!pending && action.busy === `close-${pending.table.id}`}
        error={action.error}
        onCancel={() => {
          setPending(null);
          setReason("");
          action.setError(null);
        }}
        onConfirm={() => {
          if (!pending || !reason.trim()) {
            action.setError("A reason is required.");
            return;
          }
          void act(pending.table, "close", "/session/close", { reason: reason.trim() }, "session closed");
        }}
      >
        <p>Force-closes the session and marks the table vacated. Use for abandoned sessions.</p>
        <Field label="Reason (required)">
          {(id) => <Input id={id} value={reason} maxLength={200} onChange={(e) => setReason(e.target.value)} />}
        </Field>
      </ConfirmDialog>

      <ConfirmDialog
        open={pending?.kind === "oos"}
        title={`Take table ${pending?.table.label ?? ""} out of service?`}
        confirmLabel="Out of service"
        busy={!!pending && action.busy === `oos-${pending.table.id}`}
        error={action.error}
        onCancel={() => {
          setPending(null);
          setReason("");
          action.setError(null);
        }}
        onConfirm={() => pending && void act(pending.table, "oos", "/out-of-service", reason.trim() ? { reason: reason.trim() } : {})}
      >
        <p>Guests cannot open a session on this table until it is returned to service.</p>
        <Field label="Reason (optional)">
          {(id) => <Input id={id} value={reason} maxLength={200} onChange={(e) => setReason(e.target.value)} />}
        </Field>
      </ConfirmDialog>
    </div>
  );
}
