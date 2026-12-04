"use client";

import { usePathname } from "next/navigation";
import { Alert, PageHeader } from "@/components/ui";
import { useStaff } from "@/lib/staff/context";
import { canSee, navFor } from "@/lib/staff/nav";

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
        <Alert tone="warning">You don&apos;t have permission to view this page. Ask a manager if you need access.</Alert>
      </>
    );
  }
  return children;
}
