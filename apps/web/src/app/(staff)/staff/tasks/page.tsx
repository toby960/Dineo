"use client";

import { useCallback, useEffect, useState } from "react";
import { Alert, Badge, Button, Card, EmptyState, LiveDot, PageHeader, Segmented, Spinner, StatusBadge } from "@/components/ui";
import { api, ApiError } from "@/lib/api/client";
import type { TaskList, TaskOut } from "@/lib/api/types";
import { staffError } from "@/lib/errors";
import { useLiveQuery } from "@/lib/live";
import { TASK_KIND_LABEL, taskStatus } from "@/lib/status";
import { useStaff } from "@/lib/staff/context";
import { minutesSince } from "@/lib/time";

type Filter = "open" | "mine" | "all";
const DONE = new Set(["COMPLETED", "CANCELLED"]);

export default function TasksPage() {
  const { loc, can, me } = useStaff();
  const allowed = can("tasks.operate");
  const [filter, setFilter] = useState<Filter>("open");
  const fetcher = useCallback(
    (signal: AbortSignal) => api<TaskList>(loc(`/tasks?status=${filter}`), { signal }),
    [loc, filter],
  );
  const live = useLiveQuery(fetcher, { sseUrl: allowed ? loc("/realtime") : null, fallbackMs: 15_000, enabled: allowed });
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
      const res = await api<TaskOut>(loc(`/tasks/${task.id}/${verb}`), { method: "POST" });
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
    <div className="flex flex-col gap-4">
      <PageHeader title="Tasks" subtitle="Serve, assist, clear and clean" actions={<LiveDot connected={live.connected} />} />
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
      <p className="sr-only" aria-live="polite">
        {notice}
      </p>
      {error && <Alert>{error}</Alert>}
      {live.error != null && <Alert>{staffError(live.error)}</Alert>}
      {live.loading && !live.data ? (
        <div className="flex justify-center p-10">
          <Spinner />
        </div>
      ) : tasks.length === 0 ? (
        <EmptyState title={filter === "mine" ? "You have no tasks" : "No tasks"}>
          Tasks are created automatically when food is ready, guests ask for help, or tables need clearing.
        </EmptyState>
      ) : (
        <ul className="grid grid-cols-1 gap-3 md:grid-cols-2 xl:grid-cols-3">
          {tasks.map((t) => {
            const mine = t.assigned_to === me.user_id;
            const closed = DONE.has(t.status);
            const age = minutesSince(t.created_at);
            return (
              <li key={t.id}>
                <Card className="flex h-full flex-col gap-2 p-4">
                  <div className="flex items-start justify-between gap-2">
                    <div>
                      <p className="text-xs font-medium uppercase tracking-wide text-ink-500">{TASK_KIND_LABEL[t.kind] ?? t.kind}</p>
                      <h2 className="font-semibold">{t.title}</h2>
                    </div>
                    <StatusBadge meta={taskStatus(t.status)} />
                  </div>
                  <div className="flex flex-wrap gap-2 text-sm text-ink-700">
                    {t.table_label && <Badge tone="brand">Table {t.table_label}</Badge>}
                    <span>{age} min ago</span>
                    <span>· {t.assigned_to ? (mine ? "Assigned to you" : "Assigned to a colleague") : "Unassigned"}</span>
                  </div>
                  {t.notes && <p className="text-sm text-ink-700">{t.notes}</p>}
                  {!closed && (
                    <div className="mt-auto flex flex-wrap gap-2 pt-1">
                      {t.status === "OPEN" && !t.assigned_to && (
                        <Button size="lg" variant="secondary" loading={busy === `claim-${t.id}`} onClick={() => void act(t, "claim")}>
                          Claim
                        </Button>
                      )}
                      {(t.status === "OPEN" || t.status === "ACKNOWLEDGED") && (!t.assigned_to || mine) && (
                        <Button size="lg" variant="secondary" loading={busy === `start-${t.id}`} onClick={() => void act(t, "start")}>
                          Start
                        </Button>
                      )}
                      {(t.status === "ACKNOWLEDGED" || t.status === "IN_PROGRESS") && (mine || can("tasks.manage")) && (
                        <Button size="lg" loading={busy === `complete-${t.id}`} onClick={() => void act(t, "complete")}>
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
