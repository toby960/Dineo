"use client";

import clsx from "clsx";
import { useState } from "react";
import { Alert, Button, Card, Field, Icon, type IconName, Input, PageHeader, Table } from "@/components/ui";
import { api, ApiError } from "@/lib/api/client";
import { staffError } from "@/lib/errors";
import { reportRangeError } from "@/lib/staff/reportRange";
import type { Durations, ItemsReport, PaymentsReport, SalesReport, ServiceTimesReport, SettingsOut } from "@/lib/api/types";
import { formatMoney } from "@/lib/money";
import { useStaff } from "@/lib/staff/context";
import { humanize } from "@/lib/status";
import { FLUSH_TABLE, formatDateTime, IconTile, LoadState, Section, todayIn, useLoad } from "../_shared";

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
  const rangeError = reportRangeError(from, to);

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
      <PageHeader eyebrow="Insights" title="Reports" subtitle="Actual values only — no estimates or forecasts." />
      <Card className="mb-6 p-4 sm:p-5">
        <form
          className="flex flex-wrap items-start gap-x-4 gap-y-3"
          onSubmit={(e) => {
            e.preventDefault();
            if (rangeError) return;
            if (from === range.from && to === range.to) reload();
            else setRange({ from, to });
          }}
        >
          <div className="hidden pt-[1.45rem] sm:block">
            <IconTile icon="calendar" tone="brand" className="h-10 w-10" />
          </div>
          <Field label="From">{(id) => <Input id={id} type="date" value={from} onChange={(e) => setFrom(e.target.value)} className="w-44" />}</Field>
          <Field label="To" error={from && to ? rangeError : null}>
            {(id) => <Input id={id} type="date" value={to} onChange={(e) => setTo(e.target.value)} className="w-44" />}
          </Field>
          <Button type="submit" disabled={!!rangeError} className="mt-[1.625rem] h-11">
            <Icon name="refresh" className="h-4 w-4" strokeWidth={2} />
            Run report
          </Button>
        </form>
      </Card>

      {data && error ? (
        <div className="mb-4">
          <Alert>
            {error instanceof ApiError && error.status >= 400 && error.status < 500 && error.status !== 401 && error.status !== 403
              ? `${staffError(error)} The figures below are still for the previous range.`
              : "Could not refresh: the figures below are for the previous range and may be out of date."}
          </Alert>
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

type StatTone = "neutral" | "brand" | "success" | "warning" | "danger" | "info";

/** KPI tile (value keeps `text-2xl`: the e2e suite reads values via p.text-2xl). */
function Stat({ label, value, hint, icon, tone = "neutral" }: { label: string; value: string; hint?: string; icon: IconName; tone?: StatTone }) {
  return (
    <Card className="group relative overflow-hidden p-5 transition-shadow hover:shadow-lift">
      <div className="flex items-start justify-between gap-3">
        <p className="text-xs font-semibold uppercase tracking-wider text-ink-500">{label}</p>
        <IconTile icon={icon} tone={tone} className="h-8 w-8" />
      </div>
      <p className="tabular mt-2 text-2xl font-semibold tracking-[-0.02em] text-ink-900 sm:text-[1.7rem]">{value}</p>
      {hint && <p className="mt-1 text-xs text-ink-500">{hint}</p>}
    </Card>
  );
}

/** Secondary count shown as a quiet chip. */
function Chip({ children }: { children: React.ReactNode }) {
  return (
    <span className="tabular inline-flex items-center rounded-full bg-white px-3 py-1 text-xs font-medium text-ink-700 ring-1 ring-inset ring-ink-200">
      {children}
    </span>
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
  // Decorative share-of-net-sales bars for the item mix (aria-hidden; the numbers carry the meaning).
  const mixTotal = items.items.reduce((a, i) => a + Math.max(0, i.net_sales_minor), 0);
  return (
    <div aria-live="polite">
      <div className="mb-6 flex flex-wrap items-center gap-x-3 gap-y-2 text-xs text-ink-500">
        <span className="inline-flex items-center gap-1.5 rounded-full bg-brand-50 px-3 py-1 font-semibold text-brand-800 ring-1 ring-inset ring-brand-200/70">
          <Icon name="calendar" className="h-3.5 w-3.5" strokeWidth={2} />
          <span>{sales.date_from === sales.date_to ? sales.date_from : `${sales.date_from} – ${sales.date_to}`}</span>
        </span>
        <span>
          timezone {sales.timezone} · currency {cur} · generated {formatDateTime(sales.generated_at, sales.timezone)} · freshness: {sales.freshness}
        </span>
      </div>

      <Section title="Sales" icon="trend">
        <div className="mb-3 grid grid-cols-2 gap-3 lg:grid-cols-4">
          <Stat label="Net sales" value={m(t.net_sales_minor)} hint="Pre-tax, pre-discount" icon="trend" tone="brand" />
          <Stat label="Orders" value={String(t.orders_count)} icon="orders" tone="info" />
          <Stat label="Average order value" value={m(t.average_order_value_minor)} icon="chart" tone="neutral" />
          <Stat label="Items sold" value={String(t.items_sold)} icon="utensils" tone="success" />
        </div>
        <div className="mb-3 flex flex-wrap gap-2">
          <Chip>Cancelled orders: {t.cancelled_orders_count}</Chip>
          <Chip>Rejected orders: {t.rejected_orders_count}</Chip>
          <Chip>Cancelled item lines: {t.cancelled_items_count}</Chip>
        </div>
        {sales.days.length > 1 && (
          <Table>
            <thead>
              <tr>
                <th scope="col">Business date</th>
                <th scope="col" className="text-right">Orders</th>
                <th scope="col" className="whitespace-nowrap text-right">Net sales</th>
                <th scope="col" className="text-right">AOV</th>
                <th scope="col" className="text-right">Items</th>
                <th scope="col" className="text-right">Cancelled / rejected</th>
              </tr>
            </thead>
            <tbody>
              {sales.days.map((d) => (
                <tr key={d.business_date}>
                  <td className="whitespace-nowrap font-medium text-ink-900">{d.business_date}</td>
                  <td className="text-right">{d.orders_count}</td>
                  <td className="text-right font-semibold text-ink-900">{m(d.net_sales_minor)}</td>
                  <td className="text-right">{m(d.average_order_value_minor)}</td>
                  <td className="text-right">{d.items_sold}</td>
                  <td className="text-right text-ink-600">
                    {d.cancelled_orders_count} / {d.rejected_orders_count}
                  </td>
                </tr>
              ))}
            </tbody>
          </Table>
        )}
      </Section>

      <Section title="Payments" icon="card">
        <div className="mb-3 grid grid-cols-2 gap-3 lg:grid-cols-4">
          <Stat label="Collected" value={m(payments.collected_minor)} hint={`${payments.payments_count} payments, incl. tips`} icon="card" tone="success" />
          <Stat label="Tips" value={m(payments.tips_minor)} icon="sparkles" tone="brand" />
          <Stat label="Refunds" value={m(payments.refunds_minor)} hint={`${payments.refunds_count} refunds`} icon="history" tone="warning" />
          <Stat label="Net collected" value={m(payments.net_collected_minor)} icon="check" tone="success" />
        </div>
        <div className="mb-3 flex flex-wrap gap-2">
          <Chip>
            Bills settled: {payments.bills_settled_count} ({m(payments.bills_settled_total_minor)})
          </Chip>
          <Chip>Failed payments: {payments.failed_payments_count}</Chip>
        </div>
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
                  <td className="font-medium text-ink-900">
                    <span className="inline-flex items-center gap-2">
                      <Icon name={x.method === "cash" ? "coins" : "card"} className="h-4 w-4 text-ink-500" />
                      {humanize(x.method)}
                    </span>
                  </td>
                  <td className="text-right">{x.payments_count}</td>
                  <td className="text-right">{m(x.amount_minor)}</td>
                  <td className="text-right">{m(x.tips_minor)}</td>
                  <td className="text-right font-semibold text-ink-900">{m(x.collected_minor)}</td>
                </tr>
              ))}
            </tbody>
          </Table>
        )}
      </Section>

      <div className="grid gap-x-6 2xl:grid-cols-2">
        <Section title="Service times" icon="timer" card description="Durations shown as m:ss (h:mm:ss when over an hour).">
          <Table className={FLUSH_TABLE}>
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
                  <td className="font-medium text-ink-900">{label}</td>
                  <td className="text-right text-ink-600">{d.count}</td>
                  <td className="text-right font-semibold text-ink-900">{formatDuration(d.avg_seconds)}</td>
                  <td className="text-right">{formatDuration(d.p50_seconds)}</td>
                  <td className="text-right">{formatDuration(d.p90_seconds)}</td>
                </tr>
              ))}
            </tbody>
          </Table>
        </Section>

        <Section title="Item mix" icon="utensils" card description="Share of net sales by menu item.">
          {items.items.length === 0 ? (
            <p className="px-5 py-8 text-center text-sm text-ink-500">No items sold in this range.</p>
          ) : (
            <Table className={FLUSH_TABLE}>
              <thead>
                <tr>
                  <th scope="col">Item</th>
                  <th scope="col" className="text-right">Quantity</th>
                  <th scope="col" className="whitespace-nowrap text-right">Net sales</th>
                  <th scope="col" className="text-right">Orders</th>
                </tr>
              </thead>
              <tbody>
                {items.items.map((i) => {
                  const share = mixTotal > 0 ? Math.max(0, i.net_sales_minor) / mixTotal : 0;
                  return (
                    <tr key={i.menu_item_id}>
                      <td className="min-w-40">
                        <span className="font-medium text-ink-900">{i.name}</span>
                        <span aria-hidden="true" className="mt-1.5 block h-1.5 w-full max-w-48 overflow-hidden rounded-full bg-ink-100">
                          <span
                            className="block h-full rounded-full bg-gradient-to-r from-brand-400 to-brand-600"
                            style={{ width: `${Math.max(share * 100, share > 0 ? 2 : 0)}%` }}
                          />
                        </span>
                      </td>
                      <td className="text-right">{i.quantity_sold}</td>
                      <td className="text-right font-semibold text-ink-900">{m(i.net_sales_minor)}</td>
                      <td className="text-right text-ink-600">{i.orders_count}</td>
                    </tr>
                  );
                })}
              </tbody>
            </Table>
          )}
        </Section>
      </div>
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
    <details className="group mt-2 rounded-2xl border border-ink-200 bg-white text-sm shadow-card">
      <summary className="flex cursor-pointer list-none items-center gap-3 rounded-2xl px-5 py-4 font-semibold text-ink-900 transition-colors hover:bg-ink-50/70 [&::-webkit-details-marker]:hidden">
        <IconTile icon="info" className="h-8 w-8" />
        <span className="flex-1">Metric definitions</span>
        <Icon name="chevronDown" className={clsx("h-4 w-4 text-ink-500 transition-transform group-open:rotate-180")} strokeWidth={2} />
      </summary>
      <dl className="grid gap-x-8 gap-y-4 border-t border-ink-100 px-5 py-5 md:grid-cols-2">
        {DEFINITIONS.map(([k, v]) => (
          <div key={k} className="border-l-2 border-brand-200 pl-3">
            <dt className="font-semibold text-ink-900">{k}</dt>
            <dd className="mt-0.5 leading-relaxed text-ink-600">{v}</dd>
          </div>
        ))}
      </dl>
    </details>
  );
}
