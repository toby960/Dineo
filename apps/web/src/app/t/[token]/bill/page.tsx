"use client";

import clsx from "clsx";
import { useRouter } from "next/navigation";
import { useEffect, useMemo, useRef, useState } from "react";
import { Alert, Button, ConfirmDialog, Icon, Input, Segmented, Skeleton, Spinner, StatusBadge } from "@/components/ui";
import { api, ApiError } from "@/lib/api/client";
import type { CustomerBillOut as BillOut, PaymentCreatedOut, SplitOut } from "@/lib/api/types";
import { balanceDue } from "@/lib/billing";
import { customerError } from "@/lib/customer/errors";
import { effectiveTip, normalizeSplitParts, parseSplitParts, tipFor, withReturnPath } from "@/lib/customer/tips";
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
        <div className="flex flex-col gap-4">
          <h1 className="font-display text-[1.75rem] font-semibold tracking-[-0.02em] text-ink-900">Bill</h1>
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
      <div className="flex flex-col gap-4">
        <div className="flex justify-center text-brand-600">
          <Spinner />
        </div>
        <Skeleton className="h-72 w-full rounded-2xl" />
      </div>
    );
  }

  if (q.data.kind === "unavailable") {
    return (
      <div className="flex flex-col gap-4">
        <h1 className="font-display text-[1.75rem] font-semibold tracking-[-0.02em] text-ink-900">Bill</h1>
        <Alert tone="info">The bill isn&apos;t available online right now. Please ask a member of staff when you&apos;re ready to pay.</Alert>
      </div>
    );
  }

  const { bill } = q.data;
  const isPreview = q.data.kind === "preview";
  return (
    <div className="flex flex-col gap-5">
      <div className="flex items-end justify-between gap-3">
        <div>
          <p className="text-[11px] font-semibold uppercase tracking-[0.16em] text-brand-700">{isPreview ? "Running total" : bill.status === "SETTLED" || balanceDue(bill) === 0 ? "Paid" : bill.status === "VOID" ? "Closed" : "Ready to settle"}</p>
          <h1 className="mt-1 font-display text-[1.75rem] font-semibold tracking-[-0.02em] text-ink-900">{isPreview ? "Bill preview" : "Your bill"}</h1>
        </div>
        {!isPreview && bill.status && (
          <div className="pb-1.5">
            <StatusBadge meta={billStatus(bill.status)} />
          </div>
        )}
      </div>
      <BillSummary bill={bill} />
      {isPreview ? (
        bill.lines.length === 0 ? (
          <Alert tone="info">Nothing to pay yet — your bill will appear here once you&apos;ve ordered.</Alert>
        ) : (
          <>
            <p className="flex items-start gap-2 text-sm text-ink-700">
              <Icon name="info" className="mt-0.5 h-4 w-4 text-ink-500" />
              When you&apos;re finished, request the bill to pay from your phone.
            </p>
            <Button size="lg" className="h-14 rounded-2xl shadow-glow" onClick={() => setConfirmOpen(true)}>
              <Icon name="receipt" className="h-5 w-5" />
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
    <div className={clsx("flex items-baseline justify-between gap-3", strong ? "text-ink-900" : "text-sm text-ink-600")}>
      <dt className={clsx(strong && "text-sm font-semibold uppercase tracking-wider")}>{label}</dt>
      <dd className={clsx("tabular", strong ? "font-display text-2xl font-semibold tracking-[-0.02em]" : "font-medium text-ink-800")}>{value}</dd>
    </div>
  );
}

function BillSummary({ bill }: { bill: BillOut }) {
  const { session } = useCustomer();
  const m = (v: number) => formatMoney(v, bill.currency);
  const paid = (bill.paid_minor ?? 0) > 0;
  return (
    <div className="relative overflow-hidden rounded-2xl border border-ink-200 bg-white shadow-card">
      <div aria-hidden="true" className="h-1.5 bg-gradient-to-r from-brand-700 via-brand-500 to-gold-400" />
      <div className="flex items-center gap-3 px-5 pb-3 pt-4">
        <span aria-hidden="true" className="inline-flex h-10 w-10 items-center justify-center rounded-xl bg-ink-900 text-gold-300">
          <Icon name="receipt" className="h-5 w-5" />
        </span>
        <div className="min-w-0">
          <p className="truncate font-display text-base font-semibold text-ink-900">{session.location_name}</p>
          <p className="text-xs text-ink-500">Itemised receipt</p>
        </div>
      </div>
      <ul className="tabular mx-5 flex flex-col gap-2.5 border-y border-dashed border-ink-300 py-3.5 text-sm">
        {bill.lines.map((l, i) => (
          <li key={l.order_item_id ?? i} className="flex justify-between gap-3">
            <span className="min-w-0 text-ink-900">
              <span className="font-semibold text-ink-600">{l.quantity}×</span> {l.name}
              {l.modifiers && l.modifiers.length > 0 && (
                <span className="block text-xs text-ink-500">{l.modifiers.map((x) => x.name).join(", ")}</span>
              )}
            </span>
            <span className="shrink-0 font-medium text-ink-900">{m(l.line_total_minor)}</span>
          </li>
        ))}
        {bill.lines.length === 0 && <li className="text-ink-500">No items yet</li>}
      </ul>
      <dl className="flex flex-col gap-1.5 px-5 pb-4 pt-3.5">
        <Row label="Subtotal" value={m(bill.subtotal_minor)} />
        {bill.discount_minor > 0 && <Row label="Discount" value={`−${m(bill.discount_minor)}`} />}
        {bill.service_charge_minor > 0 && <Row label="Service charge" value={m(bill.service_charge_minor)} />}
        <Row label={bill.tax_included ? "Tax (included)" : "Tax"} value={m(bill.tax_minor)} />
        <div className="my-1.5 border-t border-dashed border-ink-300" />
        <Row label="Total" value={m(bill.total_minor)} strong />
        {paid && <Row label="Paid so far" value={m(bill.paid_minor ?? 0)} />}
        {paid && <Row label="Balance due" value={m(balanceDue(bill))} strong />}
      </dl>
      <div
        aria-hidden="true"
        className="h-3 bg-[radial-gradient(circle_at_8px_12px,var(--color-ink-50)_6px,transparent_6.5px)] bg-[length:16px_12px] bg-repeat-x"
      />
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
  const [partsRaw, setPartsRaw] = useState("2");
  const parts = parseSplitParts(partsRaw);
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
  const { tip, customInvalid } = effectiveTip(tipChoice, amount, customTipMinor);

  // One Idempotency-Key per payment attempt; reused on retry, renewed when amount/tip change.
  const action = useRef(
    createIdempotentAction((key: string, body: { bill_id: string; amount_minor: number; tip_minor: number }) =>
      api<PaymentCreatedOut>("/api/v1/customer/payments", { method: "POST", auth: "customer", body, idempotencyKey: key }),
    ),
  );
  useEffect(() => action.current.reset(), [id, amount, tip]);

  async function doSplit() {
    if (splitBusy || parts === null) return;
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
        <section aria-labelledby="split-h" className="flex flex-col gap-2.5">
          <h2 id="split-h" className="font-semibold tracking-[-0.01em] text-ink-900">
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
            <div className="flex flex-col gap-3 rounded-2xl border border-ink-200 bg-white p-4 shadow-card">
              <div className="flex items-end gap-2">
                <div className="flex flex-col gap-1">
                  <label htmlFor="parts" className="text-[13px] font-semibold text-ink-700">
                    Number of people
                  </label>
                  <Input
                    id="parts"
                    type="number"
                    inputMode="numeric"
                    min={2}
                    max={20}
                    step={1}
                    value={partsRaw}
                    onChange={(e) => {
                      setPartsRaw(e.target.value);
                      setSplit(null);
                    }}
                    onBlur={() => setPartsRaw(String(normalizeSplitParts(partsRaw)))}
                    aria-invalid={parts === null || undefined}
                    aria-describedby="parts-hint"
                    className="w-24"
                  />
                  <span id="parts-hint" className={parts === null ? "text-xs text-red-700" : "sr-only"}>
                    Enter a whole number from 2 to 20.
                  </span>
                </div>
                <Button variant="secondary" onClick={() => void doSplit()} loading={splitBusy} disabled={parts === null}>
                  Split bill
                </Button>
              </div>
              {split && (
                <fieldset className="flex flex-col gap-1">
                  <legend className="mb-1 text-sm text-ink-700">Choose the share you&apos;re paying</legend>
                  {split.allocations.map((a, i) => (
                    <label
                      key={a.part ?? i}
                      className={clsx(
                        "flex min-h-12 cursor-pointer items-center gap-3 rounded-xl border px-3.5 transition-all",
                        part === i ? "border-brand-500 bg-brand-50 ring-2 ring-brand-500/15" : "border-ink-200 bg-white hover:border-ink-300",
                      )}
                    >
                      <input type="radio" name="share" checked={part === i} onChange={() => setPart(i)} className="h-[18px] w-[18px] accent-brand-600" />
                      <span className={clsx("flex-1 text-sm", part === i ? "font-semibold text-ink-900" : "text-ink-800")}>Share {i + 1}</span>
                      <span className="tabular text-sm font-semibold text-ink-900">{m(a.amount_minor)}</span>
                    </label>
                  ))}
                </fieldset>
              )}
            </div>
          )}
        </section>
      )}

      {allowTips && (
        <section aria-labelledby="tip-h" className="flex flex-col gap-2.5">
          <h2 id="tip-h" className="font-semibold tracking-[-0.01em] text-ink-900">
            Add a tip? <span className="text-sm font-normal text-ink-500">(optional)</span>
          </h2>
          <div
            role="group"
            aria-label="Tip"
            className="grid gap-2"
            style={{ gridTemplateColumns: `repeat(${tipOptions.length + 1 + (allowCustomTip ? 1 : 0)}, minmax(0, 1fr))` }}
          >
            {[
              { value: "none", label: "No tip", hint: "—" },
              ...tipOptions.map((p) => ({ value: String(p), label: `${p}%`, hint: m(tipFor(amount, p)) })),
              ...(allowCustomTip ? [{ value: "custom", label: "Custom", hint: "Amount" }] : []),
            ].map((o) => {
              const on = tipChoice === o.value;
              return (
                <button
                  key={o.value}
                  type="button"
                  aria-pressed={on}
                  onClick={() => setTipChoice(o.value)}
                  className={clsx(
                    "flex min-h-16 min-w-0 flex-col items-center justify-center gap-0.5 rounded-2xl border px-1 py-2 transition-all active:scale-[0.98]",
                    on
                      ? "border-ink-900 bg-ink-900 text-white shadow-lift"
                      : "border-ink-200 bg-white text-ink-900 shadow-xs hover:-translate-y-0.5 hover:border-ink-300",
                  )}
                >
                  <span className="text-sm font-semibold">{o.label}</span>
                  <span aria-hidden="true" className={clsx("tabular max-w-full truncate text-[11px] font-medium", on ? "text-ink-300" : "text-ink-500")}>
                    {o.hint}
                  </span>
                </button>
              );
            })}
          </div>
          {tipChoice === "custom" && (
            <div className="flex flex-col gap-1">
              <label htmlFor="custom-tip" className="text-[13px] font-semibold text-ink-700">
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

      <dl className="flex flex-col gap-1.5 rounded-2xl border border-ink-200 bg-white p-4 shadow-card">
        <Row label="Amount" value={m(amount)} />
        {tip > 0 && <Row label="Tip" value={m(tip)} />}
        <div className="my-1 border-t border-dashed border-ink-300" />
        <Row label="You pay" value={m(amount + tip)} strong />
      </dl>

      <div aria-live="assertive">{error && <Alert>{error}</Alert>}</div>
      <Button
        size="lg"
        className="tabular h-14 rounded-2xl text-base shadow-glow"
        onClick={() => void pay()}
        loading={paying}
        disabled={amount <= 0 || customInvalid || (mode === "split" && !split)}
      >
        {!paying && <Icon name="lock" className="h-[18px] w-[18px]" />}
        Pay {m(amount + tip)}
      </Button>
      <p className="flex items-start justify-center gap-1.5 px-2 text-xs text-ink-500">
        <Icon name="shield" className="mt-px h-3.5 w-3.5 shrink-0" />
        You&apos;ll be taken to our secure payment provider. We never see or store your card details.
      </p>
    </div>
  );
}
