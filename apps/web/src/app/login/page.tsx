"use client";

import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useState } from "react";
import { Alert, Button, Field, Input } from "@/components/ui";
import { AuthFrame } from "@/components/ui/AuthFrame";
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
    <>
      <h1 className="text-[1.75rem] font-semibold tracking-[-0.02em] text-ink-900">Staff sign in</h1>
      <p className="mb-8 mt-1.5 text-sm text-ink-500">Welcome back. Kitchen, floor and management access.</p>
      <form onSubmit={submit} className="flex flex-col gap-4" noValidate>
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
        <Button type="submit" size="lg" className="mt-2" loading={busy} disabled={!email || !password}>
          Sign in
        </Button>
      </form>
      <p className="mt-8 text-center text-xs text-ink-500">Guests: scan the QR code on your table to order.</p>
    </>
  );
}

export default function LoginPage() {
  return (
    <AuthFrame>
      <Suspense>
        <LoginForm />
      </Suspense>
    </AuthFrame>
  );
}
