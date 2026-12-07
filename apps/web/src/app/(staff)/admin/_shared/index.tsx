"use client";

import clsx from "clsx";
import { useCallback, useEffect, useRef, useState } from "react";
import { Alert, Icon, type IconName, Skeleton, Spinner } from "@/components/ui";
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
      <div className="animate-fade-up rounded-2xl border border-ink-200 bg-white p-5 shadow-card">
        <div className="flex items-center gap-2.5 text-sm font-medium text-ink-500">
          <Spinner className="h-4 w-4 text-brand-600" /> Loading…
        </div>
        <div className="mt-5 flex flex-col gap-3">
          <Skeleton className="h-4 w-2/5" />
          <Skeleton className="h-4 w-full" />
          <Skeleton className="h-4 w-4/5" />
        </div>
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

/** Classes that make a ui `Table` sit flush inside a card (no own border, radius or shadow). */
export const FLUSH_TABLE = "rounded-none! border-0! shadow-none!";

/** Tinted square holding an icon (section headers, row leaders, dialog heroes). */
export function IconTile({
  icon,
  tone = "neutral",
  className,
}: {
  icon: IconName;
  tone?: "neutral" | "brand" | "success" | "warning" | "danger" | "info";
  className?: string;
}) {
  const tones = {
    neutral: "bg-ink-100 text-ink-600 ring-ink-200",
    brand: "bg-brand-50 text-brand-700 ring-brand-100",
    success: "bg-emerald-50 text-emerald-700 ring-emerald-100",
    warning: "bg-amber-50 text-amber-700 ring-amber-100",
    danger: "bg-red-50 text-red-700 ring-red-100",
    info: "bg-sky-50 text-sky-700 ring-sky-100",
  };
  return (
    <span aria-hidden="true" className={clsx("inline-flex shrink-0 items-center justify-center rounded-xl ring-1 ring-inset", tones[tone], className ?? "h-9 w-9")}>
      <Icon name={icon} className="h-[18px] w-[18px]" />
    </span>
  );
}

/**
 * Titled region. `card` renders the whole section as a card with the header inside
 * (children sit flush, e.g. a table with FLUSH_TABLE). Region name = title.
 */
export function Section({
  title,
  actions,
  children,
  icon,
  description,
  meta,
  card = false,
  className,
}: {
  title: string;
  actions?: React.ReactNode;
  children: React.ReactNode;
  icon?: IconName;
  description?: React.ReactNode;
  /** Small inline adornment after the title (count, badge). */
  meta?: React.ReactNode;
  card?: boolean;
  className?: string;
}) {
  const header = (
    <div className={clsx("flex flex-wrap items-center justify-between gap-x-4 gap-y-3", card ? "border-b border-ink-100 px-5 py-4" : "mb-3")}>
      <div className="flex min-w-0 items-center gap-3">
        {icon && <IconTile icon={icon} tone={card ? "brand" : "neutral"} />}
        <div className="min-w-0">
          <div className="flex flex-wrap items-center gap-2">
            <h2 className="text-base font-semibold tracking-[-0.01em] text-ink-900">{title}</h2>
            {meta}
          </div>
          {description && <p className="mt-0.5 text-sm text-ink-500">{description}</p>}
        </div>
      </div>
      {actions && <div className="flex flex-wrap items-center gap-2">{actions}</div>}
    </div>
  );
  return (
    <section
      className={clsx(
        "mb-8",
        card && "overflow-hidden rounded-2xl border border-ink-200 bg-white shadow-card",
        className,
      )}
      aria-label={title}
    >
      {header}
      {children}
    </section>
  );
}

/** Compact icon-only action; the accessible name comes from `label`. */
export function IconButton({
  icon,
  label,
  onClick,
  danger = false,
}: {
  icon: IconName;
  label: string;
  onClick: () => void;
  danger?: boolean;
}) {
  return (
    <button
      type="button"
      onClick={onClick}
      aria-label={label}
      title={label}
      className={
        "inline-flex h-8 w-8 items-center justify-center rounded-lg text-ink-500 transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-brand-500 " +
        (danger ? "hover:bg-red-50 hover:text-red-700" : "hover:bg-ink-100 hover:text-ink-900")
      }
    >
      <Icon name={icon} className="h-4 w-4" />
    </button>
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
