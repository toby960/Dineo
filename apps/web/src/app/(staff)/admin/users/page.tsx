"use client";

import { useState } from "react";
import { Alert, Avatar, Badge, Button, Checkbox, ConfirmDialog, Field, Icon, Input, Modal, PageHeader, Table } from "@/components/ui";
import { api } from "@/lib/api/client";
import type { MembershipIn, Role, UserOut } from "@/lib/api/types";
import { staffError } from "@/lib/errors";
import { useStaff } from "@/lib/staff/context";
import { humanize } from "@/lib/status";
import { useAction } from "@/lib/useAction";
import { FLUSH_TABLE, formatDateTime, IconButton, LoadState, Section, useLoad } from "../_shared";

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
      <PageHeader
        eyebrow="Team"
        title="Users"
        subtitle="Staff accounts and their roles"
        actions={
          <Button onClick={() => setEdit("new")}>
            <Icon name="userPlus" className="h-4 w-4" strokeWidth={2} />
            New user
          </Button>
        }
      />
      {!data ? (
        <LoadState loading={loading} error={error} />
      ) : (
        <Section
          card
          icon="users"
          title="Staff accounts"
          meta={
            <span className="tabular rounded-full bg-ink-100 px-2 py-0.5 text-xs font-semibold text-ink-600">
              {data.filter((u) => u.status === "active").length} active · {data.length} total
            </span>
          }
        >
          <Table className={FLUSH_TABLE}>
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
                <tr key={u.id} className={u.status === "active" ? undefined : "bg-ink-50/80"}>
                  <td className="min-w-64">
                    <div className="flex items-center gap-3">
                      <Avatar name={u.display_name} className="h-9 w-9 text-xs" />
                      <div className="min-w-0">
                        <div className="flex flex-wrap items-center gap-1.5 font-semibold text-ink-900">
                          {u.display_name}
                          {u.id === me.user_id && <Badge tone="brand">You</Badge>}
                        </div>
                        <div className="text-xs text-ink-500 [overflow-wrap:anywhere]">{u.email}</div>
                      </div>
                    </div>
                  </td>
                  <td className="min-w-48">
                    <div className="flex flex-col gap-1.5">
                      {u.memberships.map((m, i) => (
                        <div key={i} className="flex flex-wrap items-center gap-1 text-xs">
                          <span className="mr-0.5 inline-flex items-center gap-1 text-ink-500">
                            <Icon name={m.location_id ? "pin" : "globe"} className="h-3 w-3" />
                            {locName(m.location_id)}:
                          </span>
                          {m.roles.map((r) => (
                            <Badge key={r} tone={r === "admin" || r === "manager" ? "brand" : "neutral"}>
                              {humanize(r)}
                            </Badge>
                          ))}
                        </div>
                      ))}
                    </div>
                  </td>
                  <td>
                    <div className="flex flex-wrap gap-1">
                      {u.status === "active" ? (
                        <Badge tone="success" dot>
                          Active
                        </Badge>
                      ) : (
                        <Badge tone="danger" dot>
                          Deactivated
                        </Badge>
                      )}
                      {u.must_change_password && <Badge tone="warning">Must change password</Badge>}
                    </div>
                  </td>
                  <td className="whitespace-nowrap text-ink-500">{u.last_login_at ? formatDateTime(u.last_login_at) : "Never"}</td>
                  <td>
                    <div className="flex items-center justify-end gap-1">
                      <IconButton icon="pencil" label={`Edit ${u.display_name}`} onClick={() => setEdit(u)} />
                      <IconButton icon="key" label={`Reset password for ${u.display_name}`} onClick={() => setReset(u)} />
                      {u.id !== me.user_id && (
                        <Button
                          size="sm"
                          variant="ghost"
                          className="whitespace-nowrap"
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
        </Section>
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
      <form id="user-form" onSubmit={save} className="flex flex-col gap-6" noValidate>
        <div>
          <GroupTitle icon="user">Account</GroupTitle>
          <div className="flex flex-col gap-4">
            {!user && (
              <Field label="Email">{(id) => <Input id={id} type="email" autoComplete="off" value={email} onChange={(e) => setEmail(e.target.value)} />}</Field>
            )}
            <Field label="Display name">{(id) => <Input id={id} value={name} onChange={(e) => setName(e.target.value)} maxLength={200} />}</Field>
            {!user && (
              <Field label="Temporary password" hint="At least 10 characters. Share it securely; they should change it after signing in." error={pwError}>
                {(id) => <Input id={id} type="password" autoComplete="new-password" value={password} onChange={(e) => setPassword(e.target.value)} />}
              </Field>
            )}
          </div>
        </div>
        <div>
          <GroupTitle icon="shield">Access</GroupTitle>
          <fieldset>
            <legend className="mb-2 text-[13px] font-semibold text-ink-700">Roles {tenantWide ? "(all locations)" : `at ${locationName}`}</legend>
            <div className="grid gap-2 sm:grid-cols-2">
              {ROLES.map((r) => (
                <Checkbox
                  key={r.value}
                  label={humanize(r.value)}
                  description={r.hint}
                  checked={roles.includes(r.value)}
                  onChange={() => setRoles(roles.includes(r.value) ? roles.filter((x) => x !== r.value) : [...roles, r.value])}
                  className="rounded-xl border border-ink-200 bg-white px-3 py-2.5 transition-colors hover:border-ink-300 has-[:checked]:border-brand-300 has-[:checked]:bg-brand-50/60"
                />
              ))}
            </div>
            <Checkbox
              label="Apply these roles to all locations (tenant-wide)"
              checked={tenantWide}
              onChange={(e) => setTenantWide(e.target.checked)}
              className="mt-3 rounded-xl border border-ink-200 bg-ink-50/60 p-3"
            />
          </fieldset>
        </div>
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

function GroupTitle({ icon, children }: { icon: "user" | "shield"; children: React.ReactNode }) {
  return (
    <h3 className="mb-3 flex items-center gap-2 border-b border-ink-100 pb-2 text-xs font-semibold uppercase tracking-wider text-ink-500">
      <Icon name={icon} className="h-3.5 w-3.5 text-brand-600" strokeWidth={2} />
      {children}
    </h3>
  );
}
