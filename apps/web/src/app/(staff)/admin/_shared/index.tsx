"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { Alert, Spinner } from "@/components/ui";
import { isForbidden, staffError } from "@/lib/errors";
import { minorExponent } from "@/lib/money";

/**
 * Loads data on mount and whenever `deps` change or reload() is called.
 * State is only set after the await (no synchronous setState in effects).
 */
export function useLoad<T>(fn: (signal: AbortSignal) => Promise<T>, deps: unknown[] = []) {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [loading, setLoading] = useState(true);
  const [tick, setTick] = useState(0);
  const fnRef = useRef(fn);
  useEffect(() => {
    fnRef.current = fn;
  });
  useEffect(() => {
    const ctrl = new AbortController();
    (async () => {
      try {
        const res = await fnRef.current(ctrl.signal);
        if (!ctrl.signal.aborted) {
          setData(res);
          setError(null);
        }
      } catch (e) {
        if (!ctrl.signal.aborted && (e as Error).name !== "AbortError") setError(e);
      } finally {
        if (!ctrl.signal.aborted) setLoading(false);
      }
    })();
    return () => ctrl.abort();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [tick, ...deps]);
  const reload = useCallback(() => setTick((t) => t + 1), []);
  return { data, error, loading, reload, setData };
}

export function LoadState({ loading, error }: { loading: boolean; error: unknown }) {
  if (error) {
    return (
      <Alert tone={isForbidden(error) ? "warning" : "danger"}>
        {isForbidden(error) ? "You don't have permission to view this page." : staffError(error)}
      </Alert>
    );
  }
  if (loading) {
    return (
      <div className="flex items-center gap-2 p-6 text-sm text-ink-500">
        <Spinner className="h-4 w-4" /> Loading…
      </div>
    );
  }
  return null;
}

/** Minor units → editable decimal string ("1295" USD → "12.95"). */
export function minorToInput(minor: number, currency: string): string {
  const exp = minorExponent(currency);
  return exp === 0 ? String(minor) : (minor / 10 ** exp).toFixed(exp);
}

export function Section({ title, actions, children }: { title: string; actions?: React.ReactNode; children: React.ReactNode }) {
  return (
    <section className="mb-6" aria-label={title}>
      <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
        <h2 className="text-base font-semibold text-ink-900">{title}</h2>
        {actions && <div className="flex flex-wrap gap-2">{actions}</div>}
      </div>
      {children}
    </section>
  );
}

export function formatDateTime(iso: string | null | undefined, timeZone?: string): string {
  if (!iso) return "—";
  return new Intl.DateTimeFormat(undefined, { dateStyle: "medium", timeStyle: "short", timeZone }).format(new Date(iso));
}

/** Today's date (YYYY-MM-DD) in a timezone. */
export function todayIn(timeZone?: string): string {
  return new Intl.DateTimeFormat("en-CA", { timeZone, year: "numeric", month: "2-digit", day: "2-digit" }).format(new Date());
}

/** Message for an error details entry of any shape. */
export function detailText(d: unknown): string {
  if (typeof d === "string") return d;
  if (d && typeof d === "object") {
    const o = d as Record<string, unknown>;
    if (typeof o.message === "string") return o.message;
    if (typeof o.msg === "string") return `${Array.isArray(o.loc) ? o.loc.filter((x) => x !== "body").join(".") + ": " : ""}${o.msg}`;
    if (typeof o.problem === "string") return o.problem;
    return Object.entries(o)
      .map(([k, v]) => `${k}: ${typeof v === "object" ? JSON.stringify(v) : String(v)}`)
      .join(", ");
  }
  return String(d);
}
