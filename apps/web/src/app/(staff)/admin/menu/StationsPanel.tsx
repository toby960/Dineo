"use client";

import { useState } from "react";
import { Alert, Badge, Button, Field, Icon, Input, Modal } from "@/components/ui";
import { api } from "@/lib/api/client";
import type { StationOut } from "@/lib/api/types";
import { staffError } from "@/lib/errors";
import { useStaff } from "@/lib/staff/context";
import { useAction } from "@/lib/useAction";
import { IconButton, Section } from "../_shared";
import { NAME_MAX } from "@/lib/staff/validation";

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
      icon="kitchen"
      card
      description="Items are routed to their stations on the kitchen display; items without a station go to the default station."
      actions={
        canManage && (
          <Button size="sm" variant="secondary" onClick={() => setEdit("new")}>
            <Icon name="plus" className="h-3.5 w-3.5" strokeWidth={2.25} />
            New station
          </Button>
        )
      }
    >
      {action.error && <div className="px-5 pt-4"><Alert>{action.error}</Alert></div>}
      <ul className="divide-y divide-ink-100">
        {stations.map((s) => (
          <li key={s.id} className="flex flex-wrap items-center gap-x-3 gap-y-2 px-5 py-3">
            <span
              title="Sort order"
              className="tabular inline-flex h-7 min-w-7 shrink-0 items-center justify-center rounded-lg bg-ink-100 px-1 text-xs font-semibold text-ink-600"
            >
              <span className="sr-only">Sort </span>
              {s.sort}
            </span>
            <span className="min-w-0 font-semibold text-ink-900">{s.name}</span>
            {s.is_default && <Badge tone="brand">Default</Badge>}
            {s.is_active ? (
              <Badge tone="success" dot>
                Active
              </Badge>
            ) : (
              <Badge dot>Inactive</Badge>
            )}
            {canManage && (
              <div className="ml-auto flex flex-wrap items-center justify-end gap-1">
                {!s.is_default && (
                  <Button
                    size="sm"
                    variant="ghost"
                    loading={action.busy === `def-${s.id}`}
                    onClick={() => void patch(s, { is_default: true }, `def-${s.id}`)}
                    disabled={!s.is_active}
                  >
                    Make default
                  </Button>
                )}
                {!s.is_default && (
                  <Button size="sm" variant="ghost" loading={action.busy === `act-${s.id}`} onClick={() => void patch(s, { is_active: !s.is_active }, `act-${s.id}`)}>
                    {s.is_active ? "Deactivate" : "Activate"}
                  </Button>
                )}
                <IconButton icon="pencil" label={`Rename ${s.name}`} onClick={() => setEdit(s)} />
              </div>
            )}
          </li>
        ))}
      </ul>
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
        <Field label="Name" hint={`${name.length}/${NAME_MAX.station} characters`}>{(id) => <Input id={id} value={name} onChange={(e) => setName(e.target.value)} maxLength={NAME_MAX.station} />}</Field>
        <Field label="Sort order">{(id) => <Input id={id} type="number" value={sort} onChange={(e) => setSort(e.target.value)} />}</Field>
        {error && <Alert>{error}</Alert>}
      </form>
    </Modal>
  );
}
