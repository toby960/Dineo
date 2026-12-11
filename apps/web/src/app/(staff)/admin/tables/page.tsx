"use client";

import { useState } from "react";
import { Alert, Button, ConfirmDialog, EmptyState, Field, Icon, Input, LogoMark, Modal, PageHeader, StatusBadge, Table } from "@/components/ui";
import { api } from "@/lib/api/client";
import type { QrOut, TableOut } from "@/lib/api/types";
import { staffError } from "@/lib/errors";
import { useStaff } from "@/lib/staff/context";
import { intFieldError, TABLE_LABEL_MAX, tableLabelError } from "@/lib/staff/validation";
import { tableStatus } from "@/lib/status";
import { useAction } from "@/lib/useAction";
import { FLUSH_TABLE, formatDateTime, IconButton, IconTile, LoadState, Section, useLoad } from "../_shared";

/**
 * The API's SVG omits the xmlns attribute (fine inline, but a standalone image needs it),
 * so add it before turning it into a data: URL. Rendered via <img>, never injected as HTML.
 */
function qrSrc(svg: string): string {
  const withNs = /<svg[^>]*\sxmlns=/.test(svg) ? svg : svg.replace(/<svg\b/, '<svg xmlns="http://www.w3.org/2000/svg"');
  return `data:image/svg+xml;charset=utf-8,${encodeURIComponent(withNs)}`;
}

export default function TablesAdminPage() {
  const { loc, location, can } = useStaff();
  const canManage = can("tables.manage");
  const { data, error, loading, reload } = useLoad<TableOut[]>((signal) => api<TableOut[]>(loc("/tables"), { signal }), [location.id]);
  const action = useAction();
  const [edit, setEdit] = useState<TableOut | "new" | null>(null);
  const [qr, setQr] = useState<QrOut | null>(null);
  const [printing, setPrinting] = useState<QrOut | null>(null);
  const [rotate, setRotate] = useState<TableOut | null>(null);
  const [oos, setOos] = useState<TableOut | null>(null);
  const [oosReason, setOosReason] = useState("");
  const [copied, setCopied] = useState(false);

  async function showQr(t: TableOut, print = false) {
    const res = await action.run(`qr-${t.id}`, () => api<QrOut>(loc(`/tables/${t.id}/qr`)));
    if (res) {
      setCopied(false);
      if (print) setPrinting(res);
      else setQr(res);
    }
  }

  async function doRotate() {
    if (!rotate) return;
    const res = await action.run("rotate", () => api<QrOut>(loc(`/tables/${rotate.id}/qr/rotate`), { method: "POST" }));
    if (res) {
      setRotate(null);
      setQr(res);
      reload();
    }
  }

  async function doOos() {
    if (!oos) return;
    const ok = await action.run("oos", () =>
      api(loc(`/tables/${oos.id}/out-of-service`), { method: "POST", body: { reason: oosReason.trim() || null } }).then(() => true),
    );
    if (ok) {
      setOos(null);
      reload();
    }
  }

  async function returnToService(t: TableOut) {
    const ok = await action.run(`rts-${t.id}`, () => api(loc(`/tables/${t.id}/return-to-service`), { method: "POST" }).then(() => true));
    if (ok) reload();
  }

  if (printing) {
    return <PrintView qr={printing} restaurant={location.name} onBack={() => setPrinting(null)} />;
  }

  return (
    <div>
      <PageHeader
        eyebrow="Floor setup"
        title="Tables & QR codes"
        subtitle="Each table has a secret QR link. Print it for the table; rotate it if a code is copied or lost."
        actions={
          canManage && (
            <Button onClick={() => setEdit("new")}>
              <Icon name="plus" className="h-4 w-4" strokeWidth={2} />
              New table
            </Button>
          )
        }
      />
      {action.error && !rotate && !oos && <div className="mb-3"><Alert>{action.error}</Alert></div>}
      {!data ? (
        <LoadState loading={loading} error={error} />
      ) : data.length === 0 ? (
        <EmptyState title="No tables yet" icon="qr">Create your first table to get a QR code.</EmptyState>
      ) : (
        <Section
          card
          icon="floor"
          title="All tables"
          meta={
            <span className="tabular rounded-full bg-ink-100 px-2 py-0.5 text-xs font-semibold text-ink-600">
              {data.length} {data.length === 1 ? "table" : "tables"} · {data.reduce((a, t) => a + t.capacity, 0)} seats
            </span>
          }
        >
          <Table className={FLUSH_TABLE}>
            <thead>
              <tr>
                <th scope="col">Table</th>
                <th scope="col">Seats</th>
                <th scope="col">Status</th>
                <th scope="col" className="hidden xl:table-cell">QR last rotated</th>
                <th scope="col"><span className="sr-only">Actions</span></th>
              </tr>
            </thead>
            <tbody>
              {data.map((t) => (
                <tr key={t.id} className={t.status === "OUT_OF_SERVICE" ? "bg-ink-50/80" : undefined}>
                  <td>
                    <span className="flex items-center gap-3">
                      <IconTile icon="qr" tone={t.status === "OUT_OF_SERVICE" ? "neutral" : "brand"} />
                      <span className="min-w-0">
                        <span className="block font-semibold text-ink-900 [overflow-wrap:anywhere]">{t.label}</span>
                        {/* Narrower screens: the rotation date moves under the label (column hidden). */}
                        <span className="block text-xs text-ink-500 xl:hidden">
                          QR rotated: {t.qr_rotated_at ? formatDateTime(t.qr_rotated_at) : "Never"}
                        </span>
                      </span>
                    </span>
                  </td>
                  <td>
                    <span className="tabular inline-flex items-center gap-1.5 text-ink-700">
                      <Icon name="users" className="h-4 w-4 text-ink-500" />
                      {t.capacity}
                    </span>
                  </td>
                  <td>
                    <span className="flex flex-wrap items-center gap-x-2 gap-y-1">
                      <StatusBadge meta={tableStatus(t.status)} className="whitespace-nowrap" />
                      {t.out_of_service_reason && <span className="text-xs text-ink-500">{t.out_of_service_reason}</span>}
                    </span>
                  </td>
                  <td className="hidden whitespace-nowrap text-ink-500 xl:table-cell">{t.qr_rotated_at ? formatDateTime(t.qr_rotated_at) : "Never"}</td>
                  <td>
                    {canManage && (
                      <div className="flex flex-wrap items-center justify-end gap-1">
                        <Button size="sm" variant="secondary" className="whitespace-nowrap" loading={action.busy === `qr-${t.id}`} onClick={() => void showQr(t)}>
                          {action.busy !== `qr-${t.id}` && <Icon name="qr" className="h-3.5 w-3.5" strokeWidth={2} />}
                          QR code
                        </Button>
                        <IconButton icon="printer" label={`Print QR for ${t.label}`} onClick={() => void showQr(t, true)} />
                        <IconButton icon="refresh" label={`Rotate QR for ${t.label}`} onClick={() => setRotate(t)} />
                        <IconButton icon="pencil" label={`Edit ${t.label}`} onClick={() => setEdit(t)} />
                        {t.status === "OUT_OF_SERVICE" ? (
                          <Button
                            size="sm"
                            variant="ghost"
                            className="whitespace-nowrap"
                            loading={action.busy === `rts-${t.id}`}
                            onClick={() => void returnToService(t)}
                          >
                            Return to service
                          </Button>
                        ) : (
                          <Button
                            size="sm"
                            variant="ghost"
                            className="whitespace-nowrap"
                            disabled={!!t.current_session && t.current_session.status === "OPEN"}
                            title={t.current_session?.status === "OPEN" ? "Close the guest session first" : undefined}
                            onClick={() => {
                              setOosReason("");
                              action.setError(null);
                              setOos(t);
                            }}
                          >
                            Out of service
                          </Button>
                        )}
                      </div>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </Table>
        </Section>
      )}

      {edit && (
        <TableForm
          table={edit === "new" ? null : edit}
          onClose={() => setEdit(null)}
          onSaved={() => {
            setEdit(null);
            reload();
          }}
        />
      )}

      {qr && (
        <Modal
          open
          onClose={() => setQr(null)}
          title={`QR code — ${qr.table_label}`}
          footer={
            <>
              <Button
                variant="secondary"
                onClick={() => {
                  void navigator.clipboard?.writeText(qr.url).then(() => setCopied(true));
                }}
              >
                <Icon name={copied ? "check" : "copy"} className="h-4 w-4" />
                {copied ? "Copied" : "Copy link"}
              </Button>
              <Button
                onClick={() => {
                  setPrinting(qr);
                  setQr(null);
                }}
              >
                <Icon name="printer" className="h-4 w-4" strokeWidth={2} />
                Print view
              </Button>
            </>
          }
        >
          <div className="flex flex-col items-center gap-5">
            <QrCard qr={qr} restaurant={location.name} />
            <div className="w-full">
              <Field label="Customer link">
                {(id) => (
                  <div className="relative">
                    <Icon name="link" className="pointer-events-none absolute left-3.5 top-1/2 h-4 w-4 -translate-y-1/2 text-ink-500" />
                    <Input id={id} readOnly value={qr.url} onFocus={(e) => e.currentTarget.select()} className="bg-ink-50 pl-10 font-mono text-xs" />
                  </div>
                )}
              </Field>
              <p className="mt-2 flex items-start gap-1.5 text-xs text-ink-500">
                <Icon name="lock" className="mt-px h-3.5 w-3.5" />
                Anyone with this link can open this table. Keep it on the table only.
              </p>
            </div>
            <span className="sr-only" aria-live="polite">
              {copied ? "Link copied" : ""}
            </span>
          </div>
        </Modal>
      )}

      <ConfirmDialog
        open={!!rotate}
        title={`Rotate QR code for ${rotate?.label ?? ""}?`}
        confirmLabel="Rotate code"
        tone="danger"
        busy={action.busy === "rotate"}
        error={action.error}
        onConfirm={() => void doRotate()}
        onCancel={() => {
          setRotate(null);
          action.setError(null);
        }}
      >
        <p>
          The currently printed QR code will <strong>stop working immediately</strong>. You will need to print and place the new
          code. Guests already seated keep their session.
        </p>
      </ConfirmDialog>

      <ConfirmDialog
        open={!!oos}
        title={`Take ${oos?.label ?? ""} out of service?`}
        confirmLabel="Take out of service"
        busy={action.busy === "oos"}
        error={action.error}
        onConfirm={() => void doOos()}
        onCancel={() => {
          setOos(null);
          action.setError(null);
        }}
      >
        <p>Guests will not be able to open this table until it is returned to service.</p>
        <Field label="Reason (optional)">
          {(id) => <Input id={id} value={oosReason} onChange={(e) => setOosReason(e.target.value)} maxLength={200} />}
        </Field>
      </ConfirmDialog>
    </div>
  );
}

function TableForm({ table, onClose, onSaved }: { table: TableOut | null; onClose: () => void; onSaved: () => void }) {
  const { loc } = useStaff();
  const [label, setLabel] = useState(table?.label ?? "");
  const [capacity, setCapacity] = useState(String(table?.capacity ?? 4));
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const cap = Number(capacity);
  const capError = intFieldError(capacity, 1, 100) ? "Enter a whole number of seats from 1 to 100" : null;
  const labelError = label ? tableLabelError(label) : null;

  async function save(e: React.FormEvent) {
    e.preventDefault();
    if (busy || !label.trim() || labelError || capError) return;
    setBusy(true);
    setError(null);
    const body = { label: label.trim(), capacity: cap };
    try {
      if (table) await api(loc(`/tables/${table.id}`), { method: "PATCH", body });
      else await api(loc("/tables"), { method: "POST", body });
      onSaved();
    } catch (err) {
      setError(staffError(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <Modal
      open
      onClose={onClose}
      title={table ? `Edit ${table.label}` : "New table"}
      size="sm"
      footer={
        <>
          <Button variant="secondary" onClick={onClose}>
            Cancel
          </Button>
          <Button type="submit" form="table-form" loading={busy} disabled={!label.trim() || !!labelError || !!capError}>
            Save
          </Button>
        </>
      }
    >
      <form id="table-form" onSubmit={save} className="flex flex-col gap-3" noValidate>
        <Field label="Label" hint="Shown to guests and staff, e.g. T12 or Patio 3" error={labelError}>
          {(id) => <Input id={id} value={label} onChange={(e) => setLabel(e.target.value)} maxLength={TABLE_LABEL_MAX} aria-invalid={!!labelError || undefined} />}
        </Field>
        <Field label="Seats" error={capError}>
          {(id) => <Input id={id} type="number" inputMode="numeric" min={1} max={100} step={1} value={capacity} onChange={(e) => setCapacity(e.target.value)} />}
        </Field>
        {error && <Alert>{error}</Alert>}
      </form>
    </Modal>
  );
}

/** The table card as guests see it: restaurant, table label, QR and a call to action. */
function QrCard({ qr, restaurant }: { qr: QrOut; restaurant: string }) {
  return (
    <div className="w-full max-w-[18rem] rounded-[1.6rem] bg-gradient-to-br from-brand-400 via-brand-600 to-ink-900 p-[3px] shadow-lift">
      <div className="flex flex-col items-center rounded-[1.45rem] bg-white px-6 pb-5 pt-4 text-center">
        <span className="flex max-w-full items-center gap-2">
          <LogoMark className="h-6 w-6 rounded-lg" />
          <span className="truncate text-xs font-semibold text-ink-700">{restaurant}</span>
        </span>
        <span className="mt-3 text-[11px] font-semibold uppercase tracking-[0.22em] text-ink-500">Table</span>
        <span className="font-display text-4xl font-semibold leading-tight tracking-tight text-ink-900 [overflow-wrap:anywhere]">{qr.table_label}</span>
        <span className="mt-3 rounded-2xl p-2 ring-1 ring-ink-200">
          {/* eslint-disable-next-line @next/next/no-img-element */}
          <img src={qrSrc(qr.svg)} alt={`QR code for table ${qr.table_label}`} className="h-40 w-40" />
        </span>
        <span className="mt-3 text-base font-semibold text-ink-900">Scan to order</span>
        <span className="mt-0.5 text-xs text-ink-500">Menu, order and pay from your phone</span>
      </div>
    </div>
  );
}

function PrintView({ qr, restaurant, onBack }: { qr: QrOut; restaurant: string; onBack: () => void }) {
  return (
    <div>
      <div className="mb-4 flex gap-2 print:hidden">
        <Button variant="secondary" onClick={onBack}>
          <Icon name="chevronLeft" className="h-4 w-4" strokeWidth={2} />
          Back to tables
        </Button>
        <Button onClick={() => window.print()}>
          <Icon name="printer" className="h-4 w-4" strokeWidth={2} />
          Print
        </Button>
      </div>
      <p className="mb-6 text-sm text-ink-500 print:hidden">Only the card below is printed.</p>
      <div className="mx-auto flex max-w-md flex-col items-center gap-4 rounded-3xl border-2 border-ink-900 bg-white p-10 text-center shadow-lift print:fixed print:inset-0 print:z-50 print:max-w-none print:justify-center print:border-0 print:shadow-none">
        <p className="flex items-center gap-2 text-sm font-semibold text-ink-700">
          <LogoMark className="h-7 w-7 rounded-lg" />
          {restaurant}
        </p>
        <p className="mt-2 text-sm font-medium uppercase tracking-widest text-ink-500">Table</p>
        <h1 className="font-display text-6xl font-semibold tracking-tight text-ink-900">{qr.table_label}</h1>
        {/* eslint-disable-next-line @next/next/no-img-element */}
        <img src={qrSrc(qr.svg)} alt={`QR code for table ${qr.table_label}`} className="h-72 w-72" />
        <p className="text-2xl font-semibold">Scan to order</p>
        <p className="text-sm text-ink-700">Browse the menu, order and pay from your phone. Our team is always happy to help.</p>
      </div>
    </div>
  );
}
