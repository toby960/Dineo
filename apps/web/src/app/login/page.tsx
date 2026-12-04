"use client";

import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useState } from "react";
import { Alert, Button, Card, Field, Input } from "@/components/ui";
import { api, errorMessage } from "@/lib/api/client";
import { homeFor, safeNext } from "@/lib/staff/home";
import { passwordChangePath } from "@/lib/staff/password";
import type { Me } from "@/lib/staff/types";

function LoginForm() {
  const router = useRouter();
  const params = useSearchParams();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const res = await api<{ user: Me }>("/api/v1/auth/login", { method: "POST", body: { email, password } });
      const destination = safeNext(params.get("next")) ?? homeFor(res.user);
      // A temporary password must be replaced first (the API refuses everything else).
      if (res.user.must_change_password) router.replace(passwordChangePath(destination));
      // An explicit ?next= (e.g. after a session expired) wins; otherwise land by role.
      else router.replace(destination);
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <Card className="w-full max-w-sm p-6">
      <h1 className="mb-1 text-xl font-semibold">Staff sign in</h1>
      <p className="mb-4 text-sm text-ink-500">Kitchen, floor and management access.</p>
      <form onSubmit={submit} className="flex flex-col gap-3" noValidate>
        <Field label="Email">
          {(id) => <Input id={id} type="email" autoComplete="username" required value={email} onChange={(e) => setEmail(e.target.value)} />}
        </Field>
        <Field label="Password">
          {(id) => (
            <Input id={id} type="password" autoComplete="current-password" required value={password} onChange={(e) => setPassword(e.target.value)} />
          )}
        </Field>
        {params.get("expired") && !error && <Alert tone="info">Your session has ended. Please sign in again.</Alert>}
        {error && <Alert>{error}</Alert>}
        <Button type="submit" loading={busy} disabled={!email || !password}>
          Sign in
        </Button>
      </form>
    </Card>
  );
}

export default function LoginPage() {
  return (
    <main className="flex min-h-dvh items-center justify-center p-4">
      <Suspense>
        <LoginForm />
      </Suspense>
    </main>
  );
}
