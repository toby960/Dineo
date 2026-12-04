"use client";

import { useState } from "react";
import { Alert, Badge, Button, Field, Input, Modal, Table } from "@/components/ui";
import { api } from "@/lib/api/client";
import type { StationOut } from "@/lib/api/types";
import { staffError } from "@/lib/errors";
import { useStaff } from "@/lib/staff/context";
import { useAction } from "@/lib/useAction";
import { Section } from "../_shared";

export function StationsPanel({ stations, canManage, onChanged }: { stations: StationOut[]; canManage: boolean; onChanged: () => void }) {
  const { loc } = useStaff();
  const action = useAction();
  const [edit, setEdit] = useState<StationOut | "new" | null>(null);

  async function patch(s: StationOut, body: Record<string, unknown>, key: string) {
    const ok = await action.run(key, () => api(loc(`/kitchen/stations/${s.id}`), { method: "PATCH", body }).then(() => true));
    if (ok) onChanged();
  }

  return (
    <Section
      title="Kitchen stations"
      actions={canManage && <Button size="sm" variant="secondary" onClick={() => setEdit("new")}>New station</Button>}
    >
      <p className="mb-2 text-sm text-ink-500">
        Items are routed to their stations on the kitchen display; items without a station go to the default station.
      </p>
      {action.error && <div className="mb-2"><Alert>{action.error}</Alert></div>}
      <Table>
        <thead>
          <tr>
            <th scope="col">Station</th>
            <th scope="col">Status</th>
            <th scope="col">Sort</th>
            {canManage && <th scope="col"><span className="sr-only">Actions</span></th>}
          </tr>
        </thead>
        <tbody>
          {stations.map((s) => (
            <tr key={s.id}>
              <td className="font-medium">
                {s.name} {s.is_default && <Badge tone="brand">Default</Badge>}
              </td>
              <td>{s.is_active ? <Badge tone="success">Active</Badge> : <Badge>Inactive</Badge>}</td>
              <td>{s.sort}</td>
              {canManage && (
                <td className="text-right">
                  <div className="flex justify-end gap-1">
                    <Button size="sm" variant="ghost" onClick={() => setEdit(s)}>
                      Rename
                    </Button>
                    {!s.is_default && (
                      <Button size="sm" variant="ghost" loading={action.busy === `def-${s.id}`} onClick={() => void patch(s, { is_default: true }, `def-${s.id}`)} disabled={!s.is_active}>
                        Make default
                      </Button>
                    )}
                    {!s.is_default && (
                      <Button size="sm" variant="ghost" loading={action.busy === `act-${s.id}`} onClick={() => void patch(s, { is_active: !s.is_active }, `act-${s.id}`)}>
                        {s.is_active ? "Deactivate" : "Activate"}
                      </Button>
                    )}
                  </div>
                </td>
              )}
            </tr>
          ))}
        </tbody>
      </Table>
      {edit && (
        <StationForm
          station={edit === "new" ? null : edit}
          nextSort={stations.length}
          onClose={() => setEdit(null)}
          onSaved={() => {
            setEdit(null);
            onChanged();
          }}
        />
      )}
    </Section>
  );
}

function StationForm({ station, nextSort, onClose, onSaved }: { station: StationOut | null; nextSort: number; onClose: () => void; onSaved: () => void }) {
  const { loc } = useStaff();
  const [name, setName] = useState(station?.name ?? "");
  const [sort, setSort] = useState(String(station?.sort ?? nextSort));
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function save(e: React.FormEvent) {
    e.preventDefault();
    if (busy || !name.trim()) return;
    setBusy(true);
    setError(null);
    try {
      if (station) await api(loc(`/kitchen/stations/${station.id}`), { method: "PATCH", body: { name: name.trim(), sort: Number(sort) || 0 } });
      else await api(loc("/kitchen/stations"), { method: "POST", body: { name: name.trim(), sort: Number(sort) || 0, is_default: false } });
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
      title={station ? "Edit station" : "New station"}
      size="sm"
      footer={
        <>
          <Button variant="secondary" onClick={onClose}>
            Cancel
          </Button>
          <Button type="submit" form="station-form" loading={busy} disabled={!name.trim()}>
            Save
          </Button>
        </>
      }
    >
      <form id="station-form" onSubmit={save} className="flex flex-col gap-3" noValidate>
        <Field label="Name">{(id) => <Input id={id} value={name} onChange={(e) => setName(e.target.value)} maxLength={100} />}</Field>
        <Field label="Sort order">{(id) => <Input id={id} type="number" value={sort} onChange={(e) => setSort(e.target.value)} />}</Field>
        {error && <Alert>{error}</Alert>}
      </form>
    </Modal>
  );
}
