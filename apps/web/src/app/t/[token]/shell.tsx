"use client";

import clsx from "clsx";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { useState } from "react";
import { Alert, Button, Modal } from "@/components/ui";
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
  const tabs = [
    { href: base, label: "Menu" },
    { href: `${base}/cart`, label: count ? `Cart (${count})` : "Cart" },
    { href: `${base}/orders`, label: "My orders" },
    { href: `${base}/bill`, label: "Bill" },
  ];
  return (
    <div className="mx-auto flex min-h-dvh max-w-md flex-col bg-ink-50 [overflow-wrap:anywhere]">
      <header className="sticky top-0 z-20 border-b border-ink-300/70 bg-white/95 backdrop-blur">
        <div className="flex items-center gap-3 px-4 py-2.5">
          <div className="min-w-0 flex-1">
            <p className="truncate text-xs text-ink-500">{session.location_name}</p>
            <p className="font-semibold text-ink-900">Table {session.table_label}</p>
          </div>
          <Button variant="secondary" size="sm" onClick={() => setHelpOpen(true)}>
            Call staff
          </Button>
        </div>
      </header>
      <main className="flex-1 px-4 pb-24 pt-3">{children}</main>
      <nav
        aria-label="Guest"
        className="fixed inset-x-0 bottom-0 z-20 mx-auto max-w-md border-t border-ink-300/70 bg-white pb-[env(safe-area-inset-bottom)]"
      >
        <ul className="grid grid-cols-4">
          {tabs.map((t) => {
            const active = t.href === base ? pathname === base : pathname.startsWith(t.href);
            return (
              <li key={t.href}>
                <Link
                  href={t.href}
                  aria-current={active ? "page" : undefined}
                  className={clsx(
                    "flex h-14 items-center justify-center px-1 text-center text-sm",
                    active ? "font-semibold text-brand-700" : "text-ink-700",
                  )}
                >
                  <span className={clsx("border-b-2 pb-0.5", active ? "border-brand-600" : "border-transparent")}>{t.label}</span>
                </Link>
              </li>
            );
          })}
        </ul>
      </nav>
      <CallStaff open={helpOpen} onClose={() => setHelpOpen(false)} />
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
                  "flex min-h-12 cursor-pointer items-center gap-3 rounded-lg border px-3",
                  reason === r ? "border-brand-500 bg-brand-50" : "border-ink-300 bg-white",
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
