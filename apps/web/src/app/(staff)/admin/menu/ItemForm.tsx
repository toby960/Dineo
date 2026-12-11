"use client";

import { useState } from "react";
import clsx from "clsx";
import { Alert, Button, Checkbox, Field, Icon, type IconName, Input, Modal, Select, Textarea } from "@/components/ui";
import { api } from "@/lib/api/client";
import type { CategoryOut, GroupOut, ItemIn, ItemOut, StationOut } from "@/lib/api/types";
import { staffError } from "@/lib/errors";
import { ALLERGENS, DIETARY } from "@/lib/menu-codes";
import { formatMoney, parseMoney } from "@/lib/money";
import { useStaff } from "@/lib/staff/context";
import { minorToInput } from "../_shared";
import { NAME_MAX } from "@/lib/staff/validation";

interface Props {
  item: ItemOut | null; // null = create
  defaultCategoryId: string | null;
  categories: CategoryOut[];
  groups: GroupOut[];
  stations: StationOut[];
  currency: string;
  taxCategories: string[];
  onClose: () => void;
  onSaved: () => void;
}

function toggle(list: string[], v: string): string[] {
  return list.includes(v) ? list.filter((x) => x !== v) : [...list, v];
}

export function ItemForm({ item, defaultCategoryId, categories, groups, stations, currency, taxCategories, onClose, onSaved }: Props) {
  const { loc } = useStaff();
  const [categoryId, setCategoryId] = useState(item?.category_id ?? defaultCategoryId ?? categories[0]?.id ?? "");
  const [name, setName] = useState(item?.name ?? "");
  const [description, setDescription] = useState(item?.description ?? "");
  const [price, setPrice] = useState(item ? minorToInput(item.price_minor, currency) : "");
  const [taxCategory, setTaxCategory] = useState(item?.tax_category ?? "standard");
  const [imageUrl, setImageUrl] = useState(item?.image_url ?? "");
  const [allergens, setAllergens] = useState<string[]>(item?.allergens ?? []);
  const [verified, setVerified] = useState(item?.allergen_info_verified ?? false);
  const [dietary, setDietary] = useState<string[]>(item?.dietary_labels ?? []);
  const [stationIds, setStationIds] = useState<string[]>(item?.station_ids ?? []);
  const [groupIds, setGroupIds] = useState<string[]>(item?.modifier_group_ids ?? []);
  const [sort, setSort] = useState(String(item?.sort ?? 0));
  const [active, setActive] = useState(item?.is_active ?? true);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const priceMinor = parseMoney(price, currency);
  const priceError = price && priceMinor === null ? `Enter an amount like 12.50` : null;
  const taxOptions = Array.from(new Set(["standard", ...taxCategories, taxCategory]));

  async function save(e: React.FormEvent) {
    e.preventDefault();
    if (busy) return;
    if (!name.trim() || priceMinor === null || !categoryId) {
      setError("Name, category and a valid price are required.");
      return;
    }
    setBusy(true);
    setError(null);
    const body: ItemIn = {
      category_id: categoryId,
      name: name.trim(),
      description: description.trim(),
      price_minor: priceMinor,
      tax_category: taxCategory,
      image_url: imageUrl.trim() || null,
      allergens,
      allergen_info_verified: verified,
      dietary_labels: dietary,
      station_ids: stationIds,
      sort: Number(sort) || 0,
      is_active: active,
    };
    try {
      const saved = item
        ? await api<ItemOut>(loc(`/menu/items/${item.id}`), { method: "PATCH", body })
        : await api<ItemOut>(loc("/menu/items"), { method: "POST", body });
      const before = item?.modifier_group_ids ?? [];
      if (JSON.stringify(before) !== JSON.stringify(groupIds)) {
        await api(loc(`/menu/items/${saved.id}/modifier-groups`), { method: "PUT", body: { group_ids: groupIds } });
      }
      onSaved();
    } catch (err) {
      setError(staffError(err));
    } finally {
      setBusy(false);
    }
  }

  function moveGroup(id: string, dir: -1 | 1) {
    const i = groupIds.indexOf(id);
    const j = i + dir;
    if (i < 0 || j < 0 || j >= groupIds.length) return;
    const next = [...groupIds];
    [next[i], next[j]] = [next[j], next[i]];
    setGroupIds(next);
  }

  return (
    <Modal
      open
      onClose={onClose}
      title={item ? `Edit ${item.name}` : "New menu item"}
      size="lg"
      footer={
        <>
          <Button variant="secondary" onClick={onClose} disabled={busy}>
            Cancel
          </Button>
          <Button type="submit" form="item-form" loading={busy}>
            Save draft
          </Button>
        </>
      }
    >
      <form id="item-form" onSubmit={save} className="flex flex-col gap-7" noValidate>
        <Group icon="utensils" title="Basics">
          <Field label="Name" hint={`${name.length}/${NAME_MAX.item} characters`}>{(id) => <Input id={id} value={name} onChange={(e) => setName(e.target.value)} required maxLength={NAME_MAX.item} />}</Field>
          <Field label="Category">
            {(id) => (
              <Select id={id} value={categoryId} onChange={(e) => setCategoryId(e.target.value)}>
                {categories.map((c) => (
                  <option key={c.id} value={c.id}>
                    {c.name}
                  </option>
                ))}
              </Select>
            )}
          </Field>
          <div className="sm:col-span-2">
            <Field label="Description">
              {(id) => <Textarea id={id} value={description} onChange={(e) => setDescription(e.target.value)} maxLength={2000} />}
            </Field>
          </div>
          <Field
            label={`Price (${currency})`}
            hint={priceMinor !== null ? `Shown to guests as ${formatMoney(priceMinor, currency)}` : "e.g. 12.50"}
            error={priceError}
          >
            {(id) => <Input id={id} inputMode="decimal" value={price} onChange={(e) => setPrice(e.target.value)} required className="tabular" />}
          </Field>
          <Field label="Tax category">
            {(id) => (
              <Select id={id} value={taxCategory} onChange={(e) => setTaxCategory(e.target.value)}>
                {taxOptions.map((t) => (
                  <option key={t} value={t}>
                    {t}
                  </option>
                ))}
              </Select>
            )}
          </Field>
        </Group>

        <Group icon="sparkles" title="Display">
          <Field label="Image URL (optional, https)">
            {(id) => <Input id={id} type="url" value={imageUrl} onChange={(e) => setImageUrl(e.target.value)} placeholder="https://…" />}
          </Field>
          <Field label="Sort order">{(id) => <Input id={id} type="number" value={sort} onChange={(e) => setSort(e.target.value)} />}</Field>
          <div className="sm:col-span-2">
            <Checkbox
              label="Active (included when the menu is published)"
              checked={active}
              onChange={(e) => setActive(e.target.checked)}
              className="rounded-xl border border-ink-200 bg-ink-50/60 p-3"
            />
          </div>
        </Group>

        <Group icon="shield" title="Allergens & dietary">
          <fieldset className="sm:col-span-2">
            <legend className="mb-2 text-[13px] font-semibold text-ink-700">Allergens</legend>
            <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
              {Object.entries(ALLERGENS).map(([code, label]) => (
                <Checkbox
                  key={code}
                  label={label}
                  checked={allergens.includes(code)}
                  onChange={() => setAllergens(toggle(allergens, code))}
                  className={tile}
                />
              ))}
            </div>
            <div
              className={clsx(
                "mt-3 rounded-xl border p-3 transition-colors",
                verified ? "border-emerald-200 bg-emerald-50/70" : "border-amber-200 bg-amber-50/70",
              )}
            >
              <Checkbox
                label="Allergen information verified"
                description="Only tick this when the list above has been checked against the recipe. Unverified items tell guests to ask staff before ordering, and no allergen list is shown as safe."
                checked={verified}
                onChange={(e) => setVerified(e.target.checked)}
              />
            </div>
          </fieldset>
          <fieldset className="sm:col-span-2">
            <legend className="mb-2 text-[13px] font-semibold text-ink-700">Dietary labels</legend>
            <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
              {Object.entries(DIETARY).map(([code, label]) => (
                <Checkbox key={code} label={label} checked={dietary.includes(code)} onChange={() => setDietary(toggle(dietary, code))} className={tile} />
              ))}
            </div>
          </fieldset>
        </Group>

        <Group icon="kitchen" title="Kitchen & modifiers">
          <fieldset className="sm:col-span-2">
            <legend className="mb-2 text-[13px] font-semibold text-ink-700">Kitchen stations</legend>
            {stations.length === 0 ? (
              <p className="text-sm text-ink-500">No stations visible; the default station is used.</p>
            ) : (
              <>
                <div className="grid grid-cols-2 gap-2 sm:grid-cols-3">
                  {stations.map((s) => (
                    <Checkbox
                      key={s.id}
                      label={`${s.name}${s.is_default ? " (default)" : ""}${s.is_active ? "" : " (inactive)"}`}
                      checked={stationIds.includes(s.id)}
                      onChange={() => setStationIds(toggle(stationIds, s.id))}
                      className={tile}
                    />
                  ))}
                </div>
                <p className="mt-2 text-xs text-ink-500">None selected ⇒ routed to the default station.</p>
              </>
            )}
          </fieldset>

          <fieldset className="sm:col-span-2">
            <legend className="mb-2 text-[13px] font-semibold text-ink-700">Modifier groups (in display order)</legend>
            {groups.length === 0 && <p className="text-sm text-ink-500">No modifier groups yet.</p>}
            <div className="grid gap-2 sm:grid-cols-2">
              {groups.map((g) => (
                <Checkbox
                  key={g.id}
                  label={g.name}
                  description={`Choose ${g.min_select}–${g.max_select} · ${g.options.length} options`}
                  checked={groupIds.includes(g.id)}
                  onChange={() => setGroupIds(toggle(groupIds, g.id))}
                  className={tile}
                />
              ))}
            </div>
            {groupIds.length > 1 && (
              <ol className="mt-3 flex flex-col divide-y divide-ink-100 rounded-xl border border-ink-200 bg-ink-50/50 text-sm" aria-label="Attached group order">
                {groupIds.map((gid, i) => (
                  <li key={gid} className="flex items-center gap-2 px-3 py-1.5">
                    <span className="tabular inline-flex h-6 w-6 items-center justify-center rounded-md bg-white text-xs font-semibold text-ink-600 ring-1 ring-ink-200">
                      {i + 1}.
                    </span>
                    <span className="flex-1 font-medium text-ink-900">{groups.find((g) => g.id === gid)?.name ?? gid}</span>
                    <Button type="button" size="sm" variant="ghost" className="w-8 px-0" onClick={() => moveGroup(gid, -1)} disabled={i === 0} aria-label="Move up">
                      <Icon name="arrowUp" className="h-4 w-4" />
                    </Button>
                    <Button
                      type="button"
                      size="sm"
                      variant="ghost"
                      className="w-8 px-0"
                      onClick={() => moveGroup(gid, 1)}
                      disabled={i === groupIds.length - 1}
                      aria-label="Move down"
                    >
                      <Icon name="arrowDown" className="h-4 w-4" />
                    </Button>
                  </li>
                ))}
              </ol>
            )}
          </fieldset>
        </Group>

        {error && <Alert>{error}</Alert>}
      </form>
    </Modal>
  );
}

const tile =
  "rounded-xl border border-ink-200 bg-white px-3 py-2.5 transition-colors hover:border-ink-300 has-[:checked]:border-brand-300 has-[:checked]:bg-brand-50/60";

/** Titled group of form fields inside the item dialog. */
function Group({ icon, title, children }: { icon: IconName; title: string; children: React.ReactNode }) {
  return (
    <div>
      <h3 className="mb-3 flex items-center gap-2 border-b border-ink-100 pb-2 text-xs font-semibold uppercase tracking-wider text-ink-500">
        <Icon name={icon} className="h-3.5 w-3.5 text-brand-600" strokeWidth={2} />
        {title}
      </h3>
      <div className="grid gap-4 sm:grid-cols-2">{children}</div>
    </div>
  );
}
