"use client";

import clsx from "clsx";
import { createContext, useCallback, useContext, useEffect, useMemo, useState } from "react";
import { Icon, type IconName, LogoMark } from "@/components/ui/icons";
import { api, ApiError } from "@/lib/api/client";
import type { CustomerMenuOut, CustomerSessionOut, SessionOpenedOut } from "@/lib/api/types";
import type { Cart } from "@/lib/customer/cart";
import { sessionOpenError } from "@/lib/customer/errors";
import { deviceKey } from "@/lib/customer/device";
import { forgetSession, loadCart, loadSessionRef, saveCart, saveSessionRef, type SessionRef, wasPaid } from "@/lib/customer/storage";

export const ORDERABLE_TABLE_STATUSES = new Set(["SESSION_OPEN", "ORDERING", "ACTIVE_DINING"]);
export const CUSTOMER_SSE = "/api/v1/customer/realtime";

type Phase =
  | { kind: "opening" }
  | { kind: "ready"; ref: SessionRef }
  | { kind: "error"; title: string; message: string }
  | { kind: "ended"; paid: boolean };

function startNewVisit(token: string) {
  const stored = loadSessionRef(token);
  if (stored) forgetSession(stored.table_session_id);
}

interface CustomerState {
  token: string;
  base: string;
  session: SessionRef;
  info: CustomerSessionOut | null;
  refreshInfo: () => Promise<void>;
  orderingOpen: boolean;
  menu: CustomerMenuOut | null;
  menuError: unknown;
  refreshMenu: () => Promise<void>;
  cart: Cart;
  updateCart: (fn: (c: Cart) => Cart) => void;
  endSession: () => void;
}

const Ctx = createContext<CustomerState | null>(null);

/** Concurrent opens for the same table share one request (React StrictMode runs effects twice
 * in development; a double tap on "Try again" must not register this phone twice). */
const inflight = new Map<string, Promise<SessionRef>>();

function openSession(token: string): Promise<SessionRef> {
  let p = inflight.get(token);
  if (!p) {
    p = openSessionOnce(token).finally(() => inflight.delete(token));
    inflight.set(token, p);
  }
  return p;
}

async function openSessionOnce(token: string): Promise<SessionRef> {
  const stored = loadSessionRef(token);
  if (stored) {
    // Re-use this device's session (e.g. after returning from the payment page) when it is
    // still open; otherwise scan again (opens or joins per table policy).
    try {
      const s = await api<CustomerSessionOut>("/api/v1/customer/session", { auth: "customer" });
      if (s.table_session_id === stored.table_session_id && s.status === "OPEN") return stored;
    } catch (e) {
      if (!(e instanceof ApiError) || e.status !== 401) throw e;
    }
    // A phone whose visit is paid and over must not silently open or join the table's next
    // visit (e.g. the page is reloaded later): show the thank-you screen. "Start a new visit"
    // forgets the paid flag and retries, so the guest opts in explicitly.
    if (wasPaid(stored.table_session_id)) throw new SessionEnded(true);
  }
  const r = await api<SessionOpenedOut>(`/api/v1/tables/qr/${encodeURIComponent(token)}/sessions`, {
    method: "POST",
    auth: "customer",
    headers: { "X-Device-Key": deviceKey() },
  });
  if (stored && stored.table_session_id !== r.table_session_id) forgetSession(stored.table_session_id);
  const ref: SessionRef = {
    table_session_id: r.table_session_id,
    table_label: r.table_label,
    location_name: r.location_name,
    location_id: r.location_id,
  };
  saveSessionRef(token, ref);
  return ref;
}

class SessionEnded extends Error {
  constructor(public paid: boolean) {
    super("session ended");
  }
}

export function CustomerProvider({ token, children }: { token: string; children: React.ReactNode }) {
  const [phase, setPhase] = useState<Phase>({ kind: "opening" });
  const [attempt, setAttempt] = useState(0);
  const [info, setInfo] = useState<CustomerSessionOut | null>(null);
  const [menu, setMenu] = useState<CustomerMenuOut | null>(null);
  const [menuError, setMenuError] = useState<unknown>(null);
  const [cart, setCart] = useState<Cart>({ lines: [] });

  useEffect(() => {
    let cancelled = false;
    openSession(token)
      .then((ref) => {
        if (cancelled) return;
        setCart(loadCart(ref.table_session_id));
        setPhase({ kind: "ready", ref });
      })
      .catch((e: unknown) => {
        if (cancelled) return;
        if (e instanceof SessionEnded) setPhase({ kind: "ended", paid: e.paid });
        else setPhase({ kind: "error", ...sessionOpenError(e) });
      });
    return () => {
      cancelled = true;
    };
  }, [token, attempt]);

  const ready = phase.kind === "ready";

  const handleAuthError = useCallback(
    (e: unknown) => {
      if (e instanceof ApiError && e.status === 401 && phase.kind === "ready") {
        setPhase({ kind: "ended", paid: wasPaid(phase.ref.table_session_id) });
      }
    },
    [phase],
  );

  const refreshInfo = useCallback(async () => {
    try {
      setInfo(await api<CustomerSessionOut>("/api/v1/customer/session", { auth: "customer" }));
    } catch (e) {
      handleAuthError(e);
    }
  }, [handleAuthError]);

  const refreshMenu = useCallback(async () => {
    try {
      setMenu(await api<CustomerMenuOut>("/api/v1/customer/menu", { auth: "customer" }));
      setMenuError(null);
    } catch (e) {
      setMenuError(e);
      handleAuthError(e);
    }
  }, [handleAuthError]);

  useEffect(() => {
    if (!ready) return;
    const first = setTimeout(() => {
      void refreshInfo();
      void refreshMenu();
    }, 0);
    // Availability (86) and table status change while guests browse; refresh gently.
    const t1 = setInterval(() => void refreshInfo(), 15000);
    const t2 = setInterval(() => void refreshMenu(), 60000);
    return () => {
      clearTimeout(first);
      clearInterval(t1);
      clearInterval(t2);
    };
  }, [ready, refreshInfo, refreshMenu]);

  const sessionId = phase.kind === "ready" ? phase.ref.table_session_id : null;
  const updateCart = useCallback(
    (fn: (c: Cart) => Cart) => {
      setCart((c) => {
        const next = fn(c);
        if (sessionId) saveCart(sessionId, next);
        return next;
      });
    },
    [sessionId],
  );

  const value = useMemo<CustomerState | null>(() => {
    if (phase.kind !== "ready") return null;
    return {
      token,
      base: `/t/${token}`,
      session: phase.ref,
      info,
      refreshInfo,
      orderingOpen: info ? ORDERABLE_TABLE_STATUSES.has(info.table_status) : true,
      menu,
      menuError,
      refreshMenu,
      cart,
      updateCart,
      endSession: () => setPhase({ kind: "ended", paid: wasPaid(phase.ref.table_session_id) }),
    };
  }, [phase, token, info, refreshInfo, menu, menuError, refreshMenu, cart, updateCart]);

  if (phase.kind === "opening") {
    return (
      <CenterMessage title="Finding your table…" icon="pin" tone="loading">
        <span className="sr-only" role="status">
          Loading
        </span>
      </CenterMessage>
    );
  }
  if (phase.kind === "error") {
    return (
      <CenterMessage title={phase.title} icon="qr" tone="warning">
        <p>{phase.message}</p>
        <button
          type="button"
          onClick={() => {
            setPhase({ kind: "opening" });
            setAttempt((a) => a + 1);
          }}
          className="mt-6 inline-flex h-11 items-center gap-2 rounded-xl bg-white px-5 text-sm font-semibold text-ink-900 shadow-xs ring-1 ring-inset ring-ink-300 transition hover:bg-ink-50"
        >
          Try again
        </button>
      </CenterMessage>
    );
  }
  if (phase.kind === "ended") {
    return phase.paid ? (
      <CenterMessage title="Thank you for dining with us!" icon="check" tone="success">
        <p>Your bill is paid and your visit is complete. We hope to see you again soon.</p>
        <button
          type="button"
          onClick={() => {
            startNewVisit(token);
            setPhase({ kind: "opening" });
            setAttempt((a) => a + 1);
          }}
          className="mt-6 inline-flex h-11 items-center gap-2 rounded-xl bg-white px-5 text-sm font-semibold text-ink-900 shadow-xs ring-1 ring-inset ring-ink-300 transition hover:bg-ink-50"
        >
          Start a new visit
        </button>
      </CenterMessage>
    ) : (
      <CenterMessage title="Your table session has ended" icon="clock">
        <p>Scan the QR code on your table to start again, or ask a member of staff for help.</p>
      </CenterMessage>
    );
  }
  return <Ctx.Provider value={value}>{children}</Ctx.Provider>;
}

export function CenterMessage({
  title,
  children,
  icon = "utensils",
  tone = "neutral",
}: {
  title: string;
  children?: React.ReactNode;
  icon?: IconName;
  tone?: "neutral" | "success" | "warning" | "loading";
}) {
  const ring = {
    neutral: "bg-white text-ink-700 ring-ink-200",
    success: "bg-emerald-50 text-emerald-700 ring-emerald-200",
    warning: "bg-amber-50 text-amber-700 ring-amber-200",
    loading: "bg-brand-50 text-brand-700 ring-brand-200",
  }[tone];
  return (
    <main className="relative flex min-h-dvh flex-col items-center justify-center overflow-hidden bg-ink-50 bg-[radial-gradient(600px_320px_at_50%_0%,rgb(217_98_44/0.12),transparent_70%)] p-6 text-center">
      <div className="flex max-w-sm animate-fade-up flex-col items-center">
        <span className="relative mb-6 inline-flex">
          {tone === "loading" && (
            <span aria-hidden="true" className="absolute inset-0 animate-ping rounded-full bg-brand-200 opacity-50" />
          )}
          <span className={clsx("relative inline-flex h-16 w-16 items-center justify-center rounded-full shadow-card ring-1", ring)}>
            <Icon name={icon} className="h-7 w-7" />
          </span>
        </span>
        <h1 className="font-display text-[1.7rem] font-semibold leading-tight tracking-[-0.01em] text-ink-900" aria-live="polite">
          {title}
        </h1>
        <div className="mt-3 text-[15px] leading-relaxed text-ink-600">{children}</div>
        <p className="mt-10 inline-flex items-center gap-2 text-xs font-medium text-ink-500">
          <LogoMark className="h-5 w-5 rounded-md" />
          Powered by SmartServe
        </p>
      </div>
    </main>
  );
}

export function useCustomer(): CustomerState {
  const v = useContext(Ctx);
  if (!v) throw new Error("useCustomer must be used inside CustomerProvider");
  return v;
}
