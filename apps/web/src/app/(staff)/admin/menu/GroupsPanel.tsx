"use client";

import { useState } from "react";
import { Alert, Badge, Button, Card, ConfirmDialog, EmptyState, Field, Icon, Input, Modal } from "@/components/ui";
import { api } from "@/lib/api/client";
import type { GroupOut, OptionOut } from "@/lib/api/types";
import { staffError } from "@/lib/errors";
import { formatMoney, parseMoney } from "@/lib/money";
import { useStaff } from "@/lib/staff/context";
import { useAction } from "@/lib/useAction";
import { IconButton, minorToInput, Section } from "../_shared";
import { NAME_MAX } from "@/lib/staff/validation";

export function GroupsPanel({
  groups,
  currency,
  canManage,
  canToggle,
  onChanged,
}: {
  groups: GroupOut[];
  currency: string;
  canManage: boolean;
  canToggle: boolean;
  onChanged: () => void;
}) {
  const { loc } = useStaff();
  const action = useAction();
  const [editGroup, setEditGroup] = useState<GroupOut | "new" | null>(null);
  const [editOption, setEditOption] = useState<{ group: GroupOut; option: OptionOut | null } | null>(null);
  const [del, setDel] = useState<{ kind: "group" | "option"; id: string; name: string } | null>(null);

  async function toggleOption(o: OptionOut) {
    const ok = await action.run(`opt-${o.id}`, () =>
      api(loc(`/menu/modifier-options/${o.id}/availability`), { method: "PATCH", body: { is_available: !o.is_available } }),
    );
    if (ok !== undefined) onChanged();
  }

  async function doDelete() {
    if (!del) return;
    const path = del.kind === "group" ? `/menu/modifier-groups/${del.id}` : `/menu/modifier-options/${del.id}`;
    const ok = await action.run("delete", () => api(loc(path), { method: "DELETE" }).then(() => true));
    if (ok) {
      setDel(null);
      onChanged();
    }
  }

  return (
    <Section
      title="Modifier groups"
      icon="layers"
      description="Choices guests make on an item, such as doneness or add-ons."
      actions={
        canManage && (
          <Button size="sm" variant="secondary" onClick={() => setEditGroup("new")}>
            <Icon name="plus" className="h-3.5 w-3.5" strokeWidth={2.25} />
            New group
          </Button>
        )
      }
    >
      {action.error && !del && <div className="mb-2"><Alert>{action.error}</Alert></div>}
      {groups.length === 0 ? (
        <EmptyState title="No modifier groups" icon="layers">Groups like “Doneness” or “Add-ons” can be attached to items.</EmptyState>
      ) : (
        <div className="grid gap-4 md:grid-cols-2 xl:grid-cols-3">
          {groups.map((g) => (
            <Card key={g.id} className="flex flex-col p-0 transition-shadow hover:shadow-lift">
              <div className="flex items-start justify-between gap-2 border-b border-ink-100 px-4 py-3.5">
                <div className="min-w-0">
                  <h3 className="font-semibold text-ink-900">{g.name}</h3>
                  <p className="mt-1 flex flex-wrap items-center gap-1.5 text-xs text-ink-500">
                    <Badge tone={g.min_select === 0 ? "neutral" : "brand"}>{g.min_select === 0 ? "Optional" : "Required"}</Badge>
                    <span className="tabular">choose {g.min_select}–{g.max_select}</span>
                  </p>
                </div>
                {canManage && (
                  <div className="-mr-1.5 flex">
                    <IconButton icon="pencil" label={`Edit group ${g.name}`} onClick={() => setEditGroup(g)} />
                    <IconButton icon="trash" danger label={`Delete group ${g.name}`} onClick={() => setDel({ kind: "group", id: g.id, name: g.name })} />
                  </div>
                )}
              </div>
              <ul className="flex flex-1 flex-col divide-y divide-ink-100 px-4 text-sm">
                {g.options.map((o) => (
                  <li key={o.id} className="flex min-h-11 items-center gap-2 py-1.5">
                    <span className={o.is_available ? "min-w-0 flex-1 text-ink-900" : "min-w-0 flex-1 text-ink-500 line-through"}>{o.name}</span>
                    <span className="tabular whitespace-nowrap text-ink-600">
                      {o.price_delta_minor ? `+${formatMoney(o.price_delta_minor, currency)}` : "—"}
                    </span>
                    {!o.is_available && (
                      <Badge tone="danger" dot>
                        86’d
                      </Badge>
                    )}
                    {canToggle && (
                      <Button
                        size="sm"
                        variant={o.is_available ? "ghost" : "secondary"}
                        className="h-7 px-2"
                        loading={action.busy === `opt-${o.id}`}
                        onClick={() => void toggleOption(o)}
                      >
                        {o.is_available ? "86" : "Un-86"}
                      </Button>
                    )}
                    {canManage && (
                      <span className="-mr-1.5 flex">
                        <IconButton icon="pencil" label={`Edit option ${o.name}`} onClick={() => setEditOption({ group: g, option: o })} />
                        <IconButton icon="x" danger label={`Delete option ${o.name}`} onClick={() => setDel({ kind: "option", id: o.id, name: o.name })} />
                      </span>
                    )}
                  </li>
                ))}
                {g.options.length === 0 && <li className="py-3 text-ink-500">No options — publishing will fail if attached.</li>}
              </ul>
              {canManage && (
                <div className="border-t border-ink-100 px-4 py-3">
                  <Button size="sm" variant="ghost" className="-ml-2 text-brand-700 hover:text-brand-800" onClick={() => setEditOption({ group: g, option: null })}>
                    <Icon name="plus" className="h-3.5 w-3.5" strokeWidth={2.25} />
                    Add option
                  </Button>
                </div>
              )}
            </Card>
          ))}
        </div>
      )}
      {editGroup && (
        <GroupForm
          group={editGroup === "new" ? null : editGroup}
          onClose={() => setEditGroup(null)}
          onSaved={() => {
            setEditGroup(null);
            onChanged();
          }}
        />
      )}
      {editOption && (
        <OptionForm
          group={editOption.group}
          option={editOption.option}
          currency={currency}
          onClose={() => setEditOption(null)}
          onSaved={() => {
            setEditOption(null);
            onChanged();
          }}
        />
      )}
      <ConfirmDialog
        open={!!del}
        title={`Delete ${del?.kind === "group" ? "group" : "option"}?`}
        confirmLabel="Delete"
        tone="danger"
        busy={action.busy === "delete"}
        error={action.error}
        onConfirm={() => void doDelete()}
        onCancel={() => setDel(null)}
      >
        <p>
          Delete “{del?.name}” from the draft menu? Published versions keep their copy until you publish again.
        </p>
      </ConfirmDialog>
    </Section>
  );
}

function GroupForm({ group, onClose, onSaved }: { group: GroupOut | null; onClose: () => void; onSaved: () => void }) {
  const { loc } = useStaff();
  const [name, setName] = useState(group?.name ?? "");
  const [min, setMin] = useState(String(group?.min_select ?? 0));
  const [max, setMax] = useState(String(group?.max_select ?? 1));
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const minN = Number(min);
  const maxN = Number(max);
  const boundsError =
    !Number.isInteger(minN) || !Number.isInteger(maxN) || minN < 0
      ? "Whole numbers only"
      : maxN < 1 || maxN > 50
        ? "Maximum must be between 1 and 50"
        : minN > maxN
          ? "Minimum cannot exceed maximum"
          : null;

  async function save(e: React.FormEvent) {
    e.preventDefault();
    if (busy || boundsError || !name.trim()) return;
    setBusy(true);
    setError(null);
    const body = { name: name.trim(), min_select: minN, max_select: maxN };
    try {
      if (group) await api(loc(`/menu/modifier-groups/${group.id}`), { method: "PATCH", body });
      else await api(loc("/menu/modifier-groups"), { method: "POST", body });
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
      title={group ? `Edit ${group.name}` : "New modifier group"}
      size="sm"
      footer={
        <>
          <Button variant="secondary" onClick={onClose}>
            Cancel
          </Button>
          <Button type="submit" form="group-form" loading={busy} disabled={!!boundsError || !name.trim()}>
            Save
          </Button>
        </>
      }
    >
      <form id="group-form" onSubmit={save} className="flex flex-col gap-3" noValidate>
        <Field label="Name" hint={`${name.length}/${NAME_MAX.group} characters`}>{(id) => <Input id={id} value={name} onChange={(e) => setName(e.target.value)} maxLength={NAME_MAX.group} />}</Field>
        <div className="grid grid-cols-2 gap-3">
          <Field label="Minimum choices" hint="0 = optional">
            {(id) => <Input id={id} type="number" min={0} value={min} onChange={(e) => setMin(e.target.value)} />}
          </Field>
          <Field label="Maximum choices" error={boundsError}>
            {(id) => <Input id={id} type="number" min={1} max={50} value={max} onChange={(e) => setMax(e.target.value)} />}
          </Field>
        </div>
        {error && <Alert>{error}</Alert>}
      </form>
    </Modal>
  );
}

function OptionForm({
  group,
  option,
  currency,
  onClose,
  onSaved,
}: {
  group: GroupOut;
  option: OptionOut | null;
  currency: string;
  onClose: () => void;
  onSaved: () => void;
}) {
  const { loc } = useStaff();
  const [name, setName] = useState(option?.name ?? "");
  const [delta, setDelta] = useState(option ? minorToInput(option.price_delta_minor, currency) : "0");
  const [sort, setSort] = useState(String(option?.sort ?? group.options.length));
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const deltaMinor = parseMoney(delta, currency);

  async function save(e: React.FormEvent) {
    e.preventDefault();
    if (busy || deltaMinor === null || !name.trim()) return;
    setBusy(true);
    setError(null);
    const body = { name: name.trim(), price_delta_minor: deltaMinor, sort: Number(sort) || 0 };
    try {
      if (option) await api(loc(`/menu/modifier-options/${option.id}`), { method: "PATCH", body });
      else await api(loc(`/menu/modifier-groups/${group.id}/options`), { method: "POST", body });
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
      title={option ? `Edit option` : `Add option to ${group.name}`}
      size="sm"
      footer={
        <>
          <Button variant="secondary" onClick={onClose}>
            Cancel
          </Button>
          <Button type="submit" form="option-form" loading={busy} disabled={deltaMinor === null || !name.trim()}>
            Save
          </Button>
        </>
      }
    >
      <form id="option-form" onSubmit={save} className="flex flex-col gap-3" noValidate>
        <Field label="Name" hint={`${name.length}/${NAME_MAX.option} characters`}>{(id) => <Input id={id} value={name} onChange={(e) => setName(e.target.value)} maxLength={NAME_MAX.option} />}</Field>
        <Field label={`Extra price (${currency})`} hint="0 for no charge; negative prices are not allowed" error={delta && deltaMinor === null ? "Enter an amount like 1.50" : null}>
          {(id) => <Input id={id} inputMode="decimal" value={delta} onChange={(e) => setDelta(e.target.value)} />}
        </Field>
        <Field label="Sort order">{(id) => <Input id={id} type="number" value={sort} onChange={(e) => setSort(e.target.value)} />}</Field>
        {error && <Alert>{error}</Alert>}
      </form>
    </Modal>
  );
}
