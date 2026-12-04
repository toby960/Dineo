"use client";

import clsx from "clsx";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { Select } from "@/components/ui";
import { NotificationsBell } from "@/components/staff/NotificationsBell";
import { useStaff } from "@/lib/staff/context";

interface NavItem {
  href: string;
  label: string;
  permission: string;
}

const NAV: NavItem[] = [
  { href: "/staff", label: "Floor", permission: "tables.operate" },
  { href: "/staff/orders", label: "Orders", permission: "orders.read" },
  { href: "/staff/tasks", label: "Tasks", permission: "tasks.operate" },
  { href: "/kitchen", label: "Kitchen", permission: "kitchen.operate" },
  { href: "/admin/menu", label: "Menu", permission: "menu.manage" },
  { href: "/admin/tables", label: "Tables & QR", permission: "tables.manage" },
  { href: "/admin/payments", label: "Payments", permission: "payments.read" },
  { href: "/admin/reports", label: "Reports", permission: "reports.read" },
  { href: "/admin/users", label: "Users", permission: "users.manage" },
  { href: "/admin/settings", label: "Settings", permission: "settings.manage" },
];

export function StaffShell({ children }: { children: React.ReactNode }) {
  const { me, locations, location, setLocationId, can, logout } = useStaff();
  const pathname = usePathname();
  const items = NAV.filter((n) => can(n.permission));
  return (
    <div className="flex min-h-dvh flex-col">
      <header className="sticky top-0 z-20 border-b border-ink-300/70 bg-white/95 backdrop-blur">
        <div className="mx-auto flex max-w-[1600px] flex-wrap items-center gap-3 px-4 py-2">
          <Link href="/staff" className="font-semibold text-brand-700">
            SmartServe
          </Link>
          <nav aria-label="Main" className="flex flex-1 flex-wrap gap-1">
            {items.map((n) => {
              const active = n.href === "/staff" ? pathname === "/staff" : pathname.startsWith(n.href);
              return (
                <Link
                  key={n.href}
                  href={n.href}
                  aria-current={active ? "page" : undefined}
                  className={clsx(
                    "rounded-md px-2.5 py-1.5 text-sm",
                    active ? "bg-brand-50 font-medium text-brand-700" : "text-ink-700 hover:bg-ink-100",
                  )}
                >
                  {n.label}
                </Link>
              );
            })}
          </nav>
          {locations.length > 1 && (
            <Select aria-label="Location" className="w-44" value={location.id} onChange={(e) => setLocationId(e.target.value)}>
              {locations.map((l) => (
                <option key={l.id} value={l.id}>
                  {l.name}
                </option>
              ))}
            </Select>
          )}
          <NotificationsBell />
          <span className="hidden text-sm text-ink-500 sm:inline">{me.display_name}</span>
          <button onClick={() => void logout()} className="rounded-md px-2 py-1.5 text-sm text-ink-700 hover:bg-ink-100">
            Sign out
          </button>
        </div>
      </header>
      <main className="mx-auto w-full max-w-[1600px] flex-1 px-4 py-4">{children}</main>
    </div>
  );
}
