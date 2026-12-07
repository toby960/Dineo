"use client";

import clsx from "clsx";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { useState } from "react";
import { Alert, Button, Icon, LogoMark, Modal, type IconName } from "@/components/ui";
import { api } from "@/lib/api/client";
import type { AssistanceOut, AssistanceReason } from "@/lib/api/types";
import { cartCount } from "@/lib/customer/cart";
import { customerError } from "@/lib/customer/errors";
import { ASSISTANCE_REASON_LABEL } from "@/lib/status";
import { useCustomer } from "./context";

export function CustomerShell({ children }: { children: React.ReactNode }) {
  const { session, base, cart } = useCustomer();
  const pathname = usePathname();
  const [helpOpen, setHelpOpen] = useState(false);
  const count = cartCount(cart);
  const tabs: { href: string; label: string; icon: IconName; badge?: number }[] = [
    { href: base, label: "Menu", icon: "utensils" },
    { href: `${base}/cart`, label: "Cart", icon: "bag", badge: count },
    { href: `${base}/orders`, label: "My orders", icon: "clock" },
    { href: `${base}/bill`, label: "Bill", icon: "receipt" },
  ];
  return (
    <div className="min-h-dvh bg-ink-100 md:bg-[radial-gradient(800px_400px_at_50%_-100px,rgb(217_98_44/0.10),transparent),linear-gradient(var(--color-ink-100),var(--color-ink-100))] md:py-6">
      <div className="mx-auto flex min-h-dvh max-w-md flex-col bg-ink-50 [overflow-wrap:anywhere] md:min-h-[calc(100dvh-3rem)] md:overflow-hidden md:rounded-[2rem] md:shadow-lift md:ring-1 md:ring-ink-900/5">
        <header className="sticky top-0 z-20 bg-ink-950 bg-[radial-gradient(320px_160px_at_0%_0%,rgb(217_98_44/0.35),transparent_70%)] text-white shadow-[0_8px_24px_-12px_rgb(16_14_12/0.6)]">
          <div className="flex items-center gap-3 px-4 py-3">
            <LogoMark className="h-10 w-10" />
            <div className="min-w-0 flex-1 leading-tight">
              <p className="truncate font-display text-[1.05rem] font-semibold tracking-[-0.01em]">{session.location_name}</p>
              <p className="mt-0.5 inline-flex items-center gap-1.5 text-xs font-medium text-ink-300">
                <Icon name="pin" className="h-3.5 w-3.5 text-brand-300" />
                Table {session.table_label}
              </p>
            </div>
            <button
              type="button"
              onClick={() => setHelpOpen(true)}
              className="inline-flex h-9 shrink-0 items-center gap-1.5 rounded-full bg-white/10 px-3.5 text-sm font-semibold text-white ring-1 ring-inset ring-white/15 transition-colors hover:bg-white/15"
            >
              <Icon name="hand" className="h-4 w-4" />
              Call staff
            </button>
          </div>
        </header>
        <main className="flex-1 px-4 pb-28 pt-4">{children}</main>
        <nav
          aria-label="Guest"
          className="fixed inset-x-0 bottom-0 z-20 mx-auto max-w-md px-3 pb-[max(env(safe-area-inset-bottom),0.75rem)] md:bottom-6"
        >
          <ul className="grid grid-cols-4 gap-1 rounded-2xl bg-ink-950/95 p-1.5 shadow-lift ring-1 ring-white/10 backdrop-blur-md">
            {tabs.map((t) => {
              const active = t.href === base ? pathname === base : pathname.startsWith(t.href);
              return (
                <li key={t.href}>
                  <Link
                    href={t.href}
                    aria-current={active ? "page" : undefined}
                    className={clsx(
                      "relative flex h-14 flex-col items-center justify-center gap-1 rounded-xl px-1 text-center text-[11px] font-semibold transition-colors",
                      active ? "bg-white/10 text-white" : "text-ink-300 hover:text-white",
                    )}
                  >
                    <span className="relative">
                      <Icon name={t.icon} className={clsx("h-5 w-5", active && "text-brand-300")} />
                      {!!t.badge && (
                        <span aria-hidden="true" className="tabular absolute -right-2.5 -top-1.5 min-w-[18px] animate-pop rounded-full bg-brand-600 px-1 text-center text-[10px] font-bold leading-[18px] text-white ring-2 ring-ink-950">
                          {t.badge}
                        </span>
                      )}
                    </span>
                    {t.label}
                    {!!t.badge && <span className="sr-only"> ({t.badge} items)</span>}
                  </Link>
                </li>
              );
            })}
          </ul>
        </nav>
        <CallStaff open={helpOpen} onClose={() => setHelpOpen(false)} />
      </div>
    </div>
  );
}

const REASONS: AssistanceReason[] = ["help", "allergy_question", "order_issue", "payment", "other"];

function CallStaff({ open, onClose }: { open: boolean; onClose: () => void }) {
  const { refreshInfo } = useCustomer();
  const [reason, setReason] = useState<AssistanceReason>("help");
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  async function send() {
    if (busy) return;
    setBusy(true);
    setError(null);
    try {
      const r = await api<AssistanceOut>("/api/v1/customer/assistance", { method: "POST", auth: "customer", body: { reason } });
      setResult(r.already_pending ? "We've already let the team know — someone will be with you shortly." : "A member of staff is on the way.");
      void refreshInfo();
    } catch (e) {
      const c = customerError(e);
      setError(`${c.title}. ${c.message}`);
    } finally {
      setBusy(false);
    }
  }

  function close() {
    setResult(null);
    setError(null);
    onClose();
  }

  return (
    <Modal
      open={open}
      onClose={close}
      title="Call a member of staff"
      footer={
        result ? (
          <Button onClick={close}>Done</Button>
        ) : (
          <>
            <Button variant="secondary" onClick={close}>
              Cancel
            </Button>
            <Button onClick={() => void send()} loading={busy}>
              Call staff
            </Button>
          </>
        )
      }
    >
      <div aria-live="polite">
        {result ? (
          <Alert tone="success">{result}</Alert>
        ) : (
          <fieldset className="flex flex-col gap-2">
            <legend className="mb-2 text-sm text-ink-700">What do you need help with?</legend>
            {REASONS.map((r) => (
              <label
                key={r}
                className={clsx(
                  "flex min-h-12 cursor-pointer items-center gap-3 rounded-xl border px-3.5 transition-colors",
                  reason === r ? "border-brand-500 bg-brand-50 ring-2 ring-brand-500/15" : "border-ink-200 bg-white hover:border-ink-300",
                )}
              >
                <input type="radio" name="reason" value={r} checked={reason === r} onChange={() => setReason(r)} className="accent-brand-600" />
                <span className="text-sm">{ASSISTANCE_REASON_LABEL[r]}</span>
              </label>
            ))}
          </fieldset>
        )}
        {error && (
          <div className="mt-3">
            <Alert>{error}</Alert>
          </div>
        )}
      </div>
    </Modal>
  );
}
