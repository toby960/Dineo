"use client";

import clsx from "clsx";
import { useRouter } from "next/navigation";
import { useEffect, useMemo, useRef, useState } from "react";
import { Alert, Button, ConfirmDialog, Input, Segmented, Spinner, StatusBadge } from "@/components/ui";
import { api, ApiError } from "@/lib/api/client";
import type { CustomerBillOut as BillOut, PaymentCreatedOut, SplitOut } from "@/lib/api/types";
import { balanceDue } from "@/lib/billing";
import { customerError } from "@/lib/customer/errors";
import { clampTip, tipFor, withReturnPath } from "@/lib/customer/tips";
import { createIdempotentAction } from "@/lib/idempotency";
import { useLiveQuery } from "@/lib/live";
import { formatMoney, parseMoney } from "@/lib/money";
import { billStatus } from "@/lib/status";
import { CUSTOMER_SSE, useCustomer } from "../context";

type BillState = { kind: "bill"; bill: BillOut } | { kind: "preview"; bill: BillOut } | { kind: "unavailable" };

async function loadBill(signal: AbortSignal): Promise<BillState> {
  try {
    return { kind: "bill", bill: await api<BillOut>("/api/v1/customer/bill", { auth: "customer", signal }) };
  } catch (e) {
    if (!(e instanceof ApiError) || e.status !== 404) throw e;
  }
  try {
    return { kind: "preview", bill: await api<BillOut>("/api/v1/customer/bill/preview", { auth: "customer", signal }) };
  } catch (e) {
    if (e instanceof ApiError && e.status === 404) return { kind: "unavailable" };
    throw e;
  }
}

const DEFAULT_TIPS = [10, 15, 20];

export default function BillPage() {
  const { refreshInfo } = useCustomer();
  const q = useLiveQuery(loadBill, { sseUrl: CUSTOMER_SSE, fallbackMs: 10000 });
  const [confirmOpen, setConfirmOpen] = useState(false);
  const [requesting, setRequesting] = useState(false);
  const [requestError, setRequestError] = useState<string | null>(null);

  async function requestBill() {
    if (requesting) return;
    setRequesting(true);
    setRequestError(null);
    try {
      const bill = await api<BillOut>("/api/v1/customer/bill", { method: "POST", auth: "customer", body: {} });
      q.setData({ kind: "bill", bill });
      setConfirmOpen(false);
      void refreshInfo();
    } catch (e) {
      const c = customerError(e);
      setRequestError(`${c.title}. ${c.message}`);
    } finally {
      setRequesting(false);
    }
  }

  if (!q.data) {
    if (q.error) {
      const c = customerError(q.error);
      return (
        <div className="flex flex-col gap-3">
          <h1 className="text-lg font-semibold">Bill</h1>
          <Alert tone="warning">
            <strong>{c.title}.</strong> {c.message}
          </Alert>
          <Button variant="secondary" onClick={() => void q.refresh()}>
            Try again
          </Button>
        </div>
      );
    }
    return (
      <div className="flex justify-center py-16">
        <Spinner />
      </div>
    );
  }

  if (q.data.kind === "unavailable") {
    return (
      <div className="flex flex-col gap-3">
        <h1 className="text-lg font-semibold">Bill</h1>
        <Alert tone="info">The bill isn&apos;t available online right now. Please ask a member of staff when you&apos;re ready to pay.</Alert>
      </div>
    );
  }

  const { bill } = q.data;
  const isPreview = q.data.kind === "preview";
  return (
    <div className="flex flex-col gap-4">
      <div className="flex items-center justify-between">
        <h1 className="text-lg font-semibold">{isPreview ? "Bill preview" : "Your bill"}</h1>
        {!isPreview && bill.status && <StatusBadge meta={billStatus(bill.status)} />}
      </div>
      <BillSummary bill={bill} />
      {isPreview ? (
        bill.lines.length === 0 ? (
          <Alert tone="info">Nothing to pay yet — your bill will appear here once you&apos;ve ordered.</Alert>
        ) : (
          <>
            <p className="text-sm text-ink-700">When you&apos;re finished, request the bill to pay from your phone.</p>
            <Button size="lg" onClick={() => setConfirmOpen(true)}>
              Request bill
            </Button>
          </>
        )
      ) : bill.status === "SETTLED" || balanceDue(bill) === 0 ? (
        <Alert tone="success">
          <strong>Paid — thank you!</strong> A member of staff will clear your table shortly.
        </Alert>
      ) : bill.status === "VOID" ? (
        <Alert tone="info">This bill was closed by staff. Please ask a member of staff for help.</Alert>
      ) : (
        <PayPanel bill={bill} onChanged={() => void q.refresh()} />
      )}
      <ConfirmDialog
        open={confirmOpen}
        title="Request the bill?"
        confirmLabel="Request bill"
        busy={requesting}
        error={requestError}
        onConfirm={() => void requestBill()}
        onCancel={() => {
          setConfirmOpen(false);
          setRequestError(null);
        }}
      >
        <p>
          Once the bill is requested, <strong>no more orders can be placed</strong> from this table. Ask a member of staff if you
          want to add something later.
        </p>
      </ConfirmDialog>
    </div>
  );
}

function Row({ label, value, strong = false }: { label: string; value: string; strong?: boolean }) {
  return (
    <div className={clsx("flex justify-between gap-2", strong ? "text-base font-semibold" : "text-sm text-ink-700")}>
      <dt>{label}</dt>
      <dd>{value}</dd>
    </div>
  );
}

function BillSummary({ bill }: { bill: BillOut }) {
  const m = (v: number) => formatMoney(v, bill.currency);
  return (
    <div className="rounded-xl border border-ink-300/70 bg-white p-3 shadow-sm">
      <ul className="flex flex-col gap-1 border-b border-ink-100 pb-2 text-sm">
        {bill.lines.map((l, i) => (
          <li key={l.order_item_id ?? i} className="flex justify-between gap-2">
            <span>
              {l.quantity}× {l.name}
              {l.modifiers && l.modifiers.length > 0 && (
                <span className="block text-xs text-ink-500">{l.modifiers.map((x) => x.name).join(", ")}</span>
              )}
            </span>
            <span className="shrink-0">{m(l.line_total_minor)}</span>
          </li>
        ))}
      </ul>
      <dl className="flex flex-col gap-1 pt-2">
        <Row label="Subtotal" value={m(bill.subtotal_minor)} />
        {bill.discount_minor > 0 && <Row label="Discount" value={`−${m(bill.discount_minor)}`} />}
        {bill.service_charge_minor > 0 && <Row label="Service charge" value={m(bill.service_charge_minor)} />}
        <Row label={bill.tax_included ? "Tax (included)" : "Tax"} value={m(bill.tax_minor)} />
        <Row label="Total" value={m(bill.total_minor)} strong />
        {(bill.paid_minor ?? 0) > 0 && <Row label="Paid so far" value={m(bill.paid_minor ?? 0)} />}
        {(bill.paid_minor ?? 0) > 0 && <Row label="Balance due" value={m(balanceDue(bill))} strong />}
      </dl>
    </div>
  );
}

function PayPanel({ bill, onChanged }: { bill: BillOut; onChanged: () => void }) {
  const { base } = useCustomer();
  const router = useRouter();
  const id = bill.id;
  const balance = balanceDue(bill);
  const splitAllowed = bill.split_allowed !== false;
  const allowTips = bill.allow_tips !== false;
  const tipOptions = bill.tip_options_percent?.length ? bill.tip_options_percent : DEFAULT_TIPS;
  const allowCustomTip = bill.allow_custom_tip !== false;

  const [mode, setMode] = useState<"full" | "split">("full");
  const [parts, setParts] = useState(2);
  const [split, setSplit] = useState<SplitOut | null>(null);
  const [part, setPart] = useState(0);
  const [splitBusy, setSplitBusy] = useState(false);
  const [tipChoice, setTipChoice] = useState<string>("none");
  const [customTip, setCustomTip] = useState("");
  const [paying, setPaying] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const amount = useMemo(() => {
    if (mode === "split" && split) return Math.min(balance, split.allocations[part]?.amount_minor ?? 0);
    return balance;
  }, [mode, split, part, balance]);

  const customTipMinor = parseMoney(customTip || "0", bill.currency);
  const tip =
    tipChoice === "none"
      ? 0
      : tipChoice === "custom"
        ? clampTip(customTipMinor ?? 0, amount)
        : clampTip(tipFor(amount, Number(tipChoice)), amount);
  const customInvalid = tipChoice === "custom" && (customTipMinor === null || customTipMinor > amount);

  // One Idempotency-Key per payment attempt; reused on retry, renewed when amount/tip change.
  const action = useRef(
    createIdempotentAction((key: string, body: { bill_id: string; amount_minor: number; tip_minor: number }) =>
      api<PaymentCreatedOut>("/api/v1/customer/payments", { method: "POST", auth: "customer", body, idempotencyKey: key }),
    ),
  );
  useEffect(() => action.current.reset(), [id, amount, tip]);

  async function doSplit() {
    if (splitBusy) return;
    setSplitBusy(true);
    setError(null);
    try {
      const s = await api<SplitOut>("/api/v1/customer/bill/split", { method: "POST", auth: "customer", body: { mode: "equal", parts } });
      setSplit(s);
      setPart(0);
    } catch (e) {
      const c = customerError(e);
      setError(`${c.title}. ${c.message}`);
    } finally {
      setSplitBusy(false);
    }
  }

  async function pay() {
    if (!id || amount <= 0 || customInvalid) return;
    setPaying(true);
    setError(null);
    try {
      const p = await action.current.run({ bill_id: id, amount_minor: amount, tip_minor: tip });
      const statusPath = `${base}/payment/${p.payment_id}`;
      if (p.redirect_url) window.location.assign(withReturnPath(p.redirect_url, statusPath, window.location.origin));
      else router.push(statusPath);
    } catch (e) {
      const c = customerError(e);
      setError(`${c.title}. ${c.message}`);
      if (e instanceof ApiError && (e.code === "AMOUNT_EXCEEDS_BALANCE" || e.code === "BILL_NOT_PAYABLE")) onChanged();
      setPaying(false);
    }
  }

  const m = (v: number) => formatMoney(v, bill.currency);
  return (
    <div className="flex flex-col gap-4">
      {splitAllowed && (
        <section aria-labelledby="split-h" className="flex flex-col gap-2">
          <h2 id="split-h" className="font-medium">
            How would you like to pay?
          </h2>
          <Segmented
            label="Payment split"
            value={mode}
            onChange={(v) => setMode(v)}
            options={[
              { value: "full", label: `Full balance (${m(balance)})` },
              { value: "split", label: "Split equally" },
            ]}
          />
          {mode === "split" && (
            <div className="flex flex-col gap-2 rounded-xl bg-white p-3">
              <div className="flex items-end gap-2">
                <div className="flex flex-col gap-1">
                  <label htmlFor="parts" className="text-sm font-medium">
                    Number of people
                  </label>
                  <Input
                    id="parts"
                    type="number"
                    inputMode="numeric"
                    min={2}
                    max={20}
                    value={parts}
                    onChange={(e) => setParts(Math.max(2, Math.min(20, Number(e.target.value) || 2)))}
                    className="w-24"
                  />
                </div>
                <Button variant="secondary" onClick={() => void doSplit()} loading={splitBusy}>
                  Split bill
                </Button>
              </div>
              {split && (
                <fieldset className="flex flex-col gap-1">
                  <legend className="mb-1 text-sm text-ink-700">Choose the share you&apos;re paying</legend>
                  {split.allocations.map((a, i) => (
                    <label key={a.part ?? i} className="flex min-h-11 items-center gap-3 rounded-lg border border-ink-300 px-3">
                      <input type="radio" name="share" checked={part === i} onChange={() => setPart(i)} className="accent-brand-600" />
                      <span className="flex-1 text-sm">Share {i + 1}</span>
                      <span className="text-sm font-medium">{m(a.amount_minor)}</span>
                    </label>
                  ))}
                </fieldset>
              )}
            </div>
          )}
        </section>
      )}

      {allowTips && (
        <section aria-labelledby="tip-h" className="flex flex-col gap-2">
          <h2 id="tip-h" className="font-medium">
            Add a tip? <span className="text-sm font-normal text-ink-500">(optional)</span>
          </h2>
          <Segmented
            label="Tip"
            value={tipChoice}
            onChange={setTipChoice}
            options={[
              { value: "none", label: "No tip" },
              ...tipOptions.map((p) => ({ value: String(p), label: `${p}%` })),
              ...(allowCustomTip ? [{ value: "custom", label: "Custom" }] : []),
            ]}
          />
          {tipChoice === "custom" && (
            <div className="flex flex-col gap-1">
              <label htmlFor="custom-tip" className="text-sm font-medium">
                Tip amount
              </label>
              <Input
                id="custom-tip"
                inputMode="decimal"
                placeholder="0.00"
                value={customTip}
                onChange={(e) => setCustomTip(e.target.value)}
                aria-invalid={customInvalid || undefined}
                className="w-32"
              />
              {customInvalid && <p className="text-xs text-red-700">Enter an amount up to {m(amount)}.</p>}
            </div>
          )}
        </section>
      )}

      <dl className="flex flex-col gap-1 rounded-xl bg-white p-3">
        <Row label="Amount" value={m(amount)} />
        {tip > 0 && <Row label="Tip" value={m(tip)} />}
        <Row label="You pay" value={m(amount + tip)} strong />
      </dl>

      <div aria-live="assertive">{error && <Alert>{error}</Alert>}</div>
      <Button
        size="lg"
        onClick={() => void pay()}
        loading={paying}
        disabled={amount <= 0 || customInvalid || (mode === "split" && !split)}
      >
        Pay {m(amount + tip)}
      </Button>
      <p className="text-center text-xs text-ink-500">
        You&apos;ll be taken to our secure payment provider. We never see or store your card details.
      </p>
    </div>
  );
}
