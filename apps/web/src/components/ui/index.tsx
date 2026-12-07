"use client";

import clsx from "clsx";
import type {
  ButtonHTMLAttributes,
  InputHTMLAttributes,
  ReactNode,
  SelectHTMLAttributes,
  TextareaHTMLAttributes,
} from "react";
import { useEffect, useId, useRef } from "react";
import { Icon, type IconName } from "./icons";

export { Icon, LogoMark, type IconName } from "./icons";

type Variant = "primary" | "secondary" | "ghost" | "danger";
type Size = "sm" | "md" | "lg";

const variants: Record<Variant, string> = {
  primary:
    "bg-gradient-to-b from-brand-500 to-brand-600 text-white shadow-[inset_0_1px_0_rgb(255_255_255/0.18),0_1px_2px_rgb(28_25_23/0.2)] hover:from-brand-600 hover:to-brand-700 hover:shadow-glow disabled:from-brand-600/50 disabled:to-brand-600/50 disabled:shadow-none",
  secondary:
    "bg-white text-ink-900 ring-1 ring-inset ring-ink-300 shadow-xs hover:bg-ink-50 hover:ring-ink-400 disabled:opacity-50",
  ghost: "text-ink-700 hover:bg-ink-100 hover:text-ink-900 disabled:opacity-50",
  danger:
    "bg-gradient-to-b from-red-600 to-red-700 text-white shadow-[inset_0_1px_0_rgb(255_255_255/0.15),0_1px_2px_rgb(28_25_23/0.2)] hover:from-red-700 hover:to-red-800 disabled:opacity-50",
};
const sizes: Record<Size, string> = {
  sm: "h-8 px-3 text-sm",
  md: "h-10 px-4 text-sm",
  lg: "h-12 px-6 text-base",
};

export function Button({
  variant = "primary",
  size = "md",
  loading = false,
  className,
  children,
  disabled,
  ...rest
}: ButtonHTMLAttributes<HTMLButtonElement> & { variant?: Variant; size?: Size; loading?: boolean }) {
  return (
    <button
      className={clsx(
        "inline-flex select-none items-center justify-center gap-2 rounded-xl font-semibold tracking-[-0.01em] transition-all duration-150 active:scale-[0.98] disabled:cursor-not-allowed disabled:active:scale-100",
        variants[variant],
        sizes[size],
        className,
      )}
      disabled={disabled || loading}
      aria-busy={loading || undefined}
      {...rest}
    >
      {loading && <Spinner className="h-4 w-4" />}
      {children}
    </button>
  );
}

export function Spinner({ className }: { className?: string }) {
  return (
    <span
      role="status"
      aria-label="Loading"
      className={clsx("inline-block animate-spin rounded-full border-2 border-current border-t-transparent", className ?? "h-5 w-5")}
    />
  );
}

export function Card({ className, children }: { className?: string; children: ReactNode }) {
  // overflow-wrap:anywhere — long unbroken guest text (names, notes) wraps instead of widening the page.
  return <div className={clsx("rounded-2xl border border-ink-200 bg-white shadow-card [overflow-wrap:anywhere]", className)}>{children}</div>;
}

type Tone = "neutral" | "info" | "success" | "warning" | "danger" | "brand";
const tones: Record<Tone, string> = {
  neutral: "bg-ink-100 text-ink-700 ring-ink-200",
  info: "bg-sky-50 text-sky-800 ring-sky-200/80",
  success: "bg-emerald-50 text-emerald-800 ring-emerald-200/80",
  warning: "bg-amber-50 text-amber-900 ring-amber-200/80",
  danger: "bg-red-50 text-red-800 ring-red-200/80",
  brand: "bg-brand-50 text-brand-800 ring-brand-200/70",
};
const dots: Record<Tone, string> = {
  neutral: "bg-ink-400",
  info: "bg-sky-500",
  success: "bg-emerald-500",
  warning: "bg-amber-500",
  danger: "bg-red-500",
  brand: "bg-brand-500",
};

export function Badge({
  tone = "neutral",
  dot = false,
  children,
  className,
}: {
  tone?: Tone;
  /** Leading colour dot (status pills). */
  dot?: boolean;
  children: ReactNode;
  className?: string;
}) {
  return (
    <span
      className={clsx(
        "inline-flex items-center gap-1.5 rounded-full px-2.5 py-0.5 text-xs font-semibold ring-1 ring-inset",
        tones[tone],
        className,
      )}
    >
      {dot && <span aria-hidden="true" className={clsx("h-1.5 w-1.5 shrink-0 rounded-full", dots[tone])} />}
      {children}
    </span>
  );
}

export function Alert({ tone = "danger", children }: { tone?: "danger" | "info" | "warning" | "success"; children: ReactNode }) {
  const map = {
    danger: "border-red-200 bg-red-50/80 text-red-800",
    info: "border-sky-200 bg-sky-50/80 text-sky-900",
    warning: "border-amber-200 bg-amber-50/80 text-amber-900",
    success: "border-emerald-200 bg-emerald-50/80 text-emerald-900",
  };
  const icon = { danger: "alert", info: "info", warning: "alert", success: "check" } as const;
  return (
    <div
      role={tone === "danger" ? "alert" : "status"}
      className={clsx("flex items-start gap-2.5 rounded-xl border px-3.5 py-2.5 text-sm", map[tone])}
    >
      <Icon name={icon[tone]} className="mt-px h-4 w-4 opacity-80" strokeWidth={2} />
      <div className="min-w-0 flex-1">{children}</div>
    </div>
  );
}

export function Field({
  label,
  hint,
  error,
  children,
}: {
  label: string;
  hint?: string;
  error?: string | null;
  children: (id: string) => ReactNode;
}) {
  const id = useId();
  return (
    <div className="flex flex-col gap-1.5">
      <label htmlFor={id} className="text-[13px] font-semibold text-ink-700">
        {label}
      </label>
      {children(id)}
      {hint && !error && <p className="text-xs text-ink-500">{hint}</p>}
      {error && <p className="text-xs text-red-700">{error}</p>}
    </div>
  );
}

const inputBase =
  "w-full rounded-xl border border-ink-300 bg-white px-3.5 text-sm text-ink-900 shadow-xs transition-[border-color,box-shadow] placeholder:text-ink-500 hover:border-ink-400 focus:border-brand-500 focus:outline-none focus:ring-4 focus:ring-brand-500/15 disabled:bg-ink-100 disabled:text-ink-500";

export function Input({ className, ...rest }: InputHTMLAttributes<HTMLInputElement>) {
  return <input className={clsx(inputBase, "h-11", className)} {...rest} />;
}

export function Textarea({ className, ...rest }: TextareaHTMLAttributes<HTMLTextAreaElement>) {
  return <textarea className={clsx(inputBase, "min-h-20 py-2", className)} {...rest} />;
}

export function Select({ className, children, ...rest }: SelectHTMLAttributes<HTMLSelectElement>) {
  return (
    <select className={clsx(inputBase, "h-11 cursor-pointer", className)} {...rest}>
      {children}
    </select>
  );
}

export function EmptyState({ title, icon = "sparkles", children }: { title: string; icon?: IconName; children?: ReactNode }) {
  return (
    <div className="flex flex-col items-center justify-center gap-2 rounded-2xl border border-dashed border-ink-300 bg-white/60 px-6 py-10 text-center">
      <span className="mb-1 inline-flex h-11 w-11 items-center justify-center rounded-2xl bg-ink-100 text-ink-500 ring-1 ring-ink-200">
        <Icon name={icon} />
      </span>
      <p className="font-semibold text-ink-800">{title}</p>
      {children && <div className="max-w-sm text-sm text-ink-500">{children}</div>}
    </div>
  );
}

export function PageHeader({
  title,
  subtitle,
  actions,
  eyebrow,
}: {
  title: string;
  subtitle?: ReactNode;
  actions?: ReactNode;
  /** Small label above the title (section or context). */
  eyebrow?: ReactNode;
}) {
  return (
    <div className="mb-6 flex animate-fade-up flex-wrap items-end justify-between gap-x-4 gap-y-3">
      <div className="min-w-0">
        {eyebrow && <p className="mb-1 text-xs font-semibold uppercase tracking-[0.14em] text-brand-700">{eyebrow}</p>}
        <h1 className="text-2xl font-semibold tracking-[-0.02em] text-ink-900 sm:text-[1.75rem]">{title}</h1>
        {subtitle && <p className="mt-1 text-sm text-ink-500">{subtitle}</p>}
      </div>
      {actions && <div className="flex flex-wrap items-center gap-2">{actions}</div>}
    </div>
  );
}

export function LiveDot({ connected }: { connected: boolean }) {
  return (
    <span
      className={clsx(
        "inline-flex items-center gap-2 rounded-full px-2.5 py-1 text-xs font-semibold ring-1 ring-inset",
        connected ? "bg-emerald-50 text-emerald-800 ring-emerald-200" : "bg-amber-50 text-amber-900 ring-amber-200",
      )}
      aria-live="polite"
    >
      <span className="relative flex h-2 w-2">
        <span
          aria-hidden="true"
          className={clsx(
            "absolute inline-flex h-full w-full rounded-full",
            connected ? "animate-ping bg-emerald-400 opacity-60" : "bg-amber-400",
          )}
        />
        <span className={clsx("relative inline-flex h-2 w-2 rounded-full", connected ? "bg-emerald-500" : "bg-amber-500")} />
      </span>
      {connected ? "Live" : "Reconnecting…"}
    </span>
  );
}

/**
 * Accessible modal built on the native <dialog> (focus trap, Esc to close, inert background).
 * Renders nothing when closed.
 */
export function Modal({
  open,
  onClose,
  title,
  children,
  footer,
  size = "md",
}: {
  open: boolean;
  onClose: () => void;
  title: string;
  children: ReactNode;
  footer?: ReactNode;
  size?: "sm" | "md" | "lg";
}) {
  const ref = useRef<HTMLDialogElement>(null);
  const titleId = useId();
  useEffect(() => {
    const d = ref.current;
    if (!open || !d) return;
    // Remember the trigger so keyboard/screen-reader focus returns to it on close: the
    // dialog is unmounted rather than close()d, which would otherwise drop focus to <body>.
    const trigger = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    if (!d.open) {
      if (typeof d.showModal === "function") d.showModal();
      else d.setAttribute("open", "");
    }
    return () => {
      if (d.open && typeof d.close === "function") d.close();
      if (trigger?.isConnected) trigger.focus();
    };
  }, [open]);
  if (!open) return null;
  return (
    <dialog
      ref={ref}
      aria-labelledby={titleId}
      onCancel={(e) => {
        e.preventDefault();
        onClose();
      }}
      onClick={(e) => {
        if (e.target === ref.current) onClose();
      }}
      className={clsx(
        "m-auto w-[calc(100%-2rem)] rounded-3xl bg-white p-0 text-ink-900 shadow-lift ring-1 ring-ink-900/5 backdrop:bg-ink-950/45",
        { sm: "max-w-sm", md: "max-w-lg", lg: "max-w-3xl" }[size],
      )}
    >
      <div className="flex max-h-[85dvh] flex-col">
        <div className="flex items-start justify-between gap-3 border-b border-ink-100 px-6 py-4">
          <h2 id={titleId} className="text-lg font-semibold tracking-[-0.01em]">
            {title}
          </h2>
          <button
            type="button"
            onClick={onClose}
            aria-label="Close"
            className="-mr-2 -mt-0.5 inline-flex h-8 w-8 items-center justify-center rounded-full text-ink-500 transition-colors hover:bg-ink-100 hover:text-ink-900"
          >
            <Icon name="x" className="h-4 w-4" strokeWidth={2} />
          </button>
        </div>
        <div className="overflow-y-auto px-6 py-5">{children}</div>
        {footer && <div className="flex flex-wrap justify-end gap-2 rounded-b-3xl border-t border-ink-100 bg-ink-50/70 px-6 py-3.5">{footer}</div>}
      </div>
    </dialog>
  );
}

/** Confirmation step for consequential actions (vacate, rotate QR, refund, request bill...). */
export function ConfirmDialog({
  open,
  title,
  children,
  confirmLabel = "Confirm",
  tone = "primary",
  busy = false,
  error,
  onConfirm,
  onCancel,
}: {
  open: boolean;
  title: string;
  children?: ReactNode;
  confirmLabel?: string;
  tone?: "primary" | "danger";
  busy?: boolean;
  error?: string | null;
  onConfirm: () => void;
  onCancel: () => void;
}) {
  return (
    <Modal
      open={open}
      onClose={onCancel}
      title={title}
      size="sm"
      footer={
        <>
          <Button variant="secondary" onClick={onCancel} disabled={busy}>
            Cancel
          </Button>
          <Button variant={tone} onClick={onConfirm} loading={busy}>
            {confirmLabel}
          </Button>
        </>
      }
    >
      <div className="flex flex-col gap-3 text-sm text-ink-700">
        {children}
        {error && <Alert>{error}</Alert>}
      </div>
    </Modal>
  );
}

export function Checkbox({
  label,
  description,
  className,
  ...rest
}: Omit<InputHTMLAttributes<HTMLInputElement>, "type"> & { label: ReactNode; description?: ReactNode }) {
  const id = useId();
  return (
    <div className={clsx("flex items-start gap-2", className)}>
      <input
        id={id}
        type="checkbox"
        className="mt-0.5 h-4 w-4 shrink-0 cursor-pointer rounded border-ink-300 accent-brand-600"
        {...rest}
      />
      <label htmlFor={id} className="text-sm text-ink-900">
        {label}
        {description && <span className="block text-xs text-ink-500">{description}</span>}
      </label>
    </div>
  );
}

/** Segmented control / tab list. Uses aria-pressed buttons (state filter, not page tabs). */
export function Segmented<T extends string>({
  value,
  onChange,
  options,
  label,
  size = "md",
}: {
  value: T;
  onChange: (v: T) => void;
  options: { value: T; label: ReactNode }[];
  label: string;
  size?: "md" | "lg";
}) {
  return (
    <div role="group" aria-label={label} className="inline-flex flex-wrap gap-0.5 rounded-xl bg-ink-100 p-1 ring-1 ring-inset ring-ink-200">
      {options.map((o) => (
        <button
          key={o.value}
          type="button"
          aria-pressed={value === o.value}
          onClick={() => onChange(o.value)}
          className={clsx(
            "rounded-lg font-semibold transition-all",
            size === "lg" ? "px-4 py-2.5 text-base" : "px-3 py-1.5 text-sm",
            value === o.value
              ? "bg-white text-ink-900 shadow-card ring-1 ring-ink-200"
              : "text-ink-600 hover:bg-white/60 hover:text-ink-900",
          )}
        >
          {o.label}
        </button>
      ))}
    </div>
  );
}

/** Tone-coloured status pill; text always carries the meaning. */
export function StatusBadge({ meta, className }: { meta: { label: string; tone: Tone }; className?: string }) {
  return (
    <Badge tone={meta.tone} dot className={className}>
      {meta.label}
    </Badge>
  );
}

export function Table({ children, className }: { children: ReactNode; className?: string }) {
  return (
    // Focusable so keyboard users can scroll wide tables on small screens (WCAG 2.1.1);
    // `relative` keeps sr-only cells from widening the page.
    <div tabIndex={0} className={clsx("relative overflow-x-auto rounded-2xl border border-ink-200 bg-white shadow-card", className)}>
      <table className="tabular w-full text-left text-sm [&_td]:px-4 [&_td]:py-3 [&_th]:px-4 [&_th]:py-2.5 [&_th]:text-xs [&_th]:font-semibold [&_th]:uppercase [&_th]:tracking-wider [&_th]:text-ink-500 [&_thead]:border-b [&_thead]:border-ink-200 [&_thead]:bg-ink-50/80 [&_tbody_tr]:border-t [&_tbody_tr]:border-ink-100 [&_tbody_tr]:transition-colors [&_tbody_tr:hover]:bg-ink-50/60">
        {children}
      </table>
    </div>
  );
}

/** Initials avatar (deterministic warm tint from the name). */
export function Avatar({ name, className }: { name: string; className?: string }) {
  const initials =
    name
      .split(/\s+/)
      .filter(Boolean)
      .slice(0, 2)
      .map((p) => p[0]?.toUpperCase())
      .join("") || "?";
  const palettes = [
    "from-brand-400 to-brand-700",
    "from-amber-400 to-orange-700",
    "from-rose-400 to-rose-700",
    "from-emerald-500 to-teal-700",
    "from-sky-500 to-indigo-700",
  ];
  const sum = [...name].reduce((a, c) => a + c.charCodeAt(0), 0);
  return (
    <span
      aria-hidden="true"
      className={clsx(
        "inline-flex shrink-0 items-center justify-center rounded-full bg-gradient-to-br font-semibold text-white ring-2 ring-white/10",
        palettes[sum % palettes.length],
        className ?? "h-8 w-8 text-xs",
      )}
    >
      {initials}
    </span>
  );
}

/** KPI tile: label, big value, optional hint and icon. */
export function StatCard({
  label,
  value,
  hint,
  icon,
  tone = "neutral",
  className,
}: {
  label: ReactNode;
  value: ReactNode;
  hint?: ReactNode;
  icon?: IconName;
  tone?: Tone;
  className?: string;
}) {
  const iconTone: Record<Tone, string> = {
    neutral: "bg-ink-100 text-ink-600 ring-ink-200",
    info: "bg-sky-50 text-sky-700 ring-sky-100",
    success: "bg-emerald-50 text-emerald-700 ring-emerald-100",
    warning: "bg-amber-50 text-amber-700 ring-amber-100",
    danger: "bg-red-50 text-red-700 ring-red-100",
    brand: "bg-brand-50 text-brand-700 ring-brand-100",
  };
  return (
    <div className={clsx("relative overflow-hidden rounded-2xl border border-ink-200 bg-white p-5 shadow-card", className)}>
      <div className="flex items-start justify-between gap-3">
        <p className="text-xs font-semibold uppercase tracking-wider text-ink-500">{label}</p>
        {icon && (
          <span className={clsx("inline-flex h-8 w-8 items-center justify-center rounded-xl ring-1", iconTone[tone])}>
            <Icon name={icon} className="h-4 w-4" />
          </span>
        )}
      </div>
      <p className="tabular mt-2 text-[1.75rem] font-semibold leading-tight tracking-[-0.02em] text-ink-900">{value}</p>
      {hint && <p className="mt-1 text-xs text-ink-500">{hint}</p>}
    </div>
  );
}

/** Loading placeholder block. */
export function Skeleton({ className }: { className?: string }) {
  return (
    <span
      aria-hidden="true"
      className={clsx(
        "block animate-shimmer rounded-lg bg-[linear-gradient(90deg,var(--color-ink-100)_0%,var(--color-ink-200)_50%,var(--color-ink-100)_100%)] bg-[length:200%_100%]",
        className ?? "h-4 w-full",
      )}
    />
  );
}
