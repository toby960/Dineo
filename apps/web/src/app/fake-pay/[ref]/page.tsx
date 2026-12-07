"use client";

import clsx from "clsx";
import { useParams, useSearchParams } from "next/navigation";
import { Suspense, useEffect, useState } from "react";
import { Alert, Button, Card, Icon, Spinner } from "@/components/ui";
import { api } from "@/lib/api/client";
import type { FakeCheckoutOut, FakeCompleteOut } from "@/lib/api/types";
import { safeReturnPath } from "@/lib/customer/tips";
import { staffError } from "@/lib/errors";
import { formatMoney } from "@/lib/money";

/**
 * Hosted checkout page of the FAKE payment provider (development/testing only). In
 * production a real provider hosts this page; the API refuses fake payments there.
 */
function FakeCheckout() {
  const { ref } = useParams<{ ref: string }>();
  const params = useSearchParams();
  const returnPath = safeReturnPath(params.get("return"));
  const [checkout, setCheckout] = useState<FakeCheckoutOut | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState<"approve" | "decline" | null>(null);
  const [done, setDone] = useState<string | null>(null);

  useEffect(() => {
    api<FakeCheckoutOut>(`/api/v1/payments/fake-provider/checkouts/${encodeURIComponent(ref)}`)
      .then(setCheckout)
      .catch((e: unknown) => setError(staffError(e)));
  }, [ref]);

  async function complete(outcome: "approve" | "decline") {
    if (busy) return;
    setBusy(outcome);
    setError(null);
    try {
      const r = await api<FakeCompleteOut>(`/api/v1/payments/fake-provider/checkouts/${encodeURIComponent(ref)}/complete`, {
        method: "POST",
        body: { outcome },
      });
      setDone(r.checkout_status);
      if (returnPath) window.location.assign(returnPath);
    } catch (e) {
      setError(staffError(e));
      setBusy(null);
    }
  }

  const open = checkout?.status === "open";
  return (
    <main className="flex min-h-dvh flex-col items-center gap-5 bg-ink-100 bg-[radial-gradient(700px_360px_at_50%_-120px,rgb(14_116_144/0.10),transparent)] px-4 py-6 sm:py-12">
      <div
        role="note"
        className="w-full max-w-md rounded-2xl border-2 border-dashed border-amber-500 bg-amber-50 px-4 py-3 text-center shadow-xs"
      >
        <p className="inline-flex items-center gap-2 text-base font-bold tracking-[0.12em] text-amber-900">
          <Icon name="alert" className="h-5 w-5 text-amber-700" strokeWidth={2} />
          TEST PAYMENT PROVIDER
        </p>
        <p className="mt-0.5 text-sm text-amber-900">No real money is involved. Do not enter card details anywhere on this page.</p>
      </div>
      <Card className="w-full max-w-md overflow-hidden p-0 shadow-lift">
        <div className="flex items-center justify-between gap-3 border-b border-ink-200 bg-ink-50 px-5 py-3.5">
          <p className="inline-flex items-center gap-2 text-sm font-semibold text-ink-900">
            <span aria-hidden="true" className="inline-flex h-7 w-7 items-center justify-center rounded-lg bg-slate-800 text-white">
              <Icon name="card" className="h-4 w-4" />
            </span>
            Sandbox checkout
          </p>
          <span className="inline-flex items-center gap-1.5 rounded-full bg-white px-2.5 py-1 text-xs font-semibold text-ink-700 ring-1 ring-inset ring-ink-200">
            <Icon name="lock" className="h-3.5 w-3.5" strokeWidth={2} />
            Test mode
          </span>
        </div>
        <div className="p-5">
          <h1 className="text-lg font-semibold tracking-[-0.01em] text-ink-900">Fake checkout</h1>
          <p className="mt-0.5 break-all font-mono text-xs text-ink-500">Reference {ref}</p>
          {!checkout && !error && (
            <div className="flex justify-center py-8 text-slate-700">
              <Spinner />
            </div>
          )}
          {checkout && (
            <div className="mt-5 flex flex-col gap-5">
              <div className="rounded-2xl bg-slate-900 px-5 py-4 text-white">
                <p className="text-xs font-semibold uppercase tracking-wider text-slate-300">Amount to pay</p>
                <p className="tabular mt-1 text-[2.25rem] font-semibold leading-none tracking-[-0.02em]">
                  {formatMoney(checkout.amount_minor, checkout.currency)}
                </p>
              </div>
              <p className="flex items-center gap-2 text-sm text-ink-700" aria-live="polite">
                <span aria-hidden="true" className={clsx("h-2 w-2 rounded-full", (done ?? checkout.status) === "open" ? "bg-sky-500" : "bg-ink-400")} />
                <span>
                  Status: <strong className="text-ink-900">{done ?? checkout.status}</strong>
                </span>
              </p>
              {open && !done ? (
                <div className="grid grid-cols-2 gap-3">
                  <Button
                    size="lg"
                    variant="secondary"
                    className="rounded-2xl"
                    onClick={() => void complete("decline")}
                    loading={busy === "decline"}
                    disabled={!!busy}
                  >
                    Decline
                  </Button>
                  <Button
                    size="lg"
                    className="rounded-2xl"
                    onClick={() => void complete("approve")}
                    loading={busy === "approve"}
                    disabled={!!busy}
                  >
                    Approve
                  </Button>
                </div>
              ) : (
                <Alert tone="info">This checkout is {done ?? checkout.status}; it can no longer be completed.</Alert>
              )}
            </div>
          )}
          {error && (
            <div className="mt-3">
              <Alert>{error}</Alert>
            </div>
          )}
          {(done || (checkout && !open)) && (
            <div className="mt-4">
              {returnPath ? (
                <a href={returnPath} className="text-sm font-semibold text-brand-700 underline underline-offset-2">
                  Return to the restaurant
                </a>
              ) : (
                <p className="text-sm text-ink-700">You can close this page and return to the restaurant&apos;s page.</p>
              )}
            </div>
          )}
        </div>
        <p className="flex items-center justify-center gap-1.5 border-t border-ink-200 bg-ink-50 px-5 py-3 text-center text-xs text-ink-500">
          <Icon name="shield" className="h-3.5 w-3.5" />
          Simulated provider for development and testing only
        </p>
      </Card>
    </main>
  );
}

export default function FakePayPage() {
  return (
    <Suspense>
      <FakeCheckout />
    </Suspense>
  );
}
