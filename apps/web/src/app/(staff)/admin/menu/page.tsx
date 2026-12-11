"use client";

import { useState } from "react";
import { Alert, Badge, Button, Checkbox, ConfirmDialog, EmptyState, Field, Icon, type IconName, Input, Modal, PageHeader, Table } from "@/components/ui";
import { api, ApiError } from "@/lib/api/client";
import type { CategoryOut, DraftOut, ItemOut, SettingsOut, StationList, VersionSummaryOut } from "@/lib/api/types";
import { staffError } from "@/lib/errors";
import { allergenLabel, dietaryLabel } from "@/lib/menu-codes";
import { formatMoney } from "@/lib/money";
import { useStaff } from "@/lib/staff/context";
import { useAction } from "@/lib/useAction";
import { detailText, FLUSH_TABLE, formatDateTime, IconButton, IconTile, LoadState, Section, useLoad } from "../_shared";
import { GroupsPanel } from "./GroupsPanel";
import { ItemForm } from "./ItemForm";
import { StationsPanel } from "./StationsPanel";
import { NAME_MAX } from "@/lib/staff/validation";

interface MenuData {
  draft: DraftOut;
  settings: SettingsOut | null;
  stations: StationList | null;
  versions: VersionSummaryOut[];
}

export default function MenuAdminPage() {
  const { loc, location, can } = useStaff();
  const canManage = can("menu.manage");
  const canToggle = canManage || can("kitchen.operate");
  const canStations = can("settings.manage");
  const { data, error, loading, reload } = useLoad<MenuData>(
    async (signal) => {
      const [draft, settings, stations, versions] = await Promise.all([
        api<DraftOut>(loc("/menu/draft"), { signal }),
        api<SettingsOut>(loc("/settings"), { signal }).catch(() => null),
        api<StationList>(loc("/kitchen/stations"), { signal }).catch(() => null),
        api<VersionSummaryOut[]>(loc("/menu/versions"), { signal }).catch(() => []),
      ]);
      return { draft, settings, stations, versions };
    },
    [location.id],
  );
  const action = useAction();
  const [itemEdit, setItemEdit] = useState<{ item: ItemOut | null; categoryId: string | null } | null>(null);
  const [catEdit, setCatEdit] = useState<CategoryOut | "new" | null>(null);
  const [confirmDel, setConfirmDel] = useState<{ kind: "item" | "category"; id: string; name: string } | null>(null);
  const [published, setPublished] = useState<string | null>(null);
  const [publishProblems, setPublishProblems] = useState<string[] | null>(null);

  if (!data) return <LoadState loading={loading} error={error} />;
  const { draft, settings, stations, versions } = data;
  const currency = settings?.settings.currency ?? "USD";
  const taxCategories = settings?.settings.tax_rates?.map((t) => t.category) ?? ["standard"];
  const stationList = stations?.stations ?? [];
  const stationName = (id: string) => stationList.find((s) => s.id === id)?.name ?? "Unknown station";
  const categories: CategoryOut[] = draft.categories.map(({ id, name, sort, is_active }) => ({ id, name, sort, is_active }));

  async function publish() {
    setPublished(null);
    setPublishProblems(null);
    try {
      const v = await api<VersionSummaryOut>(loc("/menu/publish"), { method: "POST" });
      setPublished(`Published version ${v.number} (${v.item_count} items). Guests now see this menu.`);
      reload();
    } catch (e) {
      if (e instanceof ApiError && e.code === "MENU_NOT_PUBLISHABLE") {
        setPublishProblems(e.details.length ? e.details.map(detailText) : [e.message]);
      } else {
        setPublishProblems([staffError(e)]);
      }
    }
  }

  async function toggleItem(item: ItemOut) {
    const ok = await action.run(`avail-${item.id}`, () =>
      api(loc(`/menu/items/${item.id}/availability`), { method: "PATCH", body: { is_available: !item.is_available } }).then(() => true),
    );
    if (ok) reload();
  }

  async function doDelete() {
    if (!confirmDel) return;
    const path = confirmDel.kind === "item" ? `/menu/items/${confirmDel.id}` : `/menu/categories/${confirmDel.id}`;
    const ok = await action.run("delete", async () => {
      try {
        await api(loc(path), { method: "DELETE" });
        return true;
      } catch (e) {
        if (e instanceof ApiError && e.code === "CATEGORY_NOT_EMPTY") {
          throw new Error("This category still has items. Move or delete them first.");
        }
        throw e;
      }
    });
    if (ok) {
      setConfirmDel(null);
      reload();
    }
  }

  const allItems = draft.categories.flatMap((c) => c.items);
  const unavailableCount = allItems.filter((i) => !i.is_available).length;
  const unverifiedCount = allItems.filter((i) => !i.allergen_info_verified).length;

  return (
    <div>
      <PageHeader
        eyebrow="Catalog"
        title="Menu"
        subtitle={
          draft.current_version_number
            ? `Live menu: version ${draft.current_version_number}`
            : "Nothing published yet — guests cannot order until you publish."
        }
        actions={
          canManage && (
            <>
              <Button variant="secondary" onClick={() => setCatEdit("new")}>
                <Icon name="plus" className="h-4 w-4" strokeWidth={2} />
                New category
              </Button>
              <Button onClick={() => void action.run("publish", publish)} loading={action.busy === "publish"}>
                {action.busy !== "publish" && <Icon name="sparkles" className="h-4 w-4" strokeWidth={2} />}
                Publish menu
              </Button>
            </>
          )
        }
      />

      <div className="mb-5 grid grid-cols-2 gap-3 lg:grid-cols-4">
        <Summary icon="layers" label="Categories" value={draft.categories.length} />
        <Summary icon="utensils" label="Menu items" value={allItems.length} />
        <Summary icon="ban" label="Unavailable (86)" value={unavailableCount} tone={unavailableCount ? "danger" : "neutral"} />
        <Summary icon="shield" label="Allergens unverified" value={unverifiedCount} tone={unverifiedCount ? "warning" : "neutral"} />
      </div>

      <div className="mb-6 flex flex-col gap-2">
        <Alert tone="info">
          Changes are drafts until you publish. Availability (86) applies immediately without publishing.
        </Alert>
        {published && <Alert tone="success">{published}</Alert>}
        {publishProblems && (
          <Alert>
            <p className="font-medium">The menu could not be published:</p>
            <ul className="ml-4 list-disc">
              {publishProblems.map((p, i) => (
                <li key={i}>{p}</li>
              ))}
            </ul>
          </Alert>
        )}
        {action.error && !confirmDel && <Alert>{action.error}</Alert>}
      </div>

      {draft.categories.length === 0 && (
        <div className="mb-8">
          <EmptyState title="No categories yet" icon="menu">
            Create a category, then add items to it.
          </EmptyState>
        </div>
      )}

      {draft.categories.map((cat) => (
        <Section
          key={cat.id}
          card
          title={`${cat.name}${cat.is_active ? "" : " (inactive)"}`}
          meta={
            <span className="tabular rounded-full bg-ink-100 px-2 py-0.5 text-xs font-semibold text-ink-600">
              {cat.items.length} {cat.items.length === 1 ? "item" : "items"}
            </span>
          }
          actions={
            canManage && (
              <>
                <Button size="sm" variant="secondary" onClick={() => setItemEdit({ item: null, categoryId: cat.id })}>
                  <Icon name="plus" className="h-3.5 w-3.5" strokeWidth={2.25} />
                  Add item
                </Button>
                <Button size="sm" variant="ghost" onClick={() => setCatEdit(cat)}>
                  Edit category
                </Button>
                <Button size="sm" variant="ghost" onClick={() => setConfirmDel({ kind: "category", id: cat.id, name: cat.name })}>
                  Delete
                </Button>
              </>
            )
          }
        >
          {cat.items.length === 0 ? (
            <p className="m-5 rounded-xl border border-dashed border-ink-300 bg-ink-50/60 p-4 text-center text-sm text-ink-500">
              No items in this category.
            </p>
          ) : (
            <Table className={FLUSH_TABLE}>
              <thead>
                <tr>
                  <th scope="col">Item</th>
                  <th scope="col">Price</th>
                  <th scope="col">Allergens</th>
                  <th scope="col">Stations</th>
                  <th scope="col">Status</th>
                  <th scope="col"><span className="sr-only">Actions</span></th>
                </tr>
              </thead>
              <tbody>
                {cat.items.map((item) => (
                  <tr
                    key={item.id}
                    className={
                      item.is_available ? "" : "bg-red-50/50 [&>td:first-child]:shadow-[inset_3px_0_0_var(--color-red-500)]"
                    }
                  >
                    <td className="min-w-44">
                      <div className="font-semibold text-ink-900 [overflow-wrap:anywhere]">{item.name}</div>
                      {item.dietary_labels.length > 0 && (
                        <div className="mt-0.5 flex items-center gap-1 text-xs text-emerald-800">
                          <Icon name="leaf" className="h-3 w-3" strokeWidth={2} />
                          {item.dietary_labels.map(dietaryLabel).join(" · ")}
                        </div>
                      )}
                      {item.modifier_group_ids.length > 0 && (
                        <div className="mt-0.5 text-xs text-ink-500">
                          Modifiers: {item.modifier_group_ids.map((g) => draft.modifier_groups.find((x) => x.id === g)?.name ?? "?").join(", ")}
                        </div>
                      )}
                    </td>
                    <td className="whitespace-nowrap font-semibold text-ink-900">{formatMoney(item.price_minor, currency)}</td>
                    <td className="max-w-56 text-ink-700">
                      {item.allergen_info_verified ? (
                        <span>{item.allergens.length ? item.allergens.map(allergenLabel).join(", ") : "None declared"}</span>
                      ) : (
                        <Badge tone="warning" dot className="whitespace-nowrap">
                          Not verified
                        </Badge>
                      )}
                    </td>
                    <td>
                      <div className="flex flex-wrap gap-1">
                        {(item.station_ids.length ? item.station_ids.map(stationName) : ["Default"]).map((n, i) => (
                          <span key={i} className="whitespace-nowrap rounded-md bg-ink-100 px-1.5 py-0.5 text-xs font-medium text-ink-700">
                            {n}
                          </span>
                        ))}
                      </div>
                    </td>
                    <td>
                      <div className="flex flex-wrap gap-1">
                        {item.is_available ? (
                          <Badge tone="success" dot>
                            Available
                          </Badge>
                        ) : (
                          <Badge tone="danger" dot>
                            86’d
                          </Badge>
                        )}
                        {!item.is_active && <Badge>Inactive</Badge>}
                      </div>
                    </td>
                    <td className="text-right">
                      <div className="flex items-center justify-end gap-1">
                        {canToggle && (
                          <Button
                            size="sm"
                            variant={item.is_available ? "secondary" : "primary"}
                            className="whitespace-nowrap"
                            loading={action.busy === `avail-${item.id}`}
                            onClick={() => void toggleItem(item)}
                            title={item.is_available ? "Mark unavailable now (86)" : "Mark available again"}
                            aria-label={`${item.is_available ? "86 item" : "Un-86"}: ${item.name}`}
                          >
                            {action.busy !== `avail-${item.id}` && (
                              <Icon name={item.is_available ? "ban" : "check"} className="h-3.5 w-3.5" strokeWidth={2.25} />
                            )}
                            {item.is_available ? "86 item" : "Un-86"}
                          </Button>
                        )}
                        {canManage && (
                          <>
                            <IconButton icon="pencil" label={`Edit ${item.name}`} onClick={() => setItemEdit({ item, categoryId: cat.id })} />
                            <IconButton
                              icon="trash"
                              label={`Delete ${item.name}`}
                              danger
                              onClick={() => setConfirmDel({ kind: "item", id: item.id, name: item.name })}
                            />
                          </>
                        )}
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </Table>
          )}
        </Section>
      ))}

      <GroupsPanel groups={draft.modifier_groups} currency={currency} canManage={canManage} canToggle={canToggle} onChanged={reload} />

      <div className="grid items-start gap-x-6 xl:grid-cols-[3fr_2fr]">
        {stations && <StationsPanel stations={stationList} canManage={canStations} onChanged={reload} />}

        <Section title="Published versions" icon="history" card description="Each publish is kept so orders can be traced to a menu.">
          {versions.length === 0 ? (
            <p className="px-5 py-6 text-sm text-ink-500">No versions published yet.</p>
          ) : (
            <ol className="divide-y divide-ink-100">
              {versions.map((v) => (
                <li key={v.id} className="flex flex-wrap items-center gap-3 px-5 py-3 text-sm">
                  <span
                    aria-hidden="true"
                    className={
                      v.is_current
                        ? "h-2.5 w-2.5 rounded-full bg-emerald-500 ring-4 ring-emerald-100"
                        : "h-2.5 w-2.5 rounded-full bg-ink-300 ring-4 ring-ink-100"
                    }
                  />
                  <span className="font-semibold text-ink-900">Version {v.number}</span>
                  {v.is_current && <Badge tone="success">Live</Badge>}
                  <span className="tabular text-ink-500">{v.item_count} items</span>
                  <span className="tabular ml-auto text-ink-500">{formatDateTime(v.published_at, settings?.settings.timezone)}</span>
                </li>
              ))}
            </ol>
          )}
        </Section>
      </div>

      {itemEdit && (
        <ItemForm
          item={itemEdit.item}
          defaultCategoryId={itemEdit.categoryId}
          categories={categories}
          groups={draft.modifier_groups}
          stations={stationList}
          currency={currency}
          taxCategories={taxCategories}
          onClose={() => setItemEdit(null)}
          onSaved={() => {
            setItemEdit(null);
            reload();
          }}
        />
      )}
      {catEdit && (
        <CategoryForm
          category={catEdit === "new" ? null : catEdit}
          nextSort={draft.categories.length}
          onClose={() => setCatEdit(null)}
          onSaved={() => {
            setCatEdit(null);
            reload();
          }}
        />
      )}
      <ConfirmDialog
        open={!!confirmDel}
        title={confirmDel?.kind === "item" ? "Delete item?" : "Delete category?"}
        confirmLabel="Delete"
        tone="danger"
        busy={action.busy === "delete"}
        error={action.error}
        onConfirm={() => void doDelete()}
        onCancel={() => {
          setConfirmDel(null);
          action.setError(null);
        }}
      >
        <p>
          Delete “{confirmDel?.name}” from the draft? The live menu keeps it until you publish again. To stop selling it right
          now, use 86 instead.
        </p>
      </ConfirmDialog>
    </div>
  );
}

function Summary({
  icon,
  label,
  value,
  tone = "neutral",
}: {
  icon: IconName;
  label: string;
  value: number;
  tone?: "neutral" | "danger" | "warning";
}) {
  return (
    <div className="flex items-center gap-3 rounded-2xl border border-ink-200 bg-white px-4 py-3 shadow-xs">
      <IconTile icon={icon} tone={tone} />
      <div className="min-w-0">
        <p className="truncate text-xs font-medium text-ink-500">{label}</p>
        <p className="tabular text-lg font-semibold leading-tight text-ink-900">{value}</p>
      </div>
    </div>
  );
}

function CategoryForm({
  category,
  nextSort,
  onClose,
  onSaved,
}: {
  category: CategoryOut | null;
  nextSort: number;
  onClose: () => void;
  onSaved: () => void;
}) {
  const { loc } = useStaff();
  const [name, setName] = useState(category?.name ?? "");
  const [sort, setSort] = useState(String(category?.sort ?? nextSort));
  const [active, setActive] = useState(category?.is_active ?? true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function save(e: React.FormEvent) {
    e.preventDefault();
    if (busy || !name.trim()) return;
    setBusy(true);
    setError(null);
    const body = { name: name.trim(), sort: Number(sort) || 0, is_active: active };
    try {
      if (category) await api(loc(`/menu/categories/${category.id}`), { method: "PATCH", body });
      else await api(loc("/menu/categories"), { method: "POST", body });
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
      title={category ? "Edit category" : "New category"}
      size="sm"
      footer={
        <>
          <Button variant="secondary" onClick={onClose}>
            Cancel
          </Button>
          <Button type="submit" form="category-form" loading={busy} disabled={!name.trim()}>
            Save
          </Button>
        </>
      }
    >
      <form id="category-form" onSubmit={save} className="flex flex-col gap-3" noValidate>
        <Field label="Name" hint={`${name.length}/${NAME_MAX.category} characters`}>{(id) => <Input id={id} value={name} onChange={(e) => setName(e.target.value)} maxLength={NAME_MAX.category} />}</Field>
        <Field label="Sort order">{(id) => <Input id={id} type="number" value={sort} onChange={(e) => setSort(e.target.value)} />}</Field>
        <Checkbox
          label="Active"
          description="Inactive categories are left out when the menu is published."
          checked={active}
          onChange={(e) => setActive(e.target.checked)}
          className="rounded-xl border border-ink-200 bg-ink-50/60 p-3"
        />
        {error && <Alert>{error}</Alert>}
      </form>
    </Modal>
  );
}
