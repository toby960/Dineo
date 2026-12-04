"use client";

import Link from "next/link";
import { useParams } from "next/navigation";
import { useEffect, useRef, useState } from "react";
import { Alert, Spinner } from "@/components/ui";
import { api } from "@/lib/api/client";
import type { CustomerBillOut as BillOut, CustomerPaymentOut } from "@/lib/api/types";
import { balanceDue } from "@/lib/billing";
import { customerError } from "@/lib/customer/errors";
import { markPaid } from "@/lib/customer/storage";
import { formatMoney } from "@/lib/money";
import { useCustomer } from "../../context";

const FINAL = new Set(["SUCCEEDED", "FAILED", "EXCEPTION", "REFUNDED", "PARTIALLY_REFUNDED"]);

/**
 * Status after returning from the provider. Returning here is NOT proof of payment: we poll
 * the API and only show "Paid" once the payment is SUCCEEDED (set by a verified webhook).
 */
export default function PaymentStatusPage() {
  const { paymentId } = useParams<{ paymentId: string }>();
  const { base, session, refreshInfo } = useCustomer();
  const [payment, setPayment] = useState<CustomerPaymentOut | null>(null);
  const [bill, setBill] = useState<BillOut | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [slow, setSlow] = useState(false);
  const started = useRef(0);

  useEffect(() => {
    let stop = false;
    let timer: ReturnType<typeof setTimeout>;
    started.current = Date.now();
    async function poll() {
      try {
        const p = await api<CustomerPaymentOut>(`/api/v1/customer/payments/${encodeURIComponent(paymentId)}`, { auth: "customer" });
        if (stop) return;
        setPayment(p);
        setError(null);
        if (p.status === "SUCCEEDED") {
          markPaid(session.table_session_id);
          void refreshInfo();
          const b = await api<BillOut>("/api/v1/customer/bill", { auth: "customer" }).catch(() => null);
          if (!stop) setBill(b);
        }
        if (FINAL.has(p.status)) return;
      } catch (e) {
        if (stop) return;
        const c = customerError(e);
        setError(`${c.title}. ${c.message}`);
      }
      const elapsed = Date.now() - started.current;
      if (elapsed > 20000) setSlow(true);
      timer = setTimeout(poll, elapsed > 120000 ? 5000 : 1500);
    }
    void poll();
    return () => {
      stop = true;
      clearTimeout(timer);
    };
  }, [paymentId, session.table_session_id, refreshInfo]);

  const status = payment?.status;
  const remaining = bill ? balanceDue(bill) : 0;
  return (
    <div className="flex flex-col items-center gap-4 py-8 text-center">
      <div aria-live="polite" className="flex flex-col items-center gap-3">
        {!status || status === "PENDING" ? (
          <>
            <Spinner className="h-8 w-8 text-brand-600" />
            <h1 className="text-xl font-semibold">Confirming payment…</h1>
            <p className="text-sm text-ink-700">We&apos;re waiting for confirmation from the payment provider. Please keep this page open.</p>
            {slow && (
              <Alert tone="warning">
                This is taking longer than usual. If you completed the payment, you won&apos;t be charged twice — a member of staff can
                check it for you.
              </Alert>
            )}
          </>
        ) : status === "SUCCEEDED" ? (
          <>
            <span aria-hidden="true" className="flex h-14 w-14 items-center justify-center rounded-full bg-emerald-100 text-3xl text-emerald-700">
              ✓
            </span>
            <h1 className="text-xl font-semibold">Payment confirmed</h1>
            <p className="text-sm text-ink-700">
              {payment && `${formatMoney(payment.amount_minor + payment.tip_minor, payment.currency)} paid`}
              {payment && payment.tip_minor > 0 && ` (including ${formatMoney(payment.tip_minor, payment.currency)} tip)`}.
            </p>
            {bill && remaining > 0 ? (
              <Alert tone="info">
                {formatMoney(remaining, bill.currency)} is still due on this table&apos;s bill.{" "}
                <Link href={`${base}/bill`} className="font-medium underline">
                  Pay another share
                </Link>
              </Alert>
            ) : (
              <p className="text-base font-medium text-ink-900">Thank you for dining with us! A member of staff will clear your table.</p>
            )}
          </>
        ) : status === "FAILED" ? (
          <>
            <h1 className="text-xl font-semibold">Payment not completed</h1>
            <p className="text-sm text-ink-700">You have not been charged. You can try again or ask a member of staff for help.</p>
            <Link href={`${base}/bill`} className="rounded-lg bg-brand-600 px-4 py-2.5 font-medium text-white hover:bg-brand-700">
              Back to bill
            </Link>
          </>
        ) : (
          <>
            <h1 className="text-xl font-semibold">We need to check this payment</h1>
            <p className="text-sm text-ink-700">A member of staff will help you shortly. Please don&apos;t pay again.</p>
          </>
        )}
      </div>
      {error && <Alert tone="warning">{error}</Alert>}
    </div>
  );
}
