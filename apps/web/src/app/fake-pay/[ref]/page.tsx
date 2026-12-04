"use client";

import { useParams, useSearchParams } from "next/navigation";
import { Suspense, useEffect, useState } from "react";
import { Alert, Button, Card, Spinner } from "@/components/ui";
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
    <main className="flex min-h-dvh flex-col items-center gap-4 bg-ink-100 p-4">
      <div role="note" className="w-full max-w-md rounded-xl border-2 border-dashed border-amber-500 bg-amber-50 px-4 py-3 text-center">
        <p className="text-lg font-bold tracking-wide text-amber-900">TEST PAYMENT PROVIDER</p>
        <p className="text-sm text-amber-900">No real money is involved. Do not enter card details anywhere on this page.</p>
      </div>
      <Card className="w-full max-w-md p-5">
        <h1 className="mb-1 text-lg font-semibold">Fake checkout</h1>
        <p className="mb-4 break-all text-xs text-ink-500">Reference {ref}</p>
        {!checkout && !error && (
          <div className="flex justify-center py-6">
            <Spinner />
          </div>
        )}
        {checkout && (
          <div className="flex flex-col gap-4">
            <div className="flex items-baseline justify-between">
              <span className="text-sm text-ink-700">Amount to pay</span>
              <span className="text-2xl font-semibold">{formatMoney(checkout.amount_minor, checkout.currency)}</span>
            </div>
            <p className="text-sm text-ink-700" aria-live="polite">
              Status: <strong>{done ?? checkout.status}</strong>
            </p>
            {open && !done ? (
              <div className="grid grid-cols-2 gap-3">
                <Button size="lg" variant="secondary" onClick={() => void complete("decline")} loading={busy === "decline"} disabled={!!busy}>
                  Decline
                </Button>
                <Button size="lg" onClick={() => void complete("approve")} loading={busy === "approve"} disabled={!!busy}>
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
              <a href={returnPath} className="text-sm font-medium text-brand-700 underline">
                Return to the restaurant
              </a>
            ) : (
              <p className="text-sm text-ink-700">You can close this page and return to the restaurant&apos;s page.</p>
            )}
          </div>
        )}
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
