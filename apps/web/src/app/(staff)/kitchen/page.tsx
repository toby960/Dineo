"use client";

import clsx from "clsx";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Alert, Badge, Button, Card, EmptyState, LiveDot, PageHeader, Segmented, Spinner, StatusBadge } from "@/components/ui";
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

function urgency(minutes: number): { label: string; tone: "success" | "warning" | "danger"; card: string } {
  if (minutes >= URGENCY_LATE_MIN) return { label: "Late", tone: "danger", card: "border-red-400 ring-2 ring-red-200" };
  if (minutes >= URGENCY_WARN_MIN) return { label: "Getting late", tone: "warning", card: "border-amber-400 ring-1 ring-amber-200" };
  return { label: "On time", tone: "success", card: "border-ink-300/70" };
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
      const snap = await api<TicketSnapshot>(loc(`/kitchen/tickets?${q}`), { signal });
      return { ...snap, clockOffset: new Date(snap.server_time).getTime() - Date.now() };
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

  return (
    <div className="flex flex-col gap-4">
      <PageHeader
        title="Kitchen display"
        subtitle={<span>{location.name}</span>}
        actions={<LiveDot connected={live.connected} />}
      />
      <div className="flex flex-wrap items-center gap-3">
        <Segmented
          label="Station"
          size="lg"
          value={stationId}
          onChange={setStationId}
          options={[{ value: "all", label: "All stations" }, ...stationList.map((s) => ({ value: s.id, label: s.name }))]}
        />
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
        <span className="text-sm text-ink-500">
          {tickets.length} ticket{tickets.length === 1 ? "" : "s"}
        </span>
      </div>
      <p aria-live="polite" className="sr-only">
        {announcement}
      </p>
      {action.error && <Alert>{action.error}</Alert>}
      {live.error != null && <Alert>{staffError(live.error)} — retrying automatically.</Alert>}
      {live.loading && !live.data ? (
        <div className="flex justify-center p-10">
          <Spinner />
        </div>
      ) : tickets.length === 0 ? (
        <EmptyState title={view === "active" ? "No active tickets" : "No recent tickets"}>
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

  return (
    <Card className={clsx("flex h-full flex-col border-2", isActive && t.status !== "READY" ? u.card : "border-ink-300/70", t.status === "READY" && "border-emerald-400")}>
      <div className="flex items-start justify-between gap-2 border-b border-ink-100 px-4 py-3">
        <div>
          <h2 className="text-lg font-semibold">
            #{t.order_number}
            {t.table_label && <span className="ml-2 font-normal text-ink-700">Table {t.table_label}</span>}
          </h2>
          <p className="text-xs text-ink-500">
            {stationLabel && <span>{stationLabel} · </span>}
            Queued {formatTime(t.queued_at, timeZone)}
          </p>
        </div>
        <div className="flex flex-col items-end gap-1">
          <Badge tone={t.status === "READY" ? "success" : t.status === "IN_PROGRESS" ? "brand" : "neutral"}>{statusLabel}</Badge>
          {isActive && t.status !== "READY" && (
            <Badge tone={u.tone}>
              {minutes} min · {u.label}
            </Badge>
          )}
          {isActive && t.status === "READY" && <Badge tone="success">Ready · {minutes} min</Badge>}
        </div>
      </div>
      <ul className="flex flex-1 flex-col divide-y divide-ink-100">
        {t.items.map((i) => (
          <TicketLine key={i.id} item={i} active={isActive} busy={busy} onAct={onAct} />
        ))}
      </ul>
      <div className="flex flex-wrap gap-2 border-t border-ink-100 p-3">
        {isActive ? (
          <>
            {anyQueued && (
              <Button size="lg" variant="secondary" className="flex-1" loading={busy === `t-start-${t.id}`} onClick={() => onAct(`t-start-${t.id}`, `/kitchen/tickets/${t.id}/start`)}>
                Start all
              </Button>
            )}
            {!allReady && (
              <Button size="lg" className="flex-1" loading={busy === `t-ready-${t.id}`} onClick={() => onAct(`t-ready-${t.id}`, `/kitchen/tickets/${t.id}/ready`)}>
                All ready
              </Button>
            )}
            {t.status === "READY" && (
              <Button size="lg" className="flex-1 bg-emerald-700 hover:bg-emerald-800" loading={busy === `t-bump-${t.id}`} onClick={() => onAct(`t-bump-${t.id}`, `/kitchen/tickets/${t.id}/bump`)}>
                Bump
              </Button>
            )}
          </>
        ) : t.status === "BUMPED" ? (
          <Button size="lg" variant="secondary" className="flex-1" loading={busy === `t-recall-${t.id}`} onClick={() => onAct(`t-recall-${t.id}`, `/kitchen/tickets/${t.id}/recall`)}>
            Recall
          </Button>
        ) : (
          <p className="text-sm text-ink-500">{statusLabel}</p>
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
    <li className={clsx("flex flex-col gap-2 px-4 py-3", isVoid && "opacity-60")}>
      <div className="flex items-start justify-between gap-2">
        <p className={clsx("text-base font-medium", isVoid && "line-through")}>
          <span className="mr-1 font-bold">{i.quantity}×</span>
          {i.name}
        </p>
        <StatusBadge meta={meta} />
      </div>
      {i.modifiers.length > 0 && (
        <ul className="ml-6 list-disc text-sm text-ink-700">
          {i.modifiers.map((m, idx) => (
            <li key={idx}>{m}</li>
          ))}
        </ul>
      )}
      {i.special_instructions && (
        <p className="rounded-md border border-amber-300 bg-amber-50 px-2 py-1 text-sm font-medium text-amber-900">
          <span className="font-semibold">Note: </span>
          {i.special_instructions}
        </p>
      )}
      {active && !isVoid && i.status !== "READY" && (
        <div className="flex gap-2">
          {i.status === "QUEUED" && (
            <Button size="lg" variant="secondary" className="flex-1" loading={busy === `i-start-${i.id}`} onClick={() => onAct(`i-start-${i.id}`, `/kitchen/ticket-items/${i.id}/start`)}>
              Start
            </Button>
          )}
          <Button size="lg" variant="secondary" className="flex-1 border-emerald-400 text-emerald-800" loading={busy === `i-ready-${i.id}`} onClick={() => onAct(`i-ready-${i.id}`, `/kitchen/ticket-items/${i.id}/ready`)}>
            Ready
          </Button>
        </div>
      )}
    </li>
  );
}
