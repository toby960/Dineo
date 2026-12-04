"use client";

import clsx from "clsx";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { Select } from "@/components/ui";
import { NotificationsBell } from "@/components/staff/NotificationsBell";
import { useStaff } from "@/lib/staff/context";
import { homeFor } from "@/lib/staff/home";
import { canSee, isActive, NAV } from "@/lib/staff/nav";

export function StaffShell({ children }: { children: React.ReactNode }) {
  const { me, locations, location, setLocationId, can, canTenant, logout } = useStaff();
  const pathname = usePathname();
  const homePath = homeFor(me);
  const items = NAV.filter((n) => canSee(n, can, canTenant));
  return (
    <div className="flex min-h-dvh flex-col">
      <header className="sticky top-0 z-20 border-b border-ink-300/70 bg-white/95 backdrop-blur">
        <div className="mx-auto flex max-w-[1600px] flex-wrap items-center gap-3 px-4 py-2">
          <Link href={homePath} className="mr-auto font-semibold text-brand-700 sm:mr-0">
            SmartServe
          </Link>
          {/* Mobile: nav is its own horizontally scrolling row; sm+: inline and wrapping. */}
          <nav
            aria-label="Main"
            className="order-last -mx-4 flex w-[calc(100%+2rem)] gap-1 overflow-x-auto px-4 pb-1 sm:order-none sm:mx-0 sm:w-auto sm:flex-1 sm:flex-wrap sm:overflow-visible sm:px-0 sm:pb-0"
          >
            {items.map((n) => {
              const active = isActive(n.href, pathname);
              return (
                <Link
                  key={n.href}
                  href={n.href}
                  aria-current={active ? "page" : undefined}
                  className={clsx(
                    "shrink-0 whitespace-nowrap rounded-md px-2.5 py-1.5 text-sm",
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
