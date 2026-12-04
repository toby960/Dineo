"use client";

import clsx from "clsx";
import { useState } from "react";
import { Alert, Button, EmptyState, Modal, Spinner } from "@/components/ui";
import { api } from "@/lib/api/client";
import type { NotificationPage, StaffNotificationOut } from "@/lib/api/types";
import { staffError } from "@/lib/errors";
import { useLiveQuery } from "@/lib/live";
import { useStaff } from "@/lib/staff/context";
import { formatTime } from "@/lib/time";

export function NotificationsBell() {
  const { can } = useStaff();
  if (!can("notifications.read")) return null;
  return <Bell />;
}

function Bell() {
  const { loc } = useStaff();
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const live = useLiveQuery(
    async (signal) => {
      // The list is ordered unread-first; the badge uses the true unread total, not just the loaded page.
      const [page, unreadPage] = await Promise.all([
        api<NotificationPage>(loc("/notifications?limit=20"), { signal }),
        api<NotificationPage>(loc("/notifications?unread_only=true&limit=1"), { signal }),
      ]);
      return { ...page, unreadTotal: unreadPage.total };
    },
    { sseUrl: loc("/realtime"), fallbackMs: 30_000 },
  );
  const items = live.data?.items ?? [];
  const unread = live.data?.unreadTotal ?? items.filter((n) => !n.read).length;
  // The visible badge text must be part of the accessible name (WCAG 2.5.3).
  const badge = unread > 9 ? "9+" : String(unread);

  async function markOne(ids: string[]) {
    const results = await Promise.allSettled(
      ids.map((id) => api<StaffNotificationOut>(loc(`/notifications/${id}/read`), { method: "POST" }).then(() => id)),
    );
    const failed = results.find((r) => r.status === "rejected");
    if (failed) throw (failed as PromiseRejectedResult).reason;
  }

  /** Marks every unread notification, page by page (there is no bulk endpoint). */
  async function markAll() {
    if (busy) return;
    setBusy(true);
    setError(null);
    try {
      for (let round = 0; round < 20; round++) {
        const page = await api<NotificationPage>(loc("/notifications?unread_only=true&limit=50"));
        const ids = page.items.filter((n) => !n.read).map((n) => n.id);
        if (ids.length === 0) break;
        await markOne(ids);
      }
    } catch (e) {
      setError(staffError(e));
    } finally {
      setBusy(false);
      void live.refresh();
    }
  }

  async function markRead(ids: string[]) {
    if (busy || ids.length === 0) return;
    setBusy(true);
    setError(null);
    try {
      // No bulk endpoint yet: mark in parallel (at most 20 loaded) rather than one by one.
      const results = await Promise.allSettled(
        ids.map((id) => api<StaffNotificationOut>(loc(`/notifications/${id}/read`), { method: "POST" }).then(() => id)),
      );
      const done = new Set(results.flatMap((r) => (r.status === "fulfilled" ? [r.value] : [])));
      live.setData((d) => (d ? { ...d, items: d.items.map((n) => (done.has(n.id) ? { ...n, read: true } : n)) } : d));
      const failed = results.find((r) => r.status === "rejected");
      if (failed) throw (failed as PromiseRejectedResult).reason;
    } catch (e) {
      setError(staffError(e));
    } finally {
      setBusy(false);
      void live.refresh();
    }
  }

  return (
    <>
      <button
        type="button"
        onClick={() => setOpen(true)}
        aria-label={`Notifications, ${badge} unread`}
        className="relative rounded-md px-2 py-1.5 text-ink-700 hover:bg-ink-100"
      >
        <svg aria-hidden="true" viewBox="0 0 24 24" className="h-5 w-5" fill="none" stroke="currentColor" strokeWidth={2}>
          <path d="M18 8a6 6 0 10-12 0c0 7-3 9-3 9h18s-3-2-3-9M13.7 21a2 2 0 01-3.4 0" strokeLinecap="round" strokeLinejoin="round" />
        </svg>
        {unread > 0 && (
          <span className="absolute -right-0.5 -top-0.5 min-w-5 rounded-full bg-red-600 px-1 text-center text-xs font-semibold leading-5 text-white">
            {badge}
          </span>
        )}
      </button>
      <span className="sr-only" aria-live="polite">
        {unread > 0 ? `${unread} unread notifications` : ""}
      </span>
      <Modal
        open={open}
        onClose={() => setOpen(false)}
        title="Notifications"
        footer={
          <Button variant="secondary" size="sm" disabled={unread === 0} loading={busy} onClick={() => void markAll()}>
            Mark all read
          </Button>
        }
      >
        {error && <Alert>{error}</Alert>}
        {live.loading && !live.data ? (
          <div className="flex justify-center p-6">
            <Spinner />
          </div>
        ) : items.length === 0 ? (
          <EmptyState title="No notifications" />
        ) : (
          <ul className="flex flex-col divide-y divide-ink-100">
            {items.map((n) => (
              <li key={n.id} className={clsx("flex items-start gap-3 py-3", !n.read && "font-medium")}>
                <span
                  aria-hidden="true"
                  className={clsx("mt-1.5 h-2 w-2 shrink-0 rounded-full", n.read ? "bg-transparent" : "bg-brand-600")}
                />
                <div className="flex-1">
                  <p className="text-sm text-ink-900">
                    {!n.read && <span className="sr-only">Unread: </span>}
                    {n.title}
                  </p>
                  {n.body && <p className="text-sm font-normal text-ink-700">{n.body}</p>}
                  <p className="text-xs font-normal text-ink-500">{formatTime(n.created_at)}</p>
                </div>
                {!n.read && (
                  <Button size="sm" variant="ghost" disabled={busy} onClick={() => void markRead([n.id])}>
                    Mark read
                  </Button>
                )}
              </li>
            ))}
          </ul>
        )}
      </Modal>
    </>
  );
}
