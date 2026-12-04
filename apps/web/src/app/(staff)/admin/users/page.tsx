"use client";

import { useState } from "react";
import { Alert, Badge, Button, Checkbox, ConfirmDialog, Field, Input, Modal, PageHeader, Table } from "@/components/ui";
import { api } from "@/lib/api/client";
import type { MembershipIn, Role, UserOut } from "@/lib/api/types";
import { staffError } from "@/lib/errors";
import { useStaff } from "@/lib/staff/context";
import { humanize } from "@/lib/status";
import { useAction } from "@/lib/useAction";
import { formatDateTime, LoadState, useLoad } from "../_shared";

const ROLES: { value: Role; hint: string }[] = [
  { value: "admin", hint: "Everything, all settings" },
  { value: "manager", hint: "Everything at the location" },
  { value: "kitchen", hint: "Kitchen display, 86 items" },
  { value: "server", hint: "Floor, orders, tasks" },
  { value: "cashier", hint: "Bills, manual payments" },
  { value: "inventory", hint: "Menu read-only (R3 inventory)" },
  { value: "auditor", hint: "Read-only reports & payments" },
];

export default function UsersPage() {
  const { me, location, locations } = useStaff();
  const { data, error, loading, reload } = useLoad<UserOut[]>((signal) => api<UserOut[]>("/api/v1/users", { signal }));
  const action = useAction();
  const [edit, setEdit] = useState<UserOut | "new" | null>(null);
  const [reset, setReset] = useState<UserOut | null>(null);
  const [toggle, setToggle] = useState<UserOut | null>(null);

  const locName = (id: string | null) => (id ? (locations.find((l) => l.id === id)?.name ?? "Other location") : "All locations");

  async function doToggle() {
    if (!toggle) return;
    const status = toggle.status === "active" ? "deactivated" : "active";
    const ok = await action.run("toggle", () => api(`/api/v1/users/${toggle.id}`, { method: "PATCH", body: { status } }).then(() => true));
    if (ok) {
      setToggle(null);
      reload();
    }
  }

  return (
    <div>
      <PageHeader title="Users" subtitle="Staff accounts and their roles" actions={<Button onClick={() => setEdit("new")}>New user</Button>} />
      {!data ? (
        <LoadState loading={loading} error={error} />
      ) : (
        <Table>
          <thead>
            <tr>
              <th scope="col">Name</th>
              <th scope="col">Roles</th>
              <th scope="col">Status</th>
              <th scope="col">Last sign-in</th>
              <th scope="col"><span className="sr-only">Actions</span></th>
            </tr>
          </thead>
          <tbody>
            {data.map((u) => (
              <tr key={u.id}>
                <td>
                  <div className="font-medium">{u.display_name}</div>
                  <div className="text-xs text-ink-500">{u.email}</div>
                </td>
                <td>
                  {u.memberships.map((m, i) => (
                    <div key={i} className="text-xs">
                      <span className="text-ink-500">{locName(m.location_id)}:</span> {m.roles.map(humanize).join(", ")}
                    </div>
                  ))}
                </td>
                <td>
                  <div className="flex flex-wrap gap-1">
                    {u.status === "active" ? <Badge tone="success">Active</Badge> : <Badge tone="danger">Deactivated</Badge>}
                    {u.must_change_password && <Badge tone="warning">Must change password</Badge>}
                  </div>
                </td>
                <td className="text-ink-500">{u.last_login_at ? formatDateTime(u.last_login_at) : "Never"}</td>
                <td>
                  <div className="flex justify-end gap-1">
                    <Button size="sm" variant="ghost" onClick={() => setEdit(u)} aria-label={`Edit ${u.display_name}`}>
                      Edit
                    </Button>
                    <Button size="sm" variant="ghost" onClick={() => setReset(u)} aria-label={`Reset password for ${u.display_name}`}>
                      Reset password
                    </Button>
                    {u.id !== me.user_id && (
                      <Button
                        size="sm"
                        variant="ghost"
                        onClick={() => {
                          action.setError(null);
                          setToggle(u);
                        }}
                      >
                        {u.status === "active" ? "Deactivate" : "Reactivate"}
                      </Button>
                    )}
                  </div>
                </td>
              </tr>
            ))}
          </tbody>
        </Table>
      )}
      {edit && (
        <UserForm
          user={edit === "new" ? null : edit}
          locationId={location.id}
          locationName={location.name}
          onClose={() => setEdit(null)}
          onSaved={() => {
            setEdit(null);
            reload();
          }}
        />
      )}
      {reset && <ResetPassword user={reset} onClose={() => setReset(null)} />}
      <ConfirmDialog
        open={!!toggle}
        title={toggle?.status === "active" ? `Deactivate ${toggle?.display_name}?` : `Reactivate ${toggle?.display_name}?`}
        confirmLabel={toggle?.status === "active" ? "Deactivate" : "Reactivate"}
        tone={toggle?.status === "active" ? "danger" : "primary"}
        busy={action.busy === "toggle"}
        error={action.error}
        onConfirm={() => void doToggle()}
        onCancel={() => setToggle(null)}
      >
        <p>
          {toggle?.status === "active"
            ? "They will be signed out everywhere and cannot sign in until reactivated. Their history is kept."
            : "They will be able to sign in again with their existing password."}
        </p>
      </ConfirmDialog>
    </div>
  );
}

function UserForm({
  user,
  locationId,
  locationName,
  onClose,
  onSaved,
}: {
  user: UserOut | null;
  locationId: string;
  locationName: string;
  onClose: () => void;
  onSaved: () => void;
}) {
  const existingTenantWide = user?.memberships.find((m) => m.location_id === null);
  const existingHere = user?.memberships.find((m) => m.location_id === locationId);
  const [email, setEmail] = useState(user?.email ?? "");
  const [name, setName] = useState(user?.display_name ?? "");
  const [password, setPassword] = useState("");
  const [tenantWide, setTenantWide] = useState(!!existingTenantWide && !existingHere);
  const [roles, setRoles] = useState<Role[]>((existingTenantWide && !existingHere ? existingTenantWide.roles : existingHere?.roles) ?? []);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const pwError = !user && password && password.length < 10 ? "At least 10 characters" : null;
  const valid = name.trim() && roles.length > 0 && (user || (email.includes("@") && password.length >= 10));

  async function save(e: React.FormEvent) {
    e.preventDefault();
    if (busy || !valid) return;
    setBusy(true);
    setError(null);
    // Keep other memberships untouched; replace only the one being edited.
    const target = tenantWide ? null : locationId;
    const others: MembershipIn[] = (user?.memberships ?? [])
      .filter((m) => m.location_id !== target)
      .map((m) => ({ location_id: m.location_id, roles: m.roles }));
    const memberships: MembershipIn[] = [...others, { location_id: tenantWide ? null : locationId, roles }];
    try {
      if (user) {
        await api(`/api/v1/users/${user.id}`, { method: "PATCH", body: { display_name: name.trim(), memberships } });
      } else {
        await api("/api/v1/users", {
          method: "POST",
          body: { email: email.trim(), display_name: name.trim(), temporary_password: password, memberships },
        });
      }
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
      title={user ? `Edit ${user.display_name}` : "New user"}
      footer={
        <>
          <Button variant="secondary" onClick={onClose}>
            Cancel
          </Button>
          <Button type="submit" form="user-form" loading={busy} disabled={!valid}>
            Save
          </Button>
        </>
      }
    >
      <form id="user-form" onSubmit={save} className="flex flex-col gap-3" noValidate>
        {!user && (
          <Field label="Email">{(id) => <Input id={id} type="email" autoComplete="off" value={email} onChange={(e) => setEmail(e.target.value)} />}</Field>
        )}
        <Field label="Display name">{(id) => <Input id={id} value={name} onChange={(e) => setName(e.target.value)} maxLength={200} />}</Field>
        {!user && (
          <Field label="Temporary password" hint="At least 10 characters. Share it securely; they should change it after signing in." error={pwError}>
            {(id) => <Input id={id} type="password" autoComplete="new-password" value={password} onChange={(e) => setPassword(e.target.value)} />}
          </Field>
        )}
        <fieldset className="rounded-lg border border-ink-300/70 p-3">
          <legend className="px-1 text-sm font-medium text-ink-700">Roles {tenantWide ? "(all locations)" : `at ${locationName}`}</legend>
          <div className="grid gap-2 sm:grid-cols-2">
            {ROLES.map((r) => (
              <Checkbox
                key={r.value}
                label={humanize(r.value)}
                description={r.hint}
                checked={roles.includes(r.value)}
                onChange={() => setRoles(roles.includes(r.value) ? roles.filter((x) => x !== r.value) : [...roles, r.value])}
              />
            ))}
          </div>
          <div className="mt-3 border-t border-ink-100 pt-3">
            <Checkbox
              label="Apply these roles to all locations (tenant-wide)"
              checked={tenantWide}
              onChange={(e) => setTenantWide(e.target.checked)}
            />
          </div>
        </fieldset>
        {user && <p className="text-xs text-ink-500">Changing roles signs the user out so new permissions take effect.</p>}
        {error && <Alert>{error}</Alert>}
      </form>
    </Modal>
  );
}

function ResetPassword({ user, onClose }: { user: UserOut; onClose: () => void }) {
  const [password, setPassword] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [done, setDone] = useState(false);

  async function save(e: React.FormEvent) {
    e.preventDefault();
    if (busy || password.length < 10) return;
    setBusy(true);
    setError(null);
    try {
      await api(`/api/v1/users/${user.id}/password-reset`, { method: "POST", body: { new_password: password } });
      setDone(true);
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
      title={`Reset password — ${user.display_name}`}
      size="sm"
      footer={
        done ? (
          <Button onClick={onClose}>Done</Button>
        ) : (
          <>
            <Button variant="secondary" onClick={onClose}>
              Cancel
            </Button>
            <Button type="submit" form="reset-form" loading={busy} disabled={password.length < 10}>
              Reset password
            </Button>
          </>
        )
      }
    >
      {done ? (
        <Alert tone="success">Password reset. The user is signed out everywhere and must sign in with the new password.</Alert>
      ) : (
        <form id="reset-form" onSubmit={save} className="flex flex-col gap-3" noValidate>
          <Field label="New temporary password" hint="At least 10 characters" error={password && password.length < 10 ? "Too short" : null}>
            {(id) => <Input id={id} type="password" autoComplete="new-password" value={password} onChange={(e) => setPassword(e.target.value)} />}
          </Field>
          {error && <Alert>{error}</Alert>}
        </form>
      )}
    </Modal>
  );
}
