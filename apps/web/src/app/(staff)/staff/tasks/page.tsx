"use client";

import clsx from "clsx";
import { useCallback, useEffect, useState } from "react";
import {
  Alert,
  Badge,
  Button,
  Card,
  EmptyState,
  Icon,
  type IconName,
  LiveDot,
  PageHeader,
  Segmented,
  Skeleton,
  StatusBadge,
} from "@/components/ui";
import { api, ApiError } from "@/lib/api/client";
import type { TaskList, TaskOut } from "@/lib/api/types";
import { staffError } from "@/lib/errors";
import { useLiveQuery } from "@/lib/live";
import { TASK_KIND_LABEL, taskStatus } from "@/lib/status";
import { useStaff } from "@/lib/staff/context";
import { minutesSince } from "@/lib/time";

type Filter = "open" | "mine" | "all";
const DONE = new Set(["COMPLETED", "CANCELLED"]);

const KIND: Record<string, { icon: IconName; tile: string }> = {
  SERVE_ORDER: {
    icon: "utensils",
    tile: "bg-brand-50 text-brand-700 ring-brand-100",
  },
  ASSIST_TABLE: { icon: "hand", tile: "bg-red-50 text-red-700 ring-red-100" },
  CLEAR_TABLE: {
    icon: "receipt",
    tile: "bg-amber-50 text-amber-700 ring-amber-100",
  },
  CLEAN_TABLE: { icon: "broom", tile: "bg-sky-50 text-sky-700 ring-sky-100" },
  OTHER: { icon: "tasks", tile: "bg-ink-100 text-ink-600 ring-ink-200" },
};

const STATE_ACCENT: Record<string, string> = {
  OPEN: "bg-amber-400",
  ACKNOWLEDGED: "bg-sky-500",
  IN_PROGRESS: "bg-brand-500",
  COMPLETED: "bg-emerald-500",
  CANCELLED: "bg-ink-300",
};

export default function TasksPage() {
  const { loc, can, me } = useStaff();
  const allowed = can("tasks.operate");
  const [filter, setFilter] = useState<Filter>("open");
  const fetcher = useCallback((signal: AbortSignal) => api<TaskList>(loc(`/tasks?status=${filter}`), { signal }), [loc, filter]);
  const live = useLiveQuery(fetcher, {
    sseUrl: allowed ? loc("/realtime") : null,
    fallbackMs: 15_000,
    enabled: allowed,
  });
  const { refresh } = live;
  useEffect(() => {
    if (allowed) void refresh();
  }, [allowed, filter, refresh]);

  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState("");
  const [, setTick] = useState(0);
  useEffect(() => {
    const t = setInterval(() => setTick((n) => n + 1), 30_000);
    return () => clearInterval(t);
  }, []);

  async function act(task: TaskOut, verb: "claim" | "start" | "complete" | "release") {
    const key = `${verb}-${task.id}`;
    if (busy) return;
    setBusy(key);
    setError(null);
    try {
      const res = await api<TaskOut>(loc(`/tasks/${task.id}/${verb}`), {
        method: "POST",
      });
      live.setData((d) => (d ? { ...d, tasks: d.tasks.map((t) => (t.id === res.id ? res : t)) } : d));
      setNotice(`${res.title}: ${taskStatus(res.status).label}`);
    } catch (e) {
      if (e instanceof ApiError && e.code === "TASK_ASSIGNED_TO_OTHER") {
        setError("Someone else has already claimed this task. The list has been refreshed.");
      } else if (e instanceof ApiError && e.code === "TASK_CLOSED") {
        setError("This task is already closed. The list has been refreshed.");
      } else {
        setError(staffError(e));
      }
    } finally {
      setBusy(null);
      void refresh();
    }
  }

  if (!allowed) {
    return (
      <>
        <PageHeader title="Tasks" />
        <Alert tone="warning">You don&apos;t have permission to work on tasks.</Alert>
      </>
    );
  }

  const tasks = [...(live.data?.tasks ?? [])].sort((a, b) => a.created_at.localeCompare(b.created_at));

  return (
    <div className="flex flex-col gap-5">
      <PageHeader
        eyebrow="Service"
        title="Tasks"
        subtitle="Serve, assist, clear and clean"
        actions={<LiveDot connected={live.connected} />}
      />
      <div>
        <Segmented
          label="Show tasks"
          value={filter}
          onChange={setFilter}
          options={[
            { value: "open", label: "Open" },
            { value: "mine", label: "Mine" },
            { value: "all", label: "All" },
          ]}
        />
      </div>
      <p className="sr-only" aria-live="polite">
        {notice}
      </p>
      {error && <Alert>{error}</Alert>}
      {live.error != null && <Alert>{staffError(live.error)}</Alert>}
      {live.loading && !live.data ? (
        <ul aria-hidden="true" className="grid grid-cols-1 gap-4 md:grid-cols-2 xl:grid-cols-3">
          {[0, 1, 2].map((i) => (
            <li key={i} className="flex gap-3 rounded-2xl border border-ink-200 bg-white p-4 shadow-card">
              <Skeleton className="h-11 w-11 shrink-0 rounded-xl" />
              <div className="flex-1">
                <Skeleton className="h-3 w-20" />
                <Skeleton className="mt-2 h-5 w-40" />
                <Skeleton className="mt-5 h-10 w-full rounded-xl" />
              </div>
            </li>
          ))}
        </ul>
      ) : tasks.length === 0 ? (
        <EmptyState title={filter === "mine" ? "You have no tasks" : "No tasks"} icon="tasks">
          Tasks are created automatically when food is ready, guests ask for help, or tables need clearing.
        </EmptyState>
      ) : (
        <ul className="grid grid-cols-1 gap-4 md:grid-cols-2 xl:grid-cols-3">
          {tasks.map((t) => {
            const mine = t.assigned_to === me.user_id;
            const closed = DONE.has(t.status);
            const age = minutesSince(t.created_at);
            const kind = KIND[t.kind] ?? KIND.OTHER;
            const meta = taskStatus(t.status);
            const urgent = !closed && age >= 10;
            return (
              <li key={t.id} className="min-w-0">
                <Card
                  className={clsx(
                    "relative flex h-full flex-col overflow-hidden transition-[box-shadow,transform] duration-200 hover:-translate-y-0.5 hover:shadow-lift",
                    mine && !closed && "border-brand-300 ring-1 ring-brand-200",
                    closed && "bg-ink-50",
                  )}
                >
                  <span aria-hidden="true" className={clsx("absolute inset-y-0 left-0 w-1", STATE_ACCENT[t.status] ?? "bg-ink-300")} />
                  <div className="flex flex-1 flex-col gap-3 p-4 pl-5">
                    <div className="flex items-start gap-3">
                      <span
                        className={clsx("relative inline-flex h-11 w-11 shrink-0 items-center justify-center rounded-xl ring-1", kind.tile)}
                      >
                        <Icon name={kind.icon} />
                        {t.status === "IN_PROGRESS" && (
                          <span
                            aria-hidden="true"
                            className="absolute -right-0.5 -top-0.5 h-3 w-3 animate-pulse-ring rounded-full border-2 border-white bg-brand-500 text-brand-400"
                          />
                        )}
                      </span>
                      <div className="min-w-0 flex-1">
                        <div className="flex items-start justify-between gap-2">
                          <p className="pt-0.5 text-xs font-semibold uppercase tracking-wider text-ink-500">
                            {TASK_KIND_LABEL[t.kind] ?? t.kind}
                          </p>
                          <StatusBadge meta={meta} className="shrink-0 whitespace-nowrap" />
                        </div>
                        <h2 className="mt-0.5 font-semibold leading-snug tracking-[-0.01em] text-ink-900">{t.title}</h2>
                      </div>
                    </div>
                    <div className="flex flex-wrap items-center gap-x-3 gap-y-1.5 text-sm text-ink-700">
                      {t.table_label && (
                        <Badge tone="brand" className="text-[13px]">
                          Table {t.table_label}
                        </Badge>
                      )}
                      <span
                        className={clsx(
                          "tabular inline-flex items-center gap-1 text-xs font-medium",
                          urgent ? "text-red-700" : "text-ink-500",
                        )}
                      >
                        <Icon name="clock" className="h-3.5 w-3.5" />
                        {age} min ago
                      </span>
                      <span
                        className={clsx("inline-flex items-center gap-1 text-xs", mine ? "font-semibold text-brand-700" : "text-ink-500")}
                      >
                        <Icon name="user" className="h-3.5 w-3.5" />
                        {t.assigned_to ? (mine ? "Assigned to you" : "Assigned to a colleague") : "Unassigned"}
                      </span>
                    </div>
                    {t.notes && (
                      <p className="rounded-lg bg-ink-50 px-3 py-2 text-sm text-ink-700 ring-1 ring-inset ring-ink-100">{t.notes}</p>
                    )}
                  </div>
                  {!closed && (
                    <div className="flex flex-wrap items-center gap-2 border-t border-ink-100 bg-ink-50/60 px-4 py-3 pl-5">
                      {t.status === "OPEN" && !t.assigned_to && (
                        <Button
                          size="lg"
                          variant="secondary"
                          className="min-w-24 flex-1"
                          loading={busy === `claim-${t.id}`}
                          onClick={() => void act(t, "claim")}
                        >
                          <Icon name="hand" className="h-4 w-4" />
                          Claim
                        </Button>
                      )}
                      {(t.status === "OPEN" || t.status === "ACKNOWLEDGED") && (!t.assigned_to || mine) && (
                        <Button
                          size="lg"
                          variant={t.status === "ACKNOWLEDGED" ? "primary" : "secondary"}
                          className="min-w-24 flex-1"
                          loading={busy === `start-${t.id}`}
                          onClick={() => void act(t, "start")}
                        >
                          <Icon name="play" className="h-4 w-4" />
                          Start
                        </Button>
                      )}
                      {(t.status === "ACKNOWLEDGED" || t.status === "IN_PROGRESS" || t.status === "OPEN") &&
                        (mine || !t.assigned_to || can("tasks.manage")) && (
                        <Button
                          size="lg"
                          variant={t.status === "IN_PROGRESS" ? "primary" : "secondary"}
                          className="min-w-24 flex-1"
                          loading={busy === `complete-${t.id}`}
                          onClick={() => void act(t, "complete")}
                        >
                          <Icon name="check" className="h-4 w-4" strokeWidth={2} />
                          Complete
                        </Button>
                      )}
                      {mine && (
                        <Button size="lg" variant="ghost" loading={busy === `release-${t.id}`} onClick={() => void act(t, "release")}>
                          Release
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
    </div>
  );
}
