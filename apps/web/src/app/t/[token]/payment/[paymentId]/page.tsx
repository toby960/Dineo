"use client";

import clsx from "clsx";
import Link from "next/link";
import { useParams } from "next/navigation";
import { useEffect, useRef, useState } from "react";
import { Alert, Icon, Spinner } from "@/components/ui";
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
    <div className="flex flex-col items-center gap-5 py-8 text-center">
      <div aria-live="polite" className="flex w-full flex-col items-center gap-3">
        {!status || status === "PENDING" ? (
          <>
            <StatusMark tone="pending">
              <Spinner className="h-9 w-9 text-brand-600" />
            </StatusMark>
            <h1 className="font-display text-[1.75rem] font-semibold tracking-[-0.02em] text-ink-900">Confirming payment…</h1>
            <p className="max-w-xs text-sm text-ink-700">We&apos;re waiting for confirmation from the payment provider. Please keep this page open.</p>
            {slow && (
              <div className="w-full text-left">
                <Alert tone="warning">
                  This is taking longer than usual. If you completed the payment, you won&apos;t be charged twice — a member of staff can
                  check it for you.
                </Alert>
              </div>
            )}
          </>
        ) : status === "SUCCEEDED" ? (
          <>
            <StatusMark tone="success">
              <Icon name="check" className="h-10 w-10" strokeWidth={2.5} />
            </StatusMark>
            <p className="text-[11px] font-semibold uppercase tracking-[0.16em] text-emerald-800">
              {bill && remaining > 0 ? "Payment received" : bill ? "All settled" : "Payment received"}
            </p>
            <h1 className="-mt-1 font-display text-[2rem] font-semibold tracking-[-0.02em] text-ink-900">Payment confirmed</h1>
            <div className="w-full rounded-2xl border border-ink-200 bg-white px-5 py-4 shadow-card">
              {payment && (
                <>
                  <p className="text-xs font-semibold uppercase tracking-wider text-ink-500">Amount</p>
                  <p className="tabular mt-1 font-display text-3xl font-semibold tracking-[-0.02em] text-ink-900">
                    {formatMoney(payment.amount_minor + payment.tip_minor, payment.currency)} paid
                  </p>
                  {payment.tip_minor > 0 && (
                    <p className="tabular mt-1 text-sm text-ink-700">(including {formatMoney(payment.tip_minor, payment.currency)} tip)</p>
                  )}
                </>
              )}
            </div>
            {bill && remaining > 0 ? (
              <div className="w-full text-left">
                <Alert tone="info">
                  {formatMoney(remaining, bill.currency)} is still due on this table&apos;s bill.{" "}
                  <Link href={`${base}/bill`} className="font-semibold underline">
                    Pay another share
                  </Link>
                </Alert>
              </div>
            ) : (
              <p className="mt-1 max-w-xs font-display text-lg font-medium leading-snug text-ink-900">
                Thank you for dining with us! A member of staff will clear your table.
              </p>
            )}
          </>
        ) : status === "FAILED" ? (
          <>
            <StatusMark tone="danger">
              <Icon name="x" className="h-9 w-9" strokeWidth={2.5} />
            </StatusMark>
            <h1 className="font-display text-[1.75rem] font-semibold tracking-[-0.02em] text-ink-900">Payment not completed</h1>
            <p className="max-w-xs text-sm text-ink-700">You have not been charged. You can try again or ask a member of staff for help.</p>
            <Link
              href={`${base}/bill`}
              className="mt-2 inline-flex h-12 items-center gap-2 rounded-2xl bg-brand-600 px-6 font-semibold text-white shadow-glow transition-colors hover:bg-brand-700"
            >
              <Icon name="chevronLeft" className="h-4 w-4" strokeWidth={2.25} />
              Back to bill
            </Link>
          </>
        ) : (
          <>
            <StatusMark tone="warning">
              <Icon name="alert" className="h-9 w-9" strokeWidth={2} />
            </StatusMark>
            <h1 className="font-display text-[1.75rem] font-semibold tracking-[-0.02em] text-ink-900">We need to check this payment</h1>
            <p className="max-w-xs text-sm text-ink-700">A member of staff will help you shortly. Please don&apos;t pay again.</p>
          </>
        )}
      </div>
      {error && (
        <div className="w-full text-left">
          <Alert tone="warning">{error}</Alert>
        </div>
      )}
    </div>
  );
}

/** Decorative status emblem: icon in a soft double ring. */
function StatusMark({ tone, children }: { tone: "pending" | "success" | "danger" | "warning"; children: React.ReactNode }) {
  const map = {
    pending: "bg-white text-brand-600 ring-brand-100",
    success: "bg-gradient-to-br from-emerald-500 to-emerald-700 text-white ring-emerald-100 shadow-[0_12px_32px_-8px_rgb(4_120_87/0.5)]",
    danger: "bg-gradient-to-br from-red-500 to-red-700 text-white ring-red-100",
    warning: "bg-gradient-to-br from-amber-400 to-amber-600 text-white ring-amber-100",
  };
  return (
    <span aria-hidden={tone === "pending" ? undefined : "true"} className="relative mb-2 inline-flex animate-pop">
      <span className="absolute -inset-4 rounded-full bg-white/70 ring-1 ring-ink-200/60" />
      <span className={clsx("relative inline-flex h-20 w-20 items-center justify-center rounded-full ring-8", map[tone])}>{children}</span>
    </span>
  );
}
