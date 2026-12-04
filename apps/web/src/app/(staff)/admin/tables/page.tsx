"use client";

import { useState } from "react";
import { Alert, Button, ConfirmDialog, EmptyState, Field, Input, Modal, PageHeader, StatusBadge, Table } from "@/components/ui";
import { api } from "@/lib/api/client";
import type { QrOut, TableOut } from "@/lib/api/types";
import { staffError } from "@/lib/errors";
import { useStaff } from "@/lib/staff/context";
import { tableStatus } from "@/lib/status";
import { useAction } from "@/lib/useAction";
import { formatDateTime, LoadState, useLoad } from "../_shared";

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
    return <PrintView qr={printing} onBack={() => setPrinting(null)} />;
  }

  return (
    <div>
      <PageHeader
        title="Tables & QR codes"
        subtitle="Each table has a secret QR link. Print it for the table; rotate it if a code is copied or lost."
        actions={canManage && <Button onClick={() => setEdit("new")}>New table</Button>}
      />
      {action.error && !rotate && !oos && <div className="mb-3"><Alert>{action.error}</Alert></div>}
      {!data ? (
        <LoadState loading={loading} error={error} />
      ) : data.length === 0 ? (
        <EmptyState title="No tables yet">Create your first table to get a QR code.</EmptyState>
      ) : (
        <Table>
          <thead>
            <tr>
              <th scope="col">Table</th>
              <th scope="col">Seats</th>
              <th scope="col">Status</th>
              <th scope="col">QR last rotated</th>
              <th scope="col"><span className="sr-only">Actions</span></th>
            </tr>
          </thead>
          <tbody>
            {data.map((t) => (
              <tr key={t.id}>
                <td className="font-medium">{t.label}</td>
                <td>{t.capacity}</td>
                <td>
                  <StatusBadge meta={tableStatus(t.status)} />
                  {t.out_of_service_reason && <span className="ml-2 text-xs text-ink-500">{t.out_of_service_reason}</span>}
                </td>
                <td className="text-ink-500">{t.qr_rotated_at ? formatDateTime(t.qr_rotated_at) : "Never"}</td>
                <td>
                  {canManage && (
                    <div className="flex flex-wrap justify-end gap-1">
                      <Button size="sm" variant="secondary" loading={action.busy === `qr-${t.id}`} onClick={() => void showQr(t)}>
                        QR code
                      </Button>
                      <Button size="sm" variant="ghost" onClick={() => void showQr(t, true)} aria-label={`Print QR for ${t.label}`}>
                        Print
                      </Button>
                      <Button size="sm" variant="ghost" onClick={() => setEdit(t)} aria-label={`Edit ${t.label}`}>
                        Edit
                      </Button>
                      <Button size="sm" variant="ghost" onClick={() => setRotate(t)} aria-label={`Rotate QR for ${t.label}`}>
                        Rotate QR
                      </Button>
                      {t.status === "OUT_OF_SERVICE" ? (
                        <Button size="sm" variant="ghost" loading={action.busy === `rts-${t.id}`} onClick={() => void returnToService(t)}>
                          Return to service
                        </Button>
                      ) : (
                        <Button
                          size="sm"
                          variant="ghost"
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
                {copied ? "Copied" : "Copy link"}
              </Button>
              <Button
                onClick={() => {
                  setPrinting(qr);
                  setQr(null);
                }}
              >
                Print view
              </Button>
            </>
          }
        >
          <div className="flex flex-col items-center gap-3">
            {/* eslint-disable-next-line @next/next/no-img-element */}
            <img src={qrSrc(qr.svg)} alt={`QR code for table ${qr.table_label}`} className="h-64 w-64" />
            <Field label="Customer link">{(id) => <Input id={id} readOnly value={qr.url} onFocus={(e) => e.currentTarget.select()} />}</Field>
            <p className="text-xs text-ink-500">Anyone with this link can open this table. Keep it on the table only.</p>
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
  const capError = !Number.isInteger(cap) || cap < 1 ? "Enter a whole number of seats" : null;

  async function save(e: React.FormEvent) {
    e.preventDefault();
    if (busy || !label.trim() || capError) return;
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
          <Button type="submit" form="table-form" loading={busy} disabled={!label.trim() || !!capError}>
            Save
          </Button>
        </>
      }
    >
      <form id="table-form" onSubmit={save} className="flex flex-col gap-3" noValidate>
        <Field label="Label" hint="Shown to guests and staff, e.g. T12 or Patio 3">
          {(id) => <Input id={id} value={label} onChange={(e) => setLabel(e.target.value)} maxLength={40} />}
        </Field>
        <Field label="Seats" error={capError}>
          {(id) => <Input id={id} type="number" min={1} value={capacity} onChange={(e) => setCapacity(e.target.value)} />}
        </Field>
        {error && <Alert>{error}</Alert>}
      </form>
    </Modal>
  );
}

function PrintView({ qr, onBack }: { qr: QrOut; onBack: () => void }) {
  return (
    <div>
      <div className="mb-4 flex gap-2 print:hidden">
        <Button variant="secondary" onClick={onBack}>
          Back to tables
        </Button>
        <Button onClick={() => window.print()}>Print</Button>
      </div>
      <p className="mb-4 text-sm text-ink-500 print:hidden">Only the card below is printed.</p>
      <div className="mx-auto flex max-w-md flex-col items-center gap-4 rounded-2xl border-2 border-ink-900 bg-white p-8 text-center print:fixed print:inset-0 print:z-50 print:max-w-none print:justify-center print:border-0">
        <p className="text-sm font-medium uppercase tracking-widest text-ink-500">Table</p>
        <h1 className="text-5xl font-bold text-ink-900">{qr.table_label}</h1>
        {/* eslint-disable-next-line @next/next/no-img-element */}
        <img src={qrSrc(qr.svg)} alt={`QR code for table ${qr.table_label}`} className="h-72 w-72" />
        <p className="text-2xl font-semibold">Scan to order</p>
        <p className="text-sm text-ink-700">Browse the menu, order and pay from your phone. Our team is always happy to help.</p>
      </div>
    </div>
  );
}
