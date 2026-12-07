"use client";

import clsx from "clsx";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Alert, Button, Card, EmptyState, Icon, LiveDot, PageHeader, Segmented, Skeleton, StatusBadge } from "@/components/ui";
import { api } from "@/lib/api/client";
import type { StationList, TicketItemOut, TicketOut, TicketSnapshot } from "@/lib/api/types";
import { staffError } from "@/lib/errors";
import { kitchenHintFilter, useLiveQuery } from "@/lib/live";
import { itemStatus, humanize } from "@/lib/status";
import { useStaff } from "@/lib/staff/context";
import { formatTime } from "@/lib/time";
import { useAction } from "@/lib/useAction";

/** Urgency thresholds in minutes since the ticket was queued. */
const URGENCY_WARN_MIN = 8;
const URGENCY_LATE_MIN = 15;
const TICK_MS = 15_000;

type View = "active" | "recent";

function urgency(minutes: number): {
  label: string;
  tone: "success" | "warning" | "danger";
  card: string;
  chip: string;
} {
  if (minutes >= URGENCY_LATE_MIN)
    return {
      label: "Late",
      tone: "danger",
      card: "border-red-300 ring-2 ring-red-200",
      chip: "bg-white text-red-700",
    };
  if (minutes >= URGENCY_WARN_MIN)
    return {
      label: "Getting late",
      tone: "warning",
      card: "border-amber-300 ring-2 ring-amber-100",
      chip: "bg-amber-300 text-ink-950",
    };
  return {
    label: "On time",
    tone: "success",
    card: "border-ink-200",
    chip: "bg-emerald-100 text-emerald-900",
  };
}

const TICKET_STATUS: Record<string, string> = {
  QUEUED: "New",
  IN_PROGRESS: "In progress",
  READY: "Ready",
  BUMPED: "Bumped",
  VOID: "Void",
  PENDING_ACCEPTANCE: "Awaiting acceptance",
};

function useNow(ms: number) {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const t = setInterval(() => setNow(Date.now()), ms);
    return () => clearInterval(t);
  }, [ms]);
  return now;
}

export default function KitchenPage() {
  const { loc, can, location } = useStaff();
  const allowed = can("kitchen.operate");
  const [stationId, setStationId] = useState<string>("all");
  const [view, setView] = useState<View>("active");

  const stations = useLiveQuery((signal) => api<StationList>(loc("/kitchen/stations"), { signal }), {
    enabled: allowed,
    fallbackMs: 120_000,
  });

  const fetcher = useCallback(
    async (signal: AbortSignal) => {
      const q = new URLSearchParams({ view });
      if (stationId !== "all") q.set("station_id", stationId);
      const snap = await api<TicketSnapshot>(loc(`/kitchen/tickets?${q}`), {
        signal,
      });
      return {
        ...snap,
        clockOffset: new Date(snap.server_time).getTime() - Date.now(),
      };
    },
    [loc, view, stationId],
  );
  const hintFilter = useMemo(() => kitchenHintFilter(stationId), [stationId]);
  // Every event in the location is hinted (~40/s at peak): keep only ticket-relevant ones and
  // coalesce them so a busy kitchen does not refetch the snapshot for each hint (LT-7).
  const live = useLiveQuery(fetcher, {
    sseUrl: allowed ? loc("/realtime") : null,
    fallbackMs: 10_000,
    enabled: allowed,
    filter: hintFilter,
    debounceMs: 400,
  });
  const { refresh } = live;

  // Refetch when filter/view changes (the hook's fetcher ref updates every render).
  useEffect(() => {
    if (allowed) void refresh();
  }, [allowed, view, stationId, refresh]);

  const now = useNow(TICK_MS);
  const serverNow = now + (live.data?.clockOffset ?? 0);
  const action = useAction();

  const tickets = useMemo(() => {
    const list = [...(live.data?.tickets ?? [])];
    if (view === "active") list.sort((a, b) => ts(a.queued_at) - ts(b.queued_at));
    else list.sort((a, b) => ts(b.bumped_at ?? b.voided_at) - ts(a.bumped_at ?? a.voided_at));
    return list;
  }, [live.data, view]);

  // Announce newly arrived tickets.
  const seen = useRef<Set<string> | null>(null);
  const [announcement, setAnnouncement] = useState("");
  useEffect(() => {
    if (!live.data || view !== "active") return;
    const ids = new Set(live.data.tickets.map((t) => t.id));
    if (seen.current) {
      const fresh = [...ids].filter((id) => !seen.current!.has(id)).length;
      if (fresh > 0) setAnnouncement(`${fresh} new ticket${fresh === 1 ? "" : "s"}`);
    }
    seen.current = ids;
  }, [live.data, view]);
  useEffect(() => {
    seen.current = null;
  }, [stationId, view]);

  async function act(key: string, path: string) {
    const res = await action.run(key, () => api<TicketOut>(loc(path), { method: "POST" }));
    if (res) {
      live.setData((d) => (d ? { ...d, tickets: d.tickets.map((t) => (t.id === res.id ? res : t)) } : d));
    }
    void refresh();
  }

  if (!allowed) {
    return (
      <>
        <PageHeader title="Kitchen" />
        <Alert tone="warning">You don&apos;t have permission to use the kitchen display.</Alert>
      </>
    );
  }

  const stationList = (stations.data?.stations ?? []).filter((s) => s.is_active);
  const stationName = (id: string) => stationList.find((s) => s.id === id)?.name ?? "Station";
  const lateCount = tickets.filter(
    (t) => t.status !== "READY" && Math.floor((serverNow - ts(t.queued_at)) / 60000) >= URGENCY_LATE_MIN,
  ).length;

  return (
    <div className="flex flex-col gap-4">
      <PageHeader
        eyebrow="Kitchen"
        title="Kitchen display"
        subtitle={<span>{location.name}</span>}
        actions={<LiveDot connected={live.connected} />}
      />
      <div className="flex flex-col gap-3 rounded-2xl border border-ink-200 bg-white/80 p-2 shadow-xs sm:flex-row sm:flex-wrap sm:items-center">
        <div className="scroll-rail -m-1 min-w-0 overflow-x-auto p-1">
          <div className="w-max">
            <Segmented
              label="Station"
              size="lg"
              value={stationId}
              onChange={setStationId}
              options={[{ value: "all", label: "All stations" }, ...stationList.map((s) => ({ value: s.id, label: s.name }))]}
            />
          </div>
        </div>
        <div>
          <Segmented
            label="View"
            size="lg"
            value={view}
            onChange={setView}
            options={[
              { value: "active", label: "Active" },
              { value: "recent", label: "Recent" },
            ]}
          />
        </div>
        <div className="flex flex-wrap items-center gap-2 px-1 sm:ml-auto">
          <span className="tabular inline-flex items-center gap-1.5 rounded-lg bg-ink-900 px-3 py-1.5 text-sm font-semibold text-white">
            <Icon name="receipt" className="h-4 w-4" />
            {tickets.length} ticket{tickets.length === 1 ? "" : "s"}
          </span>
          {view === "active" && lateCount > 0 && (
            <span className="tabular inline-flex items-center gap-1.5 rounded-lg bg-red-700 px-3 py-1.5 text-sm font-semibold text-white">
              <Icon name="flame" className="h-4 w-4" />
              {lateCount} late
            </span>
          )}
        </div>
      </div>
      <p aria-live="polite" className="sr-only">
        {announcement}
      </p>
      {action.error && <Alert>{action.error}</Alert>}
      {live.error != null && <Alert>{staffError(live.error)} — retrying automatically.</Alert>}
      {live.loading && !live.data ? (
        <ul aria-hidden="true" className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-3 2xl:grid-cols-4">
          {[0, 1, 2].map((i) => (
            <li key={i} className="overflow-hidden rounded-2xl border border-ink-200 bg-white shadow-card">
              <div className="h-20 bg-ink-900" />
              <div className="p-4">
                <Skeleton className="h-5 w-40" />
                <Skeleton className="mt-4 h-12 w-full rounded-xl" />
              </div>
            </li>
          ))}
        </ul>
      ) : tickets.length === 0 ? (
        <EmptyState title={view === "active" ? "No active tickets" : "No recent tickets"} icon="kitchen">
          {view === "active" ? "New orders appear here automatically." : "Bumped tickets from the last 12 hours appear here."}
        </EmptyState>
      ) : (
        <ul className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-3 2xl:grid-cols-4">
          {tickets.map((t) => (
            <li key={t.id}>
              <TicketCard
                ticket={t}
                view={view}
                serverNow={serverNow}
                stationLabel={stationId === "all" ? stationName(t.station_id) : null}
                timeZone={undefined}
                busy={action.busy}
                onAct={act}
              />
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

function ts(iso: string | null | undefined): number {
  return iso ? new Date(iso).getTime() : 0;
}

function TicketCard({
  ticket: t,
  view,
  serverNow,
  stationLabel,
  timeZone,
  busy,
  onAct,
}: {
  ticket: TicketOut;
  view: View;
  serverNow: number;
  stationLabel: string | null;
  timeZone?: string;
  busy: string | null;
  onAct: (key: string, path: string) => void;
}) {
  const minutes = Math.max(0, Math.floor((serverNow - ts(t.queued_at)) / 60000));
  const u = urgency(minutes);
  const isActive = view === "active";
  const live = t.items.filter((i) => i.status !== "VOID");
  const allReady = live.length > 0 && live.every((i) => i.status === "READY");
  const anyQueued = live.some((i) => i.status === "QUEUED");
  const statusLabel = TICKET_STATUS[t.status] ?? humanize(t.status);

  const ready = t.status === "READY";
  const late = isActive && !ready && u.tone === "danger";
  const band = !isActive ? "bg-ink-800" : ready ? "bg-emerald-800" : late ? "bg-red-700" : "bg-ink-900";
  const onDark = band === "bg-ink-900" || band === "bg-ink-800";

  return (
    <Card
      className={clsx(
        "flex h-full flex-col overflow-hidden",
        isActive && !ready ? u.card : "border-ink-200",
        ready && isActive && "border-emerald-300 ring-2 ring-emerald-100",
      )}
    >
      <div className={clsx("flex flex-col gap-2.5 px-4 pb-3 pt-3.5 text-white", band)}>
        <div className="flex items-start justify-between gap-3">
          <h2 className="tabular min-w-0 text-2xl font-bold leading-tight tracking-[-0.02em] text-white [overflow-wrap:break-word]">
            #{t.order_number}{" "}
            {t.table_label && (
              <span
                className={clsx("inline-block max-w-full text-lg font-semibold tracking-normal", onDark ? "text-gold-300" : "text-ink-100")}
              >
                Table {t.table_label}
              </span>
            )}
          </h2>
          <span className="mt-1 inline-flex shrink-0 items-center gap-1.5 whitespace-nowrap rounded-full bg-white/10 px-2.5 py-0.5 text-xs font-semibold text-white ring-1 ring-inset ring-white/25">
            <span
              aria-hidden="true"
              className={clsx(
                "h-1.5 w-1.5 rounded-full",
                ready ? "bg-emerald-300" : t.status === "IN_PROGRESS" ? "bg-brand-300" : "bg-white",
              )}
            />
            {statusLabel}
          </span>
        </div>
        <div className="flex flex-wrap items-center gap-x-3 gap-y-2">
          {isActive && !ready && (
            <span
              className={clsx(
                "tabular inline-flex shrink-0 items-center gap-1.5 whitespace-nowrap rounded-lg px-2.5 py-1 text-sm font-bold",
                u.chip,
              )}
            >
              <Icon name="timer" className="h-4 w-4" strokeWidth={2} />
              {minutes} min · {u.label}
            </span>
          )}
          {isActive && ready && (
            <span className="tabular inline-flex shrink-0 items-center gap-1.5 whitespace-nowrap rounded-lg bg-emerald-100 px-2.5 py-1 text-sm font-bold text-emerald-900">
              <Icon name="check" className="h-4 w-4" strokeWidth={2.5} />
              Ready · {minutes} min
            </span>
          )}
          <p className={clsx("flex min-w-0 flex-wrap items-center gap-x-1.5 text-sm", onDark ? "text-ink-300" : "text-ink-100")}>
            {stationLabel && (
              <>
                <span className="inline-flex items-center gap-1 font-semibold uppercase tracking-wider">
                  <Icon name="flame" className="h-3.5 w-3.5" />
                  {stationLabel}
                </span>
                <span aria-hidden="true">·</span>
              </>
            )}
            <span className="tabular whitespace-nowrap">Queued {formatTime(t.queued_at, timeZone)}</span>
          </p>
        </div>
      </div>
      <ul className="flex flex-1 flex-col divide-y divide-ink-100">
        {t.items.map((i) => (
          <TicketLine key={i.id} item={i} active={isActive} busy={busy} onAct={onAct} />
        ))}
      </ul>
      <div className="flex flex-wrap gap-2 border-t border-ink-200 bg-ink-50 p-3">
        {isActive ? (
          <>
            {anyQueued && (
              <Button
                size="lg"
                variant="secondary"
                className="min-w-[8rem] flex-1 whitespace-nowrap"
                loading={busy === `t-start-${t.id}`}
                onClick={() => onAct(`t-start-${t.id}`, `/kitchen/tickets/${t.id}/start`)}
              >
                <Icon name="play" className="h-4 w-4" />
                Start all
              </Button>
            )}
            {!allReady && (
              <Button
                size="lg"
                className="min-w-[8rem] flex-1 whitespace-nowrap"
                loading={busy === `t-ready-${t.id}`}
                onClick={() => onAct(`t-ready-${t.id}`, `/kitchen/tickets/${t.id}/ready`)}
              >
                <Icon name="check" className="h-4 w-4" strokeWidth={2.25} />
                All ready
              </Button>
            )}
            {ready && (
              <Button
                size="lg"
                className="min-w-[8rem] flex-1 whitespace-nowrap from-emerald-700! to-emerald-800! hover:from-emerald-800! hover:to-emerald-900! hover:shadow-none!"
                loading={busy === `t-bump-${t.id}`}
                onClick={() => onAct(`t-bump-${t.id}`, `/kitchen/tickets/${t.id}/bump`)}
              >
                <Icon name="arrowRight" className="h-4 w-4" strokeWidth={2.25} />
                Bump
              </Button>
            )}
          </>
        ) : t.status === "BUMPED" ? (
          <Button
            size="lg"
            variant="secondary"
            className="flex-1"
            loading={busy === `t-recall-${t.id}`}
            onClick={() => onAct(`t-recall-${t.id}`, `/kitchen/tickets/${t.id}/recall`)}
          >
            <Icon name="refresh" className="h-4 w-4" />
            Recall
          </Button>
        ) : (
          <p className="px-1 py-2 text-sm text-ink-500">{statusLabel}</p>
        )}
      </div>
    </Card>
  );
}

function TicketLine({
  item: i,
  active,
  busy,
  onAct,
}: {
  item: TicketItemOut;
  active: boolean;
  busy: string | null;
  onAct: (key: string, path: string) => void;
}) {
  const meta = itemStatus(i.status);
  const isVoid = i.status === "VOID";
  return (
    <li className={clsx("flex flex-col gap-2.5 px-4 py-3.5", i.status === "READY" && "bg-emerald-50/60")}>
      <div className="flex items-start gap-3">
        <span
          className={clsx(
            "tabular inline-flex h-9 min-w-9 shrink-0 items-center justify-center rounded-lg px-1.5 text-lg font-bold",
            isVoid ? "bg-ink-100 text-ink-500 line-through" : "bg-ink-900 text-white",
          )}
        >
          {i.quantity}×
        </span>
        <p
          className={clsx("min-w-0 flex-1 pt-1 text-lg font-semibold leading-snug", isVoid ? "text-ink-500 line-through" : "text-ink-900")}
        >
          {i.name}
        </p>
        <StatusBadge meta={meta} className="mt-1.5 shrink-0 whitespace-nowrap" />
      </div>
      {i.modifiers.length > 0 && (
        <ul className="ml-12 flex flex-wrap gap-1.5">
          {i.modifiers.map((m, idx) => (
            <li key={idx} className="rounded-md bg-ink-100 px-2 py-0.5 text-sm font-medium text-ink-800 ring-1 ring-inset ring-ink-200">
              {m}
            </li>
          ))}
        </ul>
      )}
      {i.special_instructions && (
        <div className="ml-12 flex items-start gap-2 rounded-lg border border-amber-300 bg-amber-50 px-2.5 py-1.5">
          <Icon name="alert" className="mt-0.5 h-4 w-4 text-amber-700" strokeWidth={2} />
          <p className="min-w-0 text-sm font-medium text-amber-900">
            <span className="font-bold">Note: </span>
            {i.special_instructions}
          </p>
        </div>
      )}
      {active && !isVoid && i.status !== "READY" && (
        <div className="flex gap-2">
          {i.status === "QUEUED" && (
            <Button
              size="lg"
              variant="secondary"
              className="flex-1 whitespace-nowrap"
              loading={busy === `i-start-${i.id}`}
              onClick={() => onAct(`i-start-${i.id}`, `/kitchen/ticket-items/${i.id}/start`)}
            >
              <Icon name="play" className="h-4 w-4" />
              Start
            </Button>
          )}
          <Button
            size="lg"
            variant="secondary"
            className="flex-1 whitespace-nowrap bg-emerald-50! text-emerald-800! ring-emerald-300! hover:bg-emerald-100! hover:ring-emerald-400!"
            loading={busy === `i-ready-${i.id}`}
            onClick={() => onAct(`i-ready-${i.id}`, `/kitchen/ticket-items/${i.id}/ready`)}
          >
            <Icon name="check" className="h-4 w-4" strokeWidth={2.25} />
            Ready
          </Button>
        </div>
      )}
    </li>
  );
}
