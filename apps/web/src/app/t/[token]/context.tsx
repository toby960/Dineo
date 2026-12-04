"use client";

import { createContext, useCallback, useContext, useEffect, useMemo, useState } from "react";
import { api, ApiError } from "@/lib/api/client";
import type { CustomerMenuOut, CustomerSessionOut, SessionOpenedOut } from "@/lib/api/types";
import type { Cart } from "@/lib/customer/cart";
import { sessionOpenError } from "@/lib/customer/errors";
import { loadCart, loadSessionRef, saveCart, saveSessionRef, type SessionRef, wasPaid } from "@/lib/customer/storage";

export const ORDERABLE_TABLE_STATUSES = new Set(["SESSION_OPEN", "ORDERING", "ACTIVE_DINING"]);
export const CUSTOMER_SSE = "/api/v1/customer/realtime";

type Phase =
  | { kind: "opening" }
  | { kind: "ready"; ref: SessionRef }
  | { kind: "error"; title: string; message: string }
  | { kind: "ended"; paid: boolean };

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

async function openSession(token: string): Promise<SessionRef> {
  const stored = loadSessionRef(token);
  if (stored) {
    // Re-use this device's session (e.g. after returning from the payment page) when it is
    // still open; otherwise scan again (opens or joins per table policy).
    try {
      const s = await api<CustomerSessionOut>("/api/v1/customer/session", { auth: "customer" });
      if (s.table_session_id === stored.table_session_id && s.status === "OPEN") return stored;
    } catch (e) {
      if (!(e instanceof ApiError) || e.status !== 401) throw e;
      if (wasPaid(stored.table_session_id)) throw new SessionEnded(true);
    }
  }
  const r = await api<SessionOpenedOut>(`/api/v1/tables/qr/${encodeURIComponent(token)}/sessions`, {
    method: "POST",
    auth: "customer",
  });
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
      <CenterMessage title="Finding your table…">
        <span className="sr-only" role="status">
          Loading
        </span>
      </CenterMessage>
    );
  }
  if (phase.kind === "error") {
    return (
      <CenterMessage title={phase.title}>
        <p>{phase.message}</p>
        <button
          type="button"
          onClick={() => {
            setPhase({ kind: "opening" });
            setAttempt((a) => a + 1);
          }}
          className="mt-4 rounded-lg border border-ink-300 bg-white px-4 py-2 text-sm font-medium hover:bg-ink-100"
        >
          Try again
        </button>
      </CenterMessage>
    );
  }
  if (phase.kind === "ended") {
    return phase.paid ? (
      <CenterMessage title="Thank you for dining with us!">
        <p>Your bill is paid and your visit is complete. We hope to see you again soon.</p>
      </CenterMessage>
    ) : (
      <CenterMessage title="Your table session has ended">
        <p>Scan the QR code on your table to start again, or ask a member of staff for help.</p>
      </CenterMessage>
    );
  }
  return <Ctx.Provider value={value}>{children}</Ctx.Provider>;
}

export function CenterMessage({ title, children }: { title: string; children?: React.ReactNode }) {
  return (
    <main className="mx-auto flex min-h-dvh max-w-md flex-col items-center justify-center gap-2 p-6 text-center">
      <h1 className="text-xl font-semibold text-ink-900" aria-live="polite">
        {title}
      </h1>
      <div className="text-sm text-ink-700">{children}</div>
    </main>
  );
}

export function useCustomer(): CustomerState {
  const v = useContext(Ctx);
  if (!v) throw new Error("useCustomer must be used inside CustomerProvider");
  return v;
}
