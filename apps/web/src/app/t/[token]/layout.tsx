"use client";

import { useParams } from "next/navigation";
import { CustomerProvider } from "./context";
import { CustomerShell } from "./shell";

export default function CustomerLayout({ children }: { children: React.ReactNode }) {
  const { token } = useParams<{ token: string }>();
  return (
    <CustomerProvider token={token}>
      <CustomerShell>{children}</CustomerShell>
    </CustomerProvider>
  );
}
