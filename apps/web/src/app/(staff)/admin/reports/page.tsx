"use client";

import { useState } from "react";
import { Alert, Button, Card, Field, Input, PageHeader, Table } from "@/components/ui";
import { api } from "@/lib/api/client";
import type { Durations, ItemsReport, PaymentsReport, SalesReport, ServiceTimesReport, SettingsOut } from "@/lib/api/types";
import { formatMoney } from "@/lib/money";
import { useStaff } from "@/lib/staff/context";
import { humanize } from "@/lib/status";
import { formatDateTime, LoadState, Section, todayIn, useLoad } from "../_shared";

interface Reports {
  sales: SalesReport;
  items: ItemsReport;
  times: ServiceTimesReport;
  payments: PaymentsReport;
}

function formatDuration(seconds: number | null | undefined): string {
  if (seconds === null || seconds === undefined) return "—";
  const s = Math.round(seconds);
  const h = Math.floor(s / 3600);
  const m = Math.floor((s % 3600) / 60);
  const ss = String(s % 60).padStart(2, "0");
  return h > 0 ? `${h}:${String(m).padStart(2, "0")}:${ss}` : `${m}:${ss}`;
}

export default function ReportsPage() {
  const { loc, location } = useStaff();
  const settings = useLoad<SettingsOut | null>((signal) => api<SettingsOut>(loc("/settings"), { signal }).catch(() => null), [location.id]);
  if (settings.loading) return <LoadState loading error={null} />;
  return <ReportsView key={location.id} tz={settings.data?.settings.timezone} />;
}

function ReportsView({ tz }: { tz?: string }) {
  const { loc, location } = useStaff();
  const today = todayIn(tz);
  const [from, setFrom] = useState(today);
  const [to, setTo] = useState(today);
  const [range, setRange] = useState({ from: today, to: today });
  const rangeError = from && to && to < from ? "“To” must be on or after “From”" : null;

  const { data, error, loading, reload } = useLoad<Reports>(
    async (signal) => {
      const q = `?from=${range.from}&to=${range.to}`;
      const [sales, items, times, payments] = await Promise.all([
        api<SalesReport>(loc(`/reports/sales${q}`), { signal }),
        api<ItemsReport>(loc(`/reports/items${q}`), { signal }),
        api<ServiceTimesReport>(loc(`/reports/service-times${q}`), { signal }),
        api<PaymentsReport>(loc(`/reports/payments${q}`), { signal }),
      ]);
      return { sales, items, times, payments };
    },
    [location.id, range.from, range.to],
  );

  return (
    <div>
      <PageHeader title="Reports" subtitle="Actual values only — no estimates or forecasts." />
      <form
        className="mb-4 flex flex-wrap items-end gap-3"
        onSubmit={(e) => {
          e.preventDefault();
          if (rangeError || !from || !to) return;
          if (from === range.from && to === range.to) reload();
          else setRange({ from, to });
        }}
      >
        <Field label="From">{(id) => <Input id={id} type="date" value={from} onChange={(e) => setFrom(e.target.value)} className="w-44" />}</Field>
        <Field label="To" error={rangeError}>
          {(id) => <Input id={id} type="date" value={to} onChange={(e) => setTo(e.target.value)} className="w-44" />}
        </Field>
        <Button type="submit" disabled={!!rangeError}>
          Run report
        </Button>
      </form>

      {data && error ? (
        <div className="mb-4">
          <Alert>Could not refresh: the figures below are for the previous range and may be out of date.</Alert>
        </div>
      ) : null}
      {!data ? (
        <LoadState loading={loading} error={error} />
      ) : (
        <ReportBody r={data} />
      )}
      <Definitions />
    </div>
  );
}

function Stat({ label, value, hint }: { label: string; value: string; hint?: string }) {
  return (
    <Card className="p-4">
      <p className="text-xs font-medium uppercase tracking-wide text-ink-500">{label}</p>
      <p className="mt-1 text-2xl font-semibold text-ink-900">{value}</p>
      {hint && <p className="text-xs text-ink-500">{hint}</p>}
    </Card>
  );
}

function ReportBody({ r }: { r: Reports }) {
  const { sales, items, times, payments } = r;
  const cur = sales.currency;
  const m = (v: number) => formatMoney(v, cur);
  const t = sales.totals;
  const durations: [string, Durations][] = [
    ["Submitted → ready", times.submitted_to_ready],
    ["Ready → served", times.ready_to_served],
    ["Submitted → served", times.submitted_to_served],
    ["Table session duration", times.table_session_duration],
  ];
  return (
    <div aria-live="polite">
      <p className="mb-4 text-xs text-ink-500">
        {sales.date_from === sales.date_to ? sales.date_from : `${sales.date_from} – ${sales.date_to}`} · timezone {sales.timezone} · currency{" "}
        {cur} · generated {formatDateTime(sales.generated_at, sales.timezone)} · freshness: {sales.freshness}
      </p>

      <Section title="Sales">
        <div className="mb-3 grid grid-cols-2 gap-3 lg:grid-cols-4">
          <Stat label="Net sales" value={m(t.net_sales_minor)} hint="Pre-tax, pre-discount" />
          <Stat label="Orders" value={String(t.orders_count)} />
          <Stat label="Average order value" value={m(t.average_order_value_minor)} />
          <Stat label="Items sold" value={String(t.items_sold)} />
        </div>
        <p className="mb-2 text-sm text-ink-700">
          Cancelled orders: {t.cancelled_orders_count} · Rejected orders: {t.rejected_orders_count} · Cancelled item lines:{" "}
          {t.cancelled_items_count}
        </p>
        {sales.days.length > 1 && (
          <Table>
            <thead>
              <tr>
                <th scope="col">Business date</th>
                <th scope="col" className="text-right">Orders</th>
                <th scope="col" className="text-right">Net sales</th>
                <th scope="col" className="text-right">AOV</th>
                <th scope="col" className="text-right">Items</th>
                <th scope="col" className="text-right">Cancelled / rejected</th>
              </tr>
            </thead>
            <tbody>
              {sales.days.map((d) => (
                <tr key={d.business_date}>
                  <td>{d.business_date}</td>
                  <td className="text-right">{d.orders_count}</td>
                  <td className="text-right">{m(d.net_sales_minor)}</td>
                  <td className="text-right">{m(d.average_order_value_minor)}</td>
                  <td className="text-right">{d.items_sold}</td>
                  <td className="text-right">
                    {d.cancelled_orders_count} / {d.rejected_orders_count}
                  </td>
                </tr>
              ))}
            </tbody>
          </Table>
        )}
      </Section>

      <Section title="Payments">
        <div className="mb-3 grid grid-cols-2 gap-3 lg:grid-cols-4">
          <Stat label="Collected" value={m(payments.collected_minor)} hint={`${payments.payments_count} payments, incl. tips`} />
          <Stat label="Tips" value={m(payments.tips_minor)} />
          <Stat label="Refunds" value={m(payments.refunds_minor)} hint={`${payments.refunds_count} refunds`} />
          <Stat label="Net collected" value={m(payments.net_collected_minor)} />
        </div>
        <p className="mb-2 text-sm text-ink-700">
          Bills settled: {payments.bills_settled_count} ({m(payments.bills_settled_total_minor)}) · Failed payments: {payments.failed_payments_count}
        </p>
        {payments.by_method.length > 0 && (
          <Table>
            <thead>
              <tr>
                <th scope="col">Method</th>
                <th scope="col" className="text-right">Payments</th>
                <th scope="col" className="text-right">Applied to bills</th>
                <th scope="col" className="text-right">Tips</th>
                <th scope="col" className="text-right">Collected</th>
              </tr>
            </thead>
            <tbody>
              {payments.by_method.map((x) => (
                <tr key={x.method}>
                  <td>{humanize(x.method)}</td>
                  <td className="text-right">{x.payments_count}</td>
                  <td className="text-right">{m(x.amount_minor)}</td>
                  <td className="text-right">{m(x.tips_minor)}</td>
                  <td className="text-right">{m(x.collected_minor)}</td>
                </tr>
              ))}
            </tbody>
          </Table>
        )}
      </Section>

      <Section title="Service times">
        <Table>
          <thead>
            <tr>
              <th scope="col">Measure</th>
              <th scope="col" className="text-right">Count</th>
              <th scope="col" className="text-right">Average</th>
              <th scope="col" className="text-right">Median (p50)</th>
              <th scope="col" className="text-right">p90</th>
            </tr>
          </thead>
          <tbody>
            {durations.map(([label, d]) => (
              <tr key={label}>
                <td>{label}</td>
                <td className="text-right">{d.count}</td>
                <td className="text-right">{formatDuration(d.avg_seconds)}</td>
                <td className="text-right">{formatDuration(d.p50_seconds)}</td>
                <td className="text-right">{formatDuration(d.p90_seconds)}</td>
              </tr>
            ))}
          </tbody>
        </Table>
        <p className="mt-1 text-xs text-ink-500">Durations shown as m:ss (h:mm:ss when over an hour).</p>
      </Section>

      <Section title="Item mix">
        {items.items.length === 0 ? (
          <p className="text-sm text-ink-500">No items sold in this range.</p>
        ) : (
          <Table>
            <thead>
              <tr>
                <th scope="col">Item</th>
                <th scope="col" className="text-right">Quantity</th>
                <th scope="col" className="text-right">Net sales</th>
                <th scope="col" className="text-right">Orders</th>
              </tr>
            </thead>
            <tbody>
              {items.items.map((i) => (
                <tr key={i.menu_item_id}>
                  <td>{i.name}</td>
                  <td className="text-right">{i.quantity_sold}</td>
                  <td className="text-right">{m(i.net_sales_minor)}</td>
                  <td className="text-right">{i.orders_count}</td>
                </tr>
              ))}
            </tbody>
          </Table>
        )}
      </Section>
    </div>
  );
}

const DEFINITIONS: [string, string][] = [
  ["Scope", "One location; dates are business dates in the location timezone; money in integer minor units of the location currency (other currencies excluded). Values are actual, never estimated. Freshness: near-real-time, eventual (built from events, usually seconds behind)."],
  ["Counted order", "An order submitted in the range that was neither rejected nor wholly cancelled."],
  ["Orders", "Number of counted orders."],
  ["Net sales", "Sum of line totals of non-cancelled items on counted orders — before tax, service charge and discounts."],
  ["Items sold", "Sum of quantities of non-cancelled items on counted orders."],
  ["Average order value", "Net sales ÷ orders (0 when there are no orders), rounded half-up."],
  ["Cancelled / rejected orders", "Wholly cancelled (not rejected) orders, and rejected orders, submitted in the range."],
  ["Item mix", "Per menu item: quantity, net sales and number of distinct counted orders; cancelled items excluded."],
  ["Service times", "Submitted→ready, ready→served, submitted→served per counted order with both timestamps; table session duration for closed sessions opened in range. Average, and p50/p90 by nearest rank. Negative durations excluded."],
  ["Collected", "Amount applied to bills plus tips of payments that succeeded in the range (by success date)."],
  ["Refunds / net collected", "Refunds are dated by refund date, not by the original payment; net collected = collected − refunds."],
  ["Failed payments", "Payments whose final status is failed (failure date in range); payments that later succeeded are excluded."],
  ["Bills settled", "Number and total of bills settled in the range."],
];

function Definitions() {
  return (
    <details className="mt-6 rounded-xl border border-ink-300/70 bg-white p-4 text-sm">
      <summary className="cursor-pointer font-medium">Metric definitions</summary>
      <dl className="mt-3 grid gap-2">
        {DEFINITIONS.map(([k, v]) => (
          <div key={k}>
            <dt className="font-medium text-ink-900">{k}</dt>
            <dd className="text-ink-700">{v}</dd>
          </div>
        ))}
      </dl>
    </details>
  );
}
