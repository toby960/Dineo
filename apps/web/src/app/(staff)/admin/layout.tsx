"use client";

import { usePathname } from "next/navigation";
import { PageHeader } from "@/components/ui";
import { useStaff } from "@/lib/staff/context";
import { canSee, navFor } from "@/lib/staff/nav";
import { IconTile } from "./_shared";

/**
 * Admin screens are hidden from staff without the matching permission. The API still
 * enforces every permission; this only avoids showing forms and buttons that would fail.
 */
export default function AdminLayout({ children }: { children: React.ReactNode }) {
  const pathname = usePathname();
  const { can, canTenant } = useStaff();
  const item = navFor(pathname);
  if (item && !canSee(item, can, canTenant)) {
    return (
      <>
        <PageHeader title={item.label} />
        <div role="status" className="flex animate-fade-up flex-col items-center rounded-2xl border border-ink-200 bg-white px-6 py-12 text-center shadow-card">
          <IconTile icon="lock" tone="warning" className="h-12 w-12" />
          <p className="mt-4 font-semibold text-ink-900">You don&apos;t have permission to view this page.</p>
          <p className="mt-1 max-w-sm text-sm text-ink-500">Ask a manager if you need access.</p>
        </div>
      </>
    );
  }
  return children;
}
