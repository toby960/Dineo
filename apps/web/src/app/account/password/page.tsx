"use client";

import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useState } from "react";
import { Alert, Button, Card, Field, Input } from "@/components/ui";
import { api, errorMessage } from "@/lib/api/client";
import { homeFor, safeNext } from "@/lib/staff/home";
import type { Me } from "@/lib/staff/types";
import { passwordProblem } from "@/lib/staff/password";

function ChangePasswordForm() {
  const router = useRouter();
  const params = useSearchParams();
  const required = params.get("required") === "1";
  const [current, setCurrent] = useState("");
  const [next, setNext] = useState("");
  const [confirm, setConfirm] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const problem = passwordProblem(current, next, confirm);

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    if (problem) {
      setError(problem);
      return;
    }
    setBusy(true);
    setError(null);
    try {
      const res = await api<{ user: Me }>("/api/v1/auth/password", {
        method: "POST",
        body: { current_password: current, new_password: next },
      });
      router.replace(safeNext(params.get("next")) ?? homeFor(res.user));
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <Card className="w-full max-w-sm p-6">
      <h1 className="mb-1 text-xl font-semibold">{required ? "Set your password" : "Change password"}</h1>
      <p className="mb-4 text-sm text-ink-500">
        {required
          ? "You signed in with a temporary password. Choose your own password to continue."
          : "Use at least 10 characters. Avoid common passwords and your email address."}
      </p>
      <form onSubmit={submit} className="flex flex-col gap-3" noValidate>
        <Field label={required ? "Temporary password" : "Current password"}>
          {(id) => (
            <Input id={id} type="password" autoComplete="current-password" required value={current} onChange={(e) => setCurrent(e.target.value)} />
          )}
        </Field>
        <Field label="New password">
          {(id) => (
            <Input id={id} type="password" autoComplete="new-password" required minLength={10} value={next} onChange={(e) => setNext(e.target.value)} />
          )}
        </Field>
        <Field label="Confirm new password">
          {(id) => (
            <Input id={id} type="password" autoComplete="new-password" required value={confirm} onChange={(e) => setConfirm(e.target.value)} />
          )}
        </Field>
        {error && <Alert>{error}</Alert>}
        <Button type="submit" loading={busy} disabled={!current || !next || !confirm}>
          Save password
        </Button>
      </form>
    </Card>
  );
}

export default function ChangePasswordPage() {
  return (
    <main className="flex min-h-dvh items-center justify-center p-4">
      <Suspense>
        <ChangePasswordForm />
      </Suspense>
    </main>
  );
}
