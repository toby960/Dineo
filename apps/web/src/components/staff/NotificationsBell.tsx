"use client";

import clsx from "clsx";
import { useState } from "react";
import { Alert, Button, EmptyState, Icon, Modal, Spinner } from "@/components/ui";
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
        className="relative inline-flex h-9 w-9 items-center justify-center rounded-xl text-ink-300 transition-colors hover:bg-white/10 hover:text-white"
      >
        <Icon name="bell" className="h-[18px] w-[18px]" />
        {unread > 0 && (
          <span className="absolute -right-1 -top-1 min-w-[18px] rounded-full bg-brand-600 px-1 text-center text-[10px] font-bold leading-[18px] text-white ring-2 ring-ink-950">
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
          <EmptyState title="No notifications" icon="bell">You&apos;re all caught up.</EmptyState>
        ) : (
          <ul className="-mx-2 flex flex-col gap-1">
            {items.map((n) => (
              <li
                key={n.id}
                className={clsx("flex items-start gap-3 rounded-2xl px-3 py-3", n.read ? "" : "bg-brand-50/60 font-medium")}
              >
                <span
                  aria-hidden="true"
                  className={clsx(
                    "mt-0.5 inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-xl ring-1",
                    n.read ? "bg-ink-50 text-ink-400 ring-ink-200" : "bg-white text-brand-600 ring-brand-200",
                  )}
                >
                  <Icon name="bell" className="h-4 w-4" />
                </span>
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
