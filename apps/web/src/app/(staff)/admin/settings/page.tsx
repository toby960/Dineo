"use client";

import { useState } from "react";
import { Alert, Button, Card, Checkbox, Field, Input, PageHeader, Select } from "@/components/ui";
import { api, ApiError } from "@/lib/api/client";
import type { LocationSettings, LocationSettingsInput, SettingsOut } from "@/lib/api/types";
import { staffError } from "@/lib/errors";
import { useStaff } from "@/lib/staff/context";
import { detailText, LoadState, useLoad } from "../_shared";

interface Profile {
  display_name: string;
  description: string;
  contact_phone: string;
  contact_email: string;
}

const PERCENT_RE = /^\d{1,3}(\.\d{1,4})?$/;

export default function SettingsPage() {
  const { loc, location } = useStaff();
  const { data, error, loading, reload } = useLoad<SettingsOut>((signal) => api<SettingsOut>(loc("/settings"), { signal }), [location.id]);
  const [savedVersion, setSavedVersion] = useState<number | null>(null);
  if (!data) {
    return (
      <div>
        <PageHeader title="Settings" />
        <LoadState loading={loading} error={error} />
      </div>
    );
  }
  // key forces the form to re-initialise from the server copy after save/reload.
  return (
    <div>
      <PageHeader title="Settings" subtitle={`${location.name} · settings version ${data.version}`} />
      {savedVersion === data.version && (
        <div className="mb-4">
          <Alert tone="success">Settings saved. New orders and bills use them from now on.</Alert>
        </div>
      )}
      <SettingsForm
        key={data.version}
        initial={data}
        onReload={reload}
        onSaved={(v) => {
          setSavedVersion(v);
          reload();
        }}
      />
      <ProfileForm />
    </div>
  );
}

function SettingsForm({ initial, onReload, onSaved }: { initial: SettingsOut; onReload: () => void; onSaved: (version: number) => void }) {
  const { loc } = useStaff();
  const [s, setS] = useState<LocationSettings>(initial.settings);
  const [tips, setTips] = useState((initial.settings.tip_options_percent ?? []).join(", "));
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [details, setDetails] = useState<string[]>([]);
  const [conflict, setConflict] = useState(false);

  const set = <K extends keyof LocationSettings>(k: K, v: LocationSettings[K]) => {
    setS((prev) => ({ ...prev, [k]: v }));
  };
  const taxRates = s.tax_rates ?? [];

  const tipList = tips
    .split(",")
    .map((t) => t.trim())
    .filter(Boolean);
  const tipError =
    tipList.length > 5
      ? "Up to 5 tip options"
      : tipList.some((t) => !/^\d{1,3}$/.test(t) || Number(t) > 100)
        ? "Whole percentages between 0 and 100, separated by commas"
        : null;
  const scError = PERCENT_RE.test(String(s.service_charge_percent)) && Number(s.service_charge_percent) <= 50 ? null : "0–50, up to 4 decimals";
  const taxErrors = taxRates.map((t) =>
    !/^[a-z0-9_]{1,40}$/.test(t.category)
      ? "Category: lowercase letters, digits, underscore"
      : !t.name.trim()
        ? "Name required"
        : !PERCENT_RE.test(String(t.percent)) || Number(t.percent) > 100
          ? "Percent 0–100, up to 4 decimals"
          : null,
  );
  const missingStandard = !taxRates.some((t) => t.category === "standard");
  const invalid = !!tipError || !!scError || taxErrors.some(Boolean) || missingStandard;

  async function save(e: React.FormEvent) {
    e.preventDefault();
    if (busy || invalid) return;
    setBusy(true);
    setError(null);
    setDetails([]);
    setConflict(false);
    const body: LocationSettingsInput = {
      ...s,
      tax_rates: taxRates.map((t) => ({ category: t.category, name: t.name.trim(), percent: String(t.percent) })),
      service_charge_percent: String(s.service_charge_percent),
      tip_options_percent: tipList.map(Number),
    };
    try {
      const res = await api<SettingsOut>(loc("/settings"), { method: "PUT", body, headers: { "If-Match": String(initial.version) } });
      onSaved(res.version);
    } catch (err) {
      if (err instanceof ApiError && (err.status === 409 || err.status === 412)) {
        setConflict(true);
      } else {
        setError(staffError(err));
        if (err instanceof ApiError && err.details.length) setDetails(err.details.map(detailText));
      }
    } finally {
      setBusy(false);
    }
  }

  return (
    <form onSubmit={save} noValidate className="flex flex-col gap-4">
      {conflict && (
        <Alert tone="warning">
          Someone else changed these settings since you opened the page.{" "}
          <button type="button" className="font-medium underline" onClick={onReload}>
            Reload the latest settings
          </button>{" "}
          and re-apply your changes.
        </Alert>
      )}

      <Card className="grid gap-4 p-5 sm:grid-cols-3">
        <h2 className="text-base font-semibold sm:col-span-3">Region</h2>
        <Field label="Currency (ISO code)" hint="Changing currency affects new menu publications">
          {(id) => <Input id={id} value={s.currency} maxLength={3} onChange={(e) => set("currency", e.target.value.toUpperCase())} />}
        </Field>
        <Field label="Timezone" hint="IANA name, e.g. America/New_York">
          {(id) => <Input id={id} value={s.timezone} onChange={(e) => set("timezone", e.target.value)} />}
        </Field>
        <Field label="Locale">{(id) => <Input id={id} value={s.locale} onChange={(e) => set("locale", e.target.value)} />}</Field>
      </Card>

      <Card className="flex flex-col gap-4 p-5">
        <h2 className="text-base font-semibold">Tax & service charge</h2>
        <Checkbox
          label="Menu prices include tax"
          description="If ticked, tax is the included portion of each price rather than added on top."
          checked={s.prices_include_tax}
          onChange={(e) => set("prices_include_tax", e.target.checked)}
        />
        <fieldset className="flex flex-col gap-2">
          <legend className="mb-1 text-sm font-medium text-ink-700">Tax rates (a “standard” category is required)</legend>
          {taxRates.map((t, i) => (
            <div key={i} className="grid items-end gap-2 sm:grid-cols-[1fr_2fr_1fr_auto]">
              <Field label="Category" error={taxErrors[i]?.startsWith("Category") ? taxErrors[i] : null}>
                {(id) => (
                  <Input
                    id={id}
                    value={t.category}
                    onChange={(e) => set("tax_rates", taxRates.map((x, j) => (j === i ? { ...x, category: e.target.value } : x)))}
                  />
                )}
              </Field>
              <Field label="Name" error={taxErrors[i] === "Name required" ? taxErrors[i] : null}>
                {(id) => (
                  <Input id={id} value={t.name} onChange={(e) => set("tax_rates", taxRates.map((x, j) => (j === i ? { ...x, name: e.target.value } : x)))} />
                )}
              </Field>
              <Field label="Percent" error={taxErrors[i]?.startsWith("Percent") ? taxErrors[i] : null}>
                {(id) => (
                  <Input
                    id={id}
                    inputMode="decimal"
                    value={String(t.percent)}
                    onChange={(e) => set("tax_rates", taxRates.map((x, j) => (j === i ? { ...x, percent: e.target.value } : x)))}
                  />
                )}
              </Field>
              <Button
                type="button"
                variant="ghost"
                disabled={t.category === "standard" && taxRates.filter((x) => x.category === "standard").length === 1}
                onClick={() => set("tax_rates", taxRates.filter((_, j) => j !== i))}
                aria-label={`Remove tax rate ${t.name || i + 1}`}
              >
                Remove
              </Button>
            </div>
          ))}
          {missingStandard && <p className="text-xs text-red-700">Add a tax rate with category “standard”.</p>}
          <div>
            <Button
              type="button"
              size="sm"
              variant="secondary"
              onClick={() => set("tax_rates", [...taxRates, { category: taxRates.length ? "" : "standard", name: "", percent: "0" }])}
            >
              Add tax rate
            </Button>
          </div>
        </fieldset>
        <div className="grid gap-4 sm:grid-cols-2">
          <Field label="Service charge (%)" error={scError}>
            {(id) => (
              <Input id={id} inputMode="decimal" value={String(s.service_charge_percent)} onChange={(e) => set("service_charge_percent", e.target.value)} />
            )}
          </Field>
          <div className="pt-6">
            <Checkbox label="Service charge is taxable" checked={s.service_charge_taxable} onChange={(e) => set("service_charge_taxable", e.target.checked)} />
          </div>
        </div>
      </Card>

      <Card className="grid gap-4 p-5 sm:grid-cols-2">
        <h2 className="text-base font-semibold sm:col-span-2">Tips & payment</h2>
        <Field label="Tip options (%)" hint="Up to 5, comma separated, e.g. 10, 15, 20" error={tipError}>
          {(id) => <Input id={id} value={tips} onChange={(e) => setTips(e.target.value)} />}
        </Field>
        <div className="pt-6">
          <Checkbox label="Allow a custom tip amount" checked={s.allow_custom_tip} onChange={(e) => set("allow_custom_tip", e.target.checked)} />
        </div>
        <Field label="Payment timing" hint={s.payment_timing === "before_preparation" ? "Pay-before-preparation is not supported in Release 1: orders will be refused." : undefined}>
          {(id) => (
            <Select id={id} value={s.payment_timing} onChange={(e) => set("payment_timing", e.target.value as LocationSettings["payment_timing"])}>
              <option value="after_dining">After dining</option>
              <option value="before_preparation">Before preparation (not supported yet)</option>
            </Select>
          )}
        </Field>
        <Field label="Split bill">
          {(id) => (
            <Select id={id} value={s.split_bill_policy} onChange={(e) => set("split_bill_policy", e.target.value as LocationSettings["split_bill_policy"])}>
              <option value="equal_and_amount">Allowed (equal parts or amount)</option>
              <option value="disabled">Disabled</option>
            </Select>
          )}
        </Field>
      </Card>

      <Card className="grid gap-4 p-5 sm:grid-cols-2">
        <h2 className="text-base font-semibold sm:col-span-2">Ordering & tables</h2>
        <Field label="Order acceptance">
          {(id) => (
            <Select id={id} value={s.order_acceptance} onChange={(e) => set("order_acceptance", e.target.value as LocationSettings["order_acceptance"])}>
              <option value="auto">Automatic — orders go straight to the kitchen</option>
              <option value="manual">Manual — staff accept each order first</option>
            </Select>
          )}
        </Field>
        <Field label="Guest cancel window (seconds)" hint="0–3600; guests can cancel only before preparation starts">
          {(id) => (
            <Input
              id={id}
              type="number"
              min={0}
              max={3600}
              value={s.customer_cancel_window_seconds}
              onChange={(e) => set("customer_cancel_window_seconds", Number(e.target.value))}
            />
          )}
        </Field>
        <Field label="Table session idle timeout (minutes)" hint="15–1440">
          {(id) => (
            <Input
              id={id}
              type="number"
              min={15}
              max={1440}
              value={s.table_session_idle_timeout_minutes}
              onChange={(e) => set("table_session_idle_timeout_minutes", Number(e.target.value))}
            />
          )}
        </Field>
        <div className="flex flex-col gap-3 pt-6">
          <Checkbox
            label="Shared table sessions"
            description="Several phones at one table share the same order and bill."
            checked={s.shared_table_sessions}
            onChange={(e) => set("shared_table_sessions", e.target.checked)}
          />
          <Checkbox
            label="Table becomes available after cleaning"
            description="Otherwise staff mark it available manually."
            checked={s.auto_available_after_cleaning}
            onChange={(e) => set("auto_available_after_cleaning", e.target.checked)}
          />
        </div>
      </Card>

      {error && (
        <Alert>
          {error}
          {details.length > 0 && (
            <ul className="ml-4 mt-1 list-disc">
              {details.map((d, i) => (
                <li key={i}>{d}</li>
              ))}
            </ul>
          )}
        </Alert>
      )}
      <div className="flex justify-end">
        <Button type="submit" loading={busy} disabled={invalid}>
          Save settings
        </Button>
      </div>
    </form>
  );
}

function ProfileForm() {
  const { data, error, loading } = useLoad<Profile | null>((signal) => api<Profile | null>("/api/v1/restaurant/profile", { signal }));
  if (!data && (loading || error)) return null;
  return <ProfileFields initial={data} />;
}

function ProfileFields({ initial }: { initial: Profile | null }) {
  const [p, setP] = useState<Profile>(initial ?? { display_name: "", description: "", contact_phone: "", contact_email: "" });
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null);

  async function save(e: React.FormEvent) {
    e.preventDefault();
    if (busy || !p.display_name.trim()) return;
    setBusy(true);
    setMsg(null);
    try {
      await api("/api/v1/restaurant/profile", { method: "PUT", body: p });
      setMsg({ ok: true, text: "Profile saved." });
    } catch (err) {
      setMsg({ ok: false, text: staffError(err) });
    } finally {
      setBusy(false);
    }
  }

  return (
    <Card className="mt-6 p-5">
      <form onSubmit={save} noValidate className="grid gap-4 sm:grid-cols-2">
        <h2 className="text-base font-semibold sm:col-span-2">Restaurant profile</h2>
        <Field label="Display name">{(id) => <Input id={id} value={p.display_name} onChange={(e) => setP({ ...p, display_name: e.target.value })} />}</Field>
        <Field label="Contact phone">{(id) => <Input id={id} value={p.contact_phone} onChange={(e) => setP({ ...p, contact_phone: e.target.value })} />}</Field>
        <Field label="Contact email">
          {(id) => <Input id={id} type="email" value={p.contact_email} onChange={(e) => setP({ ...p, contact_email: e.target.value })} />}
        </Field>
        <Field label="Description">{(id) => <Input id={id} value={p.description} onChange={(e) => setP({ ...p, description: e.target.value })} />}</Field>
        {msg && (
          <div className="sm:col-span-2">
            <Alert tone={msg.ok ? "success" : "danger"}>{msg.text}</Alert>
          </div>
        )}
        <div className="flex justify-end sm:col-span-2">
          <Button type="submit" variant="secondary" loading={busy} disabled={!p.display_name.trim()}>
            Save profile
          </Button>
        </div>
      </form>
    </Card>
  );
}
