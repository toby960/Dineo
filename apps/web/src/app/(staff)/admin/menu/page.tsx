"use client";

import { useState } from "react";
import { Alert, Badge, Button, Card, ConfirmDialog, EmptyState, Field, Input, Modal, PageHeader, Table } from "@/components/ui";
import { api, ApiError } from "@/lib/api/client";
import type { CategoryOut, DraftOut, ItemOut, SettingsOut, StationList, VersionSummaryOut } from "@/lib/api/types";
import { staffError } from "@/lib/errors";
import { allergenLabel, dietaryLabel } from "@/lib/menu-codes";
import { formatMoney } from "@/lib/money";
import { useStaff } from "@/lib/staff/context";
import { useAction } from "@/lib/useAction";
import { detailText, formatDateTime, LoadState, Section, useLoad } from "../_shared";
import { GroupsPanel } from "./GroupsPanel";
import { ItemForm } from "./ItemForm";
import { StationsPanel } from "./StationsPanel";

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

  return (
    <div>
      <PageHeader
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
                New category
              </Button>
              <Button onClick={() => void action.run("publish", publish)} loading={action.busy === "publish"}>
                Publish menu
              </Button>
            </>
          )
        }
      />
      <div className="mb-4 flex flex-col gap-2">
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

      {draft.categories.length === 0 && <EmptyState title="No categories yet">Create a category, then add items to it.</EmptyState>}

      {draft.categories.map((cat) => (
        <Section
          key={cat.id}
          title={`${cat.name}${cat.is_active ? "" : " (inactive)"}`}
          actions={
            canManage && (
              <>
                <Button size="sm" variant="secondary" onClick={() => setItemEdit({ item: null, categoryId: cat.id })}>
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
            <p className="rounded-lg border border-dashed border-ink-300 p-3 text-sm text-ink-500">No items in this category.</p>
          ) : (
            <Table>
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
                  <tr key={item.id} className={item.is_available ? "" : "bg-red-50/40"}>
                    <td>
                      <div className="font-medium">{item.name}</div>
                      {item.dietary_labels.length > 0 && (
                        <div className="text-xs text-ink-500">{item.dietary_labels.map(dietaryLabel).join(" · ")}</div>
                      )}
                      {item.modifier_group_ids.length > 0 && (
                        <div className="text-xs text-ink-500">
                          Modifiers: {item.modifier_group_ids.map((g) => draft.modifier_groups.find((x) => x.id === g)?.name ?? "?").join(", ")}
                        </div>
                      )}
                    </td>
                    <td className="whitespace-nowrap">{formatMoney(item.price_minor, currency)}</td>
                    <td className="max-w-56">
                      {item.allergen_info_verified ? (
                        <span>{item.allergens.length ? item.allergens.map(allergenLabel).join(", ") : "None declared"}</span>
                      ) : (
                        <Badge tone="warning">Not verified</Badge>
                      )}
                    </td>
                    <td className="text-xs">{item.station_ids.length ? item.station_ids.map(stationName).join(", ") : "Default"}</td>
                    <td>
                      <div className="flex flex-wrap gap-1">
                        {item.is_available ? <Badge tone="success">Available</Badge> : <Badge tone="danger">86’d</Badge>}
                        {!item.is_active && <Badge>Inactive</Badge>}
                      </div>
                    </td>
                    <td className="text-right">
                      <div className="flex justify-end gap-1">
                        {canToggle && (
                          <Button
                            size="sm"
                            variant={item.is_available ? "secondary" : "primary"}
                            loading={action.busy === `avail-${item.id}`}
                            onClick={() => void toggleItem(item)}
                            title={item.is_available ? "Mark unavailable now (86)" : "Mark available again"}
                            aria-label={`${item.is_available ? "86 item" : "Un-86"}: ${item.name}`}
                          >
                            {item.is_available ? "86 item" : "Un-86"}
                          </Button>
                        )}
                        {canManage && (
                          <>
                            <Button size="sm" variant="ghost" onClick={() => setItemEdit({ item, categoryId: cat.id })} aria-label={`Edit ${item.name}`}>
                              Edit
                            </Button>
                            <Button
                              size="sm"
                              variant="ghost"
                              onClick={() => setConfirmDel({ kind: "item", id: item.id, name: item.name })}
                              aria-label={`Delete ${item.name}`}
                            >
                              Delete
                            </Button>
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

      {stations && <StationsPanel stations={stationList} canManage={canStations} onChanged={reload} />}

      <Section title="Published versions">
        {versions.length === 0 ? (
          <p className="text-sm text-ink-500">No versions published yet.</p>
        ) : (
          <Card className="divide-y divide-ink-100">
            {versions.map((v) => (
              <div key={v.id} className="flex flex-wrap items-center gap-3 px-4 py-2 text-sm">
                <span className="font-medium">Version {v.number}</span>
                {v.is_current && <Badge tone="success">Live</Badge>}
                <span className="text-ink-500">{v.item_count} items</span>
                <span className="ml-auto text-ink-500">{formatDateTime(v.published_at, settings?.settings.timezone)}</span>
              </div>
            ))}
          </Card>
        )}
      </Section>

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
        <Field label="Name">{(id) => <Input id={id} value={name} onChange={(e) => setName(e.target.value)} maxLength={200} />}</Field>
        <Field label="Sort order">{(id) => <Input id={id} type="number" value={sort} onChange={(e) => setSort(e.target.value)} />}</Field>
        <label className="flex items-center gap-2 text-sm">
          <input type="checkbox" className="h-4 w-4 accent-brand-600" checked={active} onChange={(e) => setActive(e.target.checked)} />
          Active
        </label>
        {error && <Alert>{error}</Alert>}
      </form>
    </Modal>
  );
}
