"use client";

import clsx from "clsx";
import { useEffect, useMemo, useState } from "react";
import {
  Alert,
  Button,
  Card,
  ConfirmDialog,
  EmptyState,
  Field,
  Icon,
  type IconName,
  Input,
  LiveDot,
  PageHeader,
  Skeleton,
  StatusBadge,
} from "@/components/ui";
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

/** Statuses where a long wait usually means guests or staff are being held up. */
const SLOW_WATCH = new Set(["PAYMENT_PENDING", "PAID_AWAITING_CLEARANCE", "VACATED", "CLEANING"]);

const BAR: Record<string, string> = {
  success: "bg-emerald-500",
  info: "bg-sky-500",
  brand: "bg-brand-500",
  warning: "bg-amber-500",
  danger: "bg-red-500",
  neutral: "bg-ink-400",
};

const TILE: Record<string, string> = {
  success: "bg-emerald-50 text-emerald-700 ring-emerald-100",
  info: "bg-sky-50 text-sky-700 ring-sky-100",
  brand: "bg-brand-50 text-brand-700 ring-brand-100",
  warning: "bg-amber-50 text-amber-700 ring-amber-100",
  danger: "bg-red-50 text-red-700 ring-red-100",
  neutral: "bg-ink-100 text-ink-600 ring-ink-200",
};

const STATUS_ICON: Record<string, IconName> = {
  AVAILABLE: "check",
  SESSION_OPEN: "users",
  ORDERING: "menu",
  ACTIVE_DINING: "utensils",
  PAYMENT_PENDING: "card",
  PAID_AWAITING_CLEARANCE: "receipt",
  VACATED: "broom",
  CLEANING: "broom",
  OUT_OF_SERVICE: "lock",
  PAYMENT_EXCEPTION: "alert",
};

type Pending = { kind: "vacate"; table: TableOut } | { kind: "close"; table: TableOut } | { kind: "oos"; table: TableOut } | null;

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
    const res = await action.run(`${key}-${table.id}`, () => api<TableOut>(loc(`/tables/${table.id}${path}`), { method: "POST", body }));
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

  const occupied = tables.filter((t) => OCCUPIED.has(t.status)).length;
  const presentStatuses = STATUS_ORDER.filter((s) => counts[s]);

  return (
    <div className="flex flex-col gap-5">
      <PageHeader eyebrow="Service" title="Floor" subtitle="Live table status" actions={<LiveDot connected={live.connected} />} />
      {tables.length > 0 && (
        <Card className="flex animate-fade-up flex-col gap-4 p-4 sm:p-5 lg:flex-row lg:items-center lg:gap-6">
          <div className="flex shrink-0 items-center gap-4 lg:w-64 lg:border-r lg:border-ink-100 lg:pr-6">
            <span className="inline-flex h-11 w-11 items-center justify-center rounded-2xl bg-brand-50 text-brand-700 ring-1 ring-brand-100">
              <Icon name="floor" />
            </span>
            <div className="min-w-0 flex-1">
              <p className="text-xs font-semibold uppercase tracking-wider text-ink-500">Occupancy</p>
              <p className="tabular text-2xl font-semibold tracking-[-0.02em] text-ink-900">
                {occupied}
                <span className="text-base font-medium text-ink-500"> / {tables.length} tables</span>
              </p>
              <div aria-hidden="true" className="mt-2 flex h-1.5 w-full overflow-hidden rounded-full bg-ink-100">
                {presentStatuses.map((s) => (
                  <span key={s} className={BAR[tableStatus(s).tone]} style={{ width: `${(counts[s] / tables.length) * 100}%` }} />
                ))}
              </div>
            </div>
          </div>
          <div className="flex flex-wrap gap-2" aria-label="Table counts by status">
            {assistance > 0 && (
              <span className="inline-flex items-center gap-2 rounded-xl bg-red-50 px-3 py-1.5 text-sm font-semibold text-red-800 ring-1 ring-inset ring-red-200">
                <span aria-hidden="true" className="h-2 w-2 animate-pulse-ring rounded-full bg-red-500 text-red-400" />
                Needs assistance: <span className="tabular rounded-md bg-red-600 px-1.5 text-xs leading-5 text-white">{assistance}</span>
              </span>
            )}
            {presentStatuses.map((s) => {
              const m = tableStatus(s);
              return (
                <span
                  key={s}
                  className="inline-flex items-center gap-2 rounded-xl bg-white px-3 py-1.5 text-sm font-medium text-ink-700 ring-1 ring-inset ring-ink-200"
                >
                  <span aria-hidden="true" className={clsx("h-2 w-2 shrink-0 rounded-full", BAR[m.tone])} />
                  {m.label}:{" "}
                  <span className="tabular rounded-md bg-ink-100 px-1.5 text-xs font-semibold leading-5 text-ink-900">{counts[s]}</span>
                </span>
              );
            })}
          </div>
        </Card>
      )}
      <p className="sr-only" aria-live="polite">
        {announce}
      </p>
      {action.error && !pending && <Alert>{action.error}</Alert>}
      {live.error != null && <Alert>{staffError(live.error)}</Alert>}
      {live.loading && !live.data ? (
        <ul aria-hidden="true" className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-3 2xl:grid-cols-4">
          {[0, 1, 2, 3, 4, 5].map((i) => (
            <li key={i} className="rounded-2xl border border-ink-200 bg-white p-4 shadow-card">
              <Skeleton className="h-5 w-24" />
              <Skeleton className="mt-2 h-3 w-14" />
              <Skeleton className="mt-5 h-6 w-28 rounded-full" />
              <Skeleton className="mt-6 h-9 w-full rounded-xl" />
            </li>
          ))}
        </ul>
      ) : tables.length === 0 ? (
        <EmptyState title="No tables yet" icon="floor">
          {canManage ? "Create tables under Tables & QR." : "Ask a manager to create tables."}
        </EmptyState>
      ) : (
        <ul className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-3 2xl:grid-cols-4">
          {tables.map((t) => {
            const meta = tableStatus(t.status);
            const minutes = t.minutes_in_status + elapsedSinceFetch;
            const open = t.current_session?.status === "OPEN";
            const b = (k: string) => action.busy === `${k}-${t.id}`;
            const waiting = minutes >= 15 && SLOW_WATCH.has(t.status);
            const help = t.assistance_requested;
            const showVacate = OCCUPIED.has(t.status);
            const showClose = open && OCCUPIED.has(t.status);
            const showOos = canManage && t.status !== "OUT_OF_SERVICE" && !open;
            return (
              <li key={t.id} className="min-w-0">
                <Card
                  className={clsx(
                    "relative flex h-full flex-col overflow-hidden transition-[box-shadow,transform] duration-200 hover:-translate-y-0.5 hover:shadow-lift",
                    help && "border-red-300 ring-2 ring-red-200",
                  )}
                >
                  <span aria-hidden="true" className={clsx("absolute inset-x-0 top-0 h-1", help ? "bg-red-500" : BAR[meta.tone])} />
                  <div className="flex flex-1 flex-col gap-3 p-4 pt-5">
                    <div className="flex items-start gap-3">
                      <span
                        className={clsx("inline-flex h-10 w-10 shrink-0 items-center justify-center rounded-xl ring-1", TILE[meta.tone])}
                      >
                        <Icon name={STATUS_ICON[t.status] ?? "floor"} className="h-[18px] w-[18px]" />
                      </span>
                      <div className="min-w-0 flex-1">
                        <h2 className="text-lg font-semibold leading-snug tracking-[-0.01em] text-ink-900 [overflow-wrap:anywhere]">
                          Table {t.label}
                        </h2>
                        <p className="flex items-center gap-1 text-xs text-ink-500">
                          <Icon name="users" className="h-3.5 w-3.5" />
                          Seats {t.capacity}
                        </p>
                      </div>
                    </div>
                    <div className="flex flex-wrap items-center justify-between gap-x-3 gap-y-1.5">
                      <StatusBadge meta={meta} />
                      <span
                        className={clsx(
                          "tabular inline-flex items-center gap-1 text-xs font-medium",
                          waiting ? "text-amber-800" : "text-ink-500",
                        )}
                      >
                        <Icon name="clock" className="h-3.5 w-3.5" />
                        {minutes} min in status
                      </span>
                    </div>
                    {help && (
                      <div className="flex items-center gap-2.5 rounded-xl bg-red-50 px-3 py-2 ring-1 ring-inset ring-red-200">
                        <span
                          aria-hidden="true"
                          className="relative inline-flex h-7 w-7 shrink-0 items-center justify-center rounded-full bg-red-600 text-white"
                        >
                          <span className="absolute inset-0 animate-pulse-ring rounded-full text-red-400" />
                          <Icon name="hand" className="h-4 w-4" strokeWidth={2} />
                        </span>
                        <p className="text-sm font-semibold text-red-800">
                          Assistance: {ASSISTANCE_REASON_LABEL[t.assistance_reason ?? ""] ?? t.assistance_reason ?? "requested"}
                        </p>
                      </div>
                    )}
                    {t.current_session && open && (
                      <p className="flex items-center gap-1.5 text-xs text-ink-500">
                        <span aria-hidden="true" className="h-1.5 w-1.5 rounded-full bg-emerald-500" />
                        Session open · {t.current_session.device_count} device{t.current_session.device_count === 1 ? "" : "s"}
                      </p>
                    )}
                    {t.status === "OUT_OF_SERVICE" && t.out_of_service_reason && (
                      <p className="rounded-lg bg-ink-50 px-2.5 py-1.5 text-xs text-ink-600">Reason: {t.out_of_service_reason}</p>
                    )}
                  </div>
                  <div className="flex flex-wrap items-center gap-2 border-t border-ink-100 bg-ink-50/60 px-4 py-3">
                    {help && (
                      <Button
                        size="sm"
                        loading={b("assist")}
                        onClick={() => void act(t, "assist", "/assistance/clear", undefined, "assistance cleared")}
                      >
                        <Icon name="check" className="h-4 w-4" strokeWidth={2} />
                        Clear assistance
                      </Button>
                    )}
                    {t.status === "VACATED" && (
                      <Button size="sm" loading={b("cstart")} onClick={() => void act(t, "cstart", "/cleaning/start")}>
                        <Icon name="broom" className="h-4 w-4" />
                        Start cleaning
                      </Button>
                    )}
                    {(t.status === "VACATED" || t.status === "CLEANING") && (
                      <Button
                        size="sm"
                        variant={t.status === "CLEANING" ? "primary" : "secondary"}
                        loading={b("cdone")}
                        onClick={() => void act(t, "cdone", "/cleaning/complete")}
                      >
                        <Icon name="check" className="h-4 w-4" strokeWidth={2} />
                        Cleaning done
                      </Button>
                    )}
                    {showVacate && (
                      <Button
                        size="sm"
                        variant={t.status === "PAID_AWAITING_CLEARANCE" ? "primary" : "secondary"}
                        onClick={() => setPending({ kind: "vacate", table: t })}
                      >
                        <Icon name="logout" className="h-4 w-4" />
                        Vacate
                      </Button>
                    )}
                    {canManage && t.status === "OUT_OF_SERVICE" && (
                      <Button size="sm" variant="secondary" loading={b("rts")} onClick={() => void act(t, "rts", "/return-to-service")}>
                        <Icon name="refresh" className="h-4 w-4" />
                        Return to service
                      </Button>
                    )}
                    {(showClose || showOos) && (
                      <div className="ml-auto flex flex-wrap gap-1">
                        {showClose && (
                          <Button size="sm" variant="ghost" className="px-2.5" onClick={() => setPending({ kind: "close", table: t })}>
                            Close session
                          </Button>
                        )}
                        {showOos && (
                          <Button size="sm" variant="ghost" className="px-2.5" onClick={() => setPending({ kind: "oos", table: t })}>
                            Out of service
                          </Button>
                        )}
                      </div>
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
