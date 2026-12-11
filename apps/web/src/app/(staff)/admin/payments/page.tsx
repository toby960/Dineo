"use client";

import { useState } from "react";
import { Alert, Button, Card, Field, Icon, Input, Modal, PageHeader, Select, StatusBadge, Table } from "@/components/ui";
import { api, newIdempotencyKey } from "@/lib/api/client";
import type { PaymentDetailOut, PaymentOut, PaymentPage, ReconciliationOut, SettingsOut } from "@/lib/api/types";
import type { BillOut } from "@/lib/api/types";
import { balanceDue } from "@/lib/billing";
import { formatMoney, parseMoney } from "@/lib/money";
import { useStaff } from "@/lib/staff/context";
import { humanize, initiatorLabel, paymentStatus } from "@/lib/status";
import { useAction } from "@/lib/useAction";
import { FLUSH_TABLE, formatDateTime, IconTile, LoadState, minorToInput, Section, todayIn, useLoad } from "../_shared";

const PAGE = 50;
const STATUSES = ["", "PENDING", "SUCCEEDED", "FAILED", "EXCEPTION", "PARTIALLY_REFUNDED", "REFUNDED"];

export default function PaymentsPage() {
  const { loc, location, can } = useStaff();
  const [status, setStatus] = useState("");
  const [offset, setOffset] = useState(0);
  const settings = useLoad<SettingsOut | null>((signal) => api<SettingsOut>(loc("/settings"), { signal }).catch(() => null), [location.id]);
  const tz = settings.data?.settings.timezone;
  const list = useLoad<PaymentPage>(
    (signal) => {
      const q = new URLSearchParams({ limit: String(PAGE), offset: String(offset) });
      if (status) q.set("status", status);
      return api<PaymentPage>(loc(`/payments?${q}`), { signal });
    },
    [location.id, status, offset],
  );
  const [detailId, setDetailId] = useState<string | null>(null);
  const [manual, setManual] = useState(false);

  return (
    <div>
      <PageHeader
        eyebrow="Money"
        title="Payments"
        subtitle="Online payments are confirmed only by verified provider webhooks."
        actions={
          can("payments.record_manual") && (
            <Button variant="secondary" onClick={() => setManual(true)}>
              <Icon name="coins" className="h-4 w-4" />
              Record cash / terminal payment
            </Button>
          )
        }
      />
      <div className="mb-4 flex flex-wrap items-end justify-between gap-3 rounded-2xl border border-ink-200 bg-white p-4 shadow-card">
        <div className="flex flex-wrap items-end gap-3">
          <Field label="Status">
            {(id) => (
              <Select
                id={id}
                className="w-56"
                value={status}
                onChange={(e) => {
                  setStatus(e.target.value);
                  setOffset(0);
                }}
              >
                {STATUSES.map((s) => (
                  <option key={s} value={s}>
                    {s ? paymentStatus(s).label : "All statuses"}
                  </option>
                ))}
              </Select>
            )}
          </Field>
          <Button variant="secondary" className="h-11" onClick={list.reload}>
            <Icon name="refresh" className="h-4 w-4" />
            Refresh
          </Button>
        </div>
      </div>
      {/* An error must not leave the previous filter's rows on screen as if they matched. */}
      {!list.data || list.error ? (
        <LoadState loading={list.loading} error={list.error} />
      ) : (
        <div className="overflow-hidden rounded-2xl border border-ink-200 bg-white shadow-card">
          <Table className={FLUSH_TABLE}>
            <thead>
              <tr>
                <th scope="col">Created</th>
                <th scope="col">Status</th>
                <th scope="col">Method</th>
                <th scope="col" className="text-right">Amount</th>
                <th scope="col" className="text-right">Tip</th>
                <th scope="col" className="text-right">Refunded</th>
                <th scope="col"><span className="sr-only">Actions</span></th>
              </tr>
            </thead>
            <tbody>
              {list.data.items.length === 0 && (
                <tr>
                  <td colSpan={7} className="py-12 text-center text-ink-500">
                    <span className="flex flex-col items-center gap-2">
                      <IconTile icon="receipt" className="h-10 w-10" />
                      No payments found.
                    </span>
                  </td>
                </tr>
              )}
              {list.data.items.map((p) => (
                <tr key={p.payment_id}>
                  <td className="whitespace-nowrap text-ink-700">{formatDateTime(p.created_at, tz)}</td>
                  <td>
                    <StatusBadge meta={paymentStatus(p.status)} />
                  </td>
                  <td>
                    <span className="flex items-center gap-2.5">
                      <IconTile icon={p.method === "cash" ? "coins" : "card"} className="h-8 w-8" />
                      <span className="leading-tight">
                        <span className="block font-medium text-ink-900">{humanize(p.method)}</span>{" "}
                        <span className="text-xs text-ink-500">({p.provider})</span>
                      </span>
                    </span>
                  </td>
                  <td className="text-right font-semibold text-ink-900">{formatMoney(p.amount_minor, p.currency)}</td>
                  <td className="text-right text-ink-700">{formatMoney(p.tip_minor, p.currency)}</td>
                  <td className="text-right text-ink-700">{p.refunded_minor ? formatMoney(p.refunded_minor, p.currency) : "—"}</td>
                  <td className="text-right">
                    <Button size="sm" variant="ghost" onClick={() => setDetailId(p.payment_id)}>
                      Details
                      <Icon name="chevronRight" className="h-3.5 w-3.5" strokeWidth={2} />
                    </Button>
                  </td>
                </tr>
              ))}
            </tbody>
          </Table>
          <div className="flex items-center justify-between gap-3 border-t border-ink-100 bg-ink-50/60 px-4 py-3 text-sm text-ink-500">
            <span className="tabular">
              {list.data.total === 0 ? "0" : `${offset + 1}–${Math.min(offset + PAGE, list.data.total)}`} of {list.data.total}
            </span>
            <div className="flex gap-2">
              <Button size="sm" variant="secondary" disabled={offset === 0} onClick={() => setOffset(Math.max(0, offset - PAGE))}>
                <Icon name="chevronLeft" className="h-3.5 w-3.5" strokeWidth={2} />
                Previous
              </Button>
              <Button size="sm" variant="secondary" disabled={offset + PAGE >= list.data.total} onClick={() => setOffset(offset + PAGE)}>
                Next
                <Icon name="chevronRight" className="h-3.5 w-3.5" strokeWidth={2} />
              </Button>
            </div>
          </div>
        </div>
      )}

      {can("payments.read") && <Reconciliation tz={tz} currency={settings.data?.settings.currency ?? "USD"} />}

      {detailId && (
        <PaymentDetail
          id={detailId}
          tz={tz}
          onClose={() => setDetailId(null)}
          onChanged={list.reload}
        />
      )}
      {manual && (
        <ManualPayment
          currency={settings.data?.settings.currency ?? "USD"}
          onClose={() => setManual(false)}
          onDone={() => {
            setManual(false);
            list.reload();
          }}
        />
      )}
    </div>
  );
}

function PaymentDetail({ id, tz, onClose, onChanged }: { id: string; tz?: string; onClose: () => void; onChanged: () => void }) {
  const { loc, can, me } = useStaff();
  const { data, error, loading, reload } = useLoad<PaymentDetailOut & { bill: BillOut | null }>(
    async (signal) => {
      const p = await api<PaymentDetailOut>(loc(`/payments/${id}`), { signal });
      // Bill context (table label, total) is a friendly substitute for the raw bill ID.
      const bill = await api<BillOut>(loc(`/bills/${p.bill_id}`), { signal }).catch(() => null);
      return { ...p, bill };
    },
    [id],
  );
  const [refunding, setRefunding] = useState(false);
  const p = data;
  const refundable = p ? p.amount_minor + p.tip_minor - p.refunded_minor : 0;
  const canRefund = can("payments.refund") && p && ["SUCCEEDED", "PARTIALLY_REFUNDED"].includes(p.status) && refundable > 0;

  return (
    <Modal
      open
      onClose={onClose}
      title="Payment details"
      size="lg"
      footer={
        canRefund && (
          <Button variant="danger" onClick={() => setRefunding(true)}>
            Refund…
          </Button>
        )
      }
    >
      {!p ? (
        <LoadState loading={loading} error={error} />
      ) : (
        <div className="flex flex-col gap-5 text-sm">
          <div className="flex flex-wrap items-center justify-between gap-4 rounded-2xl bg-gradient-to-br from-ink-50 to-white px-5 py-4 ring-1 ring-inset ring-ink-200">
            <div className="flex items-center gap-3">
              <IconTile icon={p.method === "cash" ? "coins" : "card"} tone="brand" className="h-11 w-11" />
              <div>
                <p className="text-xs font-semibold uppercase tracking-wider text-ink-500">Total charged</p>
                <p className="tabular text-2xl font-semibold tracking-[-0.02em] text-ink-900">
                  {formatMoney(p.amount_minor + p.tip_minor, p.currency)}
                </p>
              </div>
            </div>
            <div className="flex items-center gap-2">
              <span className="sr-only">Status:</span>
              <StatusBadge meta={paymentStatus(p.status)} />
            </div>
          </div>
          <dl className="grid gap-x-8 sm:grid-cols-2">
            <Item label="Amount (applied to bill)">{formatMoney(p.amount_minor, p.currency)}</Item>
            <Item label="Tip">{formatMoney(p.tip_minor, p.currency)}</Item>
            <Item label="Refunded">{formatMoney(p.refunded_minor, p.currency)}</Item>
            <Item label="Method">{humanize(p.method)}</Item>
            <Item label="Provider">{p.provider}</Item>
            <Item label="Provider reference">
              <span className="break-all font-mono text-xs">{p.provider_reference ?? "—"}</span>
            </Item>
            <Item label="Bill">
              {p.bill
                ? `${p.bill.table_label ? `Table ${p.bill.table_label}` : "Bill"} · total ${formatMoney(p.bill.total_minor, p.bill.currency)}`
                : "—"}
            </Item>
            <Item label="Initiated by">{initiatorLabel(p.initiated_by_type, p.initiated_by_id, me.user_id)}</Item>
            <Item label="Created">{formatDateTime(p.created_at, tz)}</Item>
            <Item label="Succeeded">{formatDateTime(p.succeeded_at, tz)}</Item>
            <Item label="Failed">{p.failed_at ? `${formatDateTime(p.failed_at, tz)} (${p.failure_reason ?? "unknown"})` : "—"}</Item>
          </dl>
          <div>
            <h3 className="mb-2 flex items-center gap-2 text-xs font-semibold uppercase tracking-wider text-ink-500">
              <Icon name="history" className="h-3.5 w-3.5 text-brand-600" strokeWidth={2} />
              Refunds
            </h3>
            {p.refunds.length === 0 ? (
              <p className="rounded-xl border border-dashed border-ink-300 px-4 py-3 text-ink-500">No refunds.</p>
            ) : (
              <Table>
                <thead>
                  <tr>
                    <th scope="col">Requested</th>
                    <th scope="col">Status</th>
                    <th scope="col" className="text-right">Amount</th>
                    <th scope="col">Reason</th>
                  </tr>
                </thead>
                <tbody>
                  {p.refunds.map((r) => (
                    <tr key={r.refund_id}>
                      <td className="whitespace-nowrap">{formatDateTime(r.created_at, tz)}</td>
                      <td>
                        <StatusBadge meta={paymentStatus(r.status)} />
                        {r.failure_reason && <span className="ml-1 text-xs text-ink-500">{r.failure_reason}</span>}
                      </td>
                      <td className="text-right font-semibold">{formatMoney(r.amount_minor, p.currency)}</td>
                      <td className="[overflow-wrap:anywhere]">{r.reason}</td>
                    </tr>
                  ))}
                </tbody>
              </Table>
            )}
          </div>
        </div>
      )}
      {refunding && p && (
        <RefundDialog
          payment={p}
          refundable={refundable}
          onClose={() => setRefunding(false)}
          onDone={() => {
            setRefunding(false);
            reload();
            onChanged();
          }}
        />
      )}
    </Modal>
  );
}

function Item({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div className="flex items-baseline justify-between gap-4 border-b border-dashed border-ink-200 py-2.5">
      <dt className="shrink-0 text-ink-500">{label}</dt>
      <dd className="tabular min-w-0 text-right font-medium text-ink-900 [overflow-wrap:anywhere]">{children}</dd>
    </div>
  );
}

function RefundDialog({ payment, refundable, onClose, onDone }: { payment: PaymentDetailOut; refundable: number; onClose: () => void; onDone: () => void }) {
  const { loc } = useStaff();
  // One key per dialog: retries after a timeout reuse it, so the refund is never doubled.
  const [key] = useState(newIdempotencyKey);
  const [amount, setAmount] = useState(minorToInput(refundable, payment.currency));
  const [reason, setReason] = useState("");
  const [confirming, setConfirming] = useState(false);
  const action = useAction();
  const minor = parseMoney(amount, payment.currency);
  const amountError = amount && (minor === null || minor <= 0 || minor > refundable) ? `Enter up to ${formatMoney(refundable, payment.currency)}` : null;
  const valid = minor !== null && minor > 0 && minor <= refundable && reason.trim().length > 0;

  async function submit() {
    const ok = await action.run("refund", () =>
      api(loc(`/payments/${payment.payment_id}/refunds`), {
        method: "POST",
        body: { amount_minor: minor, reason: reason.trim() },
        idempotencyKey: key,
      }).then(() => true),
    );
    if (ok) onDone();
  }

  return (
    <Modal
      open
      onClose={onClose}
      title="Refund payment"
      size="sm"
      footer={
        confirming ? (
          <>
            <Button variant="secondary" onClick={() => setConfirming(false)} disabled={action.busy === "refund"}>
              Back
            </Button>
            <Button variant="danger" loading={action.busy === "refund"} onClick={() => void submit()}>
              Confirm refund of {minor !== null ? formatMoney(minor, payment.currency) : ""}
            </Button>
          </>
        ) : (
          <>
            <Button variant="secondary" onClick={onClose}>
              Cancel
            </Button>
            <Button variant="danger" disabled={!valid} onClick={() => setConfirming(true)}>
              Continue
            </Button>
          </>
        )
      }
    >
      <div className="flex flex-col gap-3">
        <p className="text-sm text-ink-700">
          Refundable: <strong>{formatMoney(refundable, payment.currency)}</strong> (includes tip). Refunds are recorded in the audit log.
        </p>
        <Field label={`Amount (${payment.currency})`} error={amountError}>
          {(id) => <Input id={id} inputMode="decimal" value={amount} disabled={confirming} onChange={(e) => setAmount(e.target.value)} />}
        </Field>
        <Field label="Reason">
          {(id) => <Input id={id} value={reason} disabled={confirming} maxLength={500} onChange={(e) => setReason(e.target.value)} />}
        </Field>
        {confirming && <Alert tone="warning">This sends money back to the guest and cannot be undone.</Alert>}
        {action.error && <Alert>{action.error}</Alert>}
      </div>
    </Modal>
  );
}

function ManualPayment({ currency, onClose, onDone }: { currency: string; onClose: () => void; onDone: () => void }) {
  const { loc } = useStaff();
  const [key] = useState(newIdempotencyKey);
  const bills = useLoad<BillOut[] | null>(
    (signal) =>
      api<BillOut[] | { items: BillOut[] }>(loc("/bills?status=OPEN,PARTIALLY_PAID&limit=200"), { signal })
        .then((r) => (Array.isArray(r) ? r : r.items))
        .catch(() => null),
    [],
  );
  const [billIdInput, setBillIdInput] = useState("");
  const [amount, setAmount] = useState("");
  const [tip, setTip] = useState("0");
  const [method, setMethod] = useState<"cash" | "external_terminal">("cash");
  const [confirming, setConfirming] = useState(false);
  const [done, setDone] = useState<PaymentOut | null>(null);
  const action = useAction();
  const amountMinor = parseMoney(amount, currency);
  const tipMinor = parseMoney(tip || "0", currency);
  const uuidOk = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(billIdInput.trim());
  const valid = uuidOk && amountMinor !== null && amountMinor > 0 && tipMinor !== null && tipMinor <= amountMinor;
  const openBills = bills.data ?? [];

  async function submit() {
    const res = await action.run("manual", () =>
      api<PaymentOut>(loc(`/bills/${billIdInput.trim()}/manual-payments`), {
        method: "POST",
        body: { amount_minor: amountMinor, tip_minor: tipMinor, method },
        idempotencyKey: key,
      }),
    );
    if (res) setDone(res);
  }

  return (
    <Modal
      open
      onClose={done ? onDone : onClose}
      title="Record cash / card-terminal payment"
      footer={
        done ? (
          <Button onClick={onDone}>Done</Button>
        ) : confirming ? (
          <>
            <Button variant="secondary" onClick={() => setConfirming(false)} disabled={action.busy === "manual"}>
              Back
            </Button>
            <Button loading={action.busy === "manual"} onClick={() => void submit()}>
              Confirm payment received
            </Button>
          </>
        ) : (
          <>
            <Button variant="secondary" onClick={onClose}>
              Cancel
            </Button>
            <Button disabled={!valid} onClick={() => setConfirming(true)}>
              Continue
            </Button>
          </>
        )
      }
    >
      {done ? (
        <Alert tone="success">
          Recorded {formatMoney(done.amount_minor + done.tip_minor, done.currency)} ({humanize(done.method)}). The bill balance updates
          shortly.
        </Alert>
      ) : (
        <div className="flex flex-col gap-3">
          <p className="text-sm text-ink-700">
            Use when the guest paid in cash or on an external card terminal (e.g. the online provider is down). Recorded immediately
            and audited.
          </p>
          {openBills.length > 0 ? (
            <Field label="Open bill">
              {(id) => (
                <Select
                  id={id}
                  value={billIdInput}
                  disabled={confirming}
                  onChange={(e) => {
                    setBillIdInput(e.target.value);
                    const b = openBills.find((x) => x.id === e.target.value);
                    if (b) setAmount(minorToInput(balanceDue(b), currency));
                  }}
                >
                  <option value="">Choose a bill…</option>
                  {openBills.map((b) => (
                    <option key={b.id ?? ""} value={b.id ?? ""}>
                      {(b as BillOut & { table_label?: string }).table_label ?? "Bill"} — balance {formatMoney(balanceDue(b), b.currency)}
                      {b.status === "PARTIALLY_PAID" ? " (part paid)" : ""}
                    </option>
                  ))}
                </Select>
              )}
            </Field>
          ) : (
            <Field label="Bill ID" hint="Open bills list is unavailable; paste the bill ID." error={billIdInput && !uuidOk ? "Not a valid ID" : null}>
              {(id) => <Input id={id} value={billIdInput} disabled={confirming} onChange={(e) => setBillIdInput(e.target.value)} />}
            </Field>
          )}
          <div className="grid grid-cols-2 gap-3">
            <Field label={`Amount for bill (${currency})`} error={amount && (amountMinor === null || amountMinor <= 0) ? "Enter an amount" : null}>
              {(id) => <Input id={id} inputMode="decimal" value={amount} disabled={confirming} onChange={(e) => setAmount(e.target.value)} />}
            </Field>
            <Field label={`Tip (${currency})`} error={tipMinor === null || (amountMinor !== null && tipMinor > amountMinor) ? "Tip must be ≤ amount" : null}>
              {(id) => <Input id={id} inputMode="decimal" value={tip} disabled={confirming} onChange={(e) => setTip(e.target.value)} />}
            </Field>
          </div>
          <Field label="Method">
            {(id) => (
              <Select id={id} value={method} disabled={confirming} onChange={(e) => setMethod(e.target.value as "cash" | "external_terminal")}>
                <option value="cash">Cash</option>
                <option value="external_terminal">External card terminal</option>
              </Select>
            )}
          </Field>
          {confirming && amountMinor !== null && tipMinor !== null && (
            <Alert tone="warning">
              Confirm you have received {formatMoney(amountMinor + tipMinor, currency)} ({method === "cash" ? "cash" : "card terminal"}).
            </Alert>
          )}
          {action.error && <Alert>{action.error}</Alert>}
        </div>
      )}
    </Modal>
  );
}

function Reconciliation({ tz, currency }: { tz?: string; currency: string }) {
  const { loc } = useStaff();
  const [date, setDate] = useState(() => todayIn(tz));
  const [report, setReport] = useState<ReconciliationOut | null>(null);
  const [saved, setSaved] = useState<string | null>(null);
  const action = useAction();

  async function run() {
    setSaved(null);
    const r = await action.run("recon", () => api<ReconciliationOut>(loc(`/payments/reconciliation?date=${date}`)));
    if (r) setReport(r);
  }
  async function save() {
    const r = await action.run("save", () => api<ReconciliationOut & { run_id: string }>(loc("/payments/reconciliation/runs"), { method: "POST", body: { date } }));
    if (r) {
      setReport(r);
      setSaved(`Saved reconciliation run for ${r.date}.`);
    }
  }

  const num = (v: unknown) => (typeof v === "number" ? v : 0);

  return (
    <div className="mt-10">
      <Section
        title="Reconciliation"
        icon="scale"
        card
        description="Compare what the provider approved with what SmartServe recorded for a business date."
      >
        <div className="flex flex-col gap-4 p-5">
        <div className="flex flex-wrap items-end gap-3">
          <Field label="Business date">
            {(id) => <Input id={id} type="date" value={date} onChange={(e) => setDate(e.target.value)} className="w-44" />}
          </Field>
          <Button variant="secondary" className="h-11" loading={action.busy === "recon"} onClick={() => void run()} disabled={!date}>
            {action.busy !== "recon" && <Icon name="scale" className="h-4 w-4" />}
            Compare provider vs internal
          </Button>
          {report && (
            <Button variant="ghost" className="h-11" loading={action.busy === "save"} onClick={() => void save()}>
              Save run
            </Button>
          )}
        </div>
        {action.error && <Alert>{action.error}</Alert>}
        {saved && <Alert tone="success">{saved}</Alert>}
        {report && (
          <div className="flex flex-col gap-3">
            <p className="text-xs text-ink-500">
              Window {formatDateTime(report.window_start, tz)} – {formatDateTime(report.window_end, tz)}. Payments near midnight may land
              on the next day on one side; check the next day before escalating.
            </p>
            <div className="grid gap-3 md:grid-cols-2">
              {report.providers.map((pr, i) => (
                <Card key={i} className="bg-ink-50/50 p-4 text-sm shadow-none">
                  <h3 className="mb-3 flex items-center gap-2 font-semibold text-ink-900">
                    <Icon name="card" className="h-4 w-4 text-brand-600" />
                    Provider: {String(pr.provider)}
                  </h3>
                  <dl className="tabular grid grid-cols-2 gap-x-3 gap-y-1.5">
                    <dt className="text-ink-500">Provider approved</dt>
                    <dd>
                      {num(pr.provider_approved_count)} · {formatMoney(num(pr.provider_approved_minor), currency)}
                    </dd>
                    <dt className="text-ink-500">Internal collected</dt>
                    <dd>
                      {num(pr.internal_collected_count)} · {formatMoney(num(pr.internal_collected_minor), currency)}
                    </dd>
                    <dt className="text-ink-500">Refunded (provider / internal)</dt>
                    <dd>
                      {formatMoney(num(pr.provider_refunded_minor), currency)} / {formatMoney(num(pr.internal_refunded_minor), currency)}
                    </dd>
                  </dl>
                </Card>
              ))}
              <Card className="bg-ink-50/50 p-4 text-sm shadow-none">
                <h3 className="mb-3 flex items-center gap-2 font-semibold text-ink-900">
                  <Icon name="coins" className="h-4 w-4 text-brand-600" />
                  Manual collections
                </h3>
                {Object.keys(report.manual_collected_minor_by_method).length === 0 ? (
                  <p className="text-ink-500">None.</p>
                ) : (
                  <dl className="tabular grid grid-cols-2 gap-x-3 gap-y-1.5">
                    {Object.entries(report.manual_collected_minor_by_method).map(([m, v]) => (
                      <div key={m} className="contents">
                        <dt className="text-ink-500">{humanize(m)}</dt>
                        <dd>{formatMoney(v, currency)}</dd>
                      </div>
                    ))}
                  </dl>
                )}
              </Card>
            </div>
            {report.mismatch_count === 0 ? (
              <Alert tone="success">No mismatches for {report.date}.</Alert>
            ) : (
              <>
                <Alert tone="warning">{report.mismatch_count} mismatch(es) need review.</Alert>
                <Table>
                  <thead>
                    <tr>
                      <th scope="col">Kind</th>
                      <th scope="col">Provider reference</th>
                      <th scope="col">Payment</th>
                      <th scope="col">Detail</th>
                    </tr>
                  </thead>
                  <tbody>
                    {report.mismatches.map((m, i) => (
                      <tr key={i}>
                        <td className="font-medium">{humanize(String(m.kind ?? ""))}</td>
                        <td className="font-mono text-xs">{String(m.provider_reference ?? "—")}</td>
                        <td className="font-mono text-xs">{String(m.payment_id ?? "—")}</td>
                        <td>{String(m.detail ?? "")}</td>
                      </tr>
                    ))}
                  </tbody>
                </Table>
              </>
            )}
          </div>
        )}
        </div>
      </Section>
    </div>
  );
}
