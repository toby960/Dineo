"use client";

import clsx from "clsx";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { Avatar, Icon, LogoMark, Select } from "@/components/ui";
import { NotificationsBell } from "@/components/staff/NotificationsBell";
import { useStaff } from "@/lib/staff/context";
import { homeFor } from "@/lib/staff/home";
import { canSee, isActive, NAV, type NavItem } from "@/lib/staff/nav";
import { humanize } from "@/lib/status";

const GROUPS: NavItem["group"][] = ["Service", "Manage"];

/**
 * Staff chrome. One <nav aria-label="Main"> serves every breakpoint:
 *  - lg+: a fixed dark sidebar (brand, grouped navigation, account footer);
 *  - below lg: a sticky dark bar (brand + account controls) with the nav as a scrolling rail.
 */
export function StaffShell({ children }: { children: React.ReactNode }) {
  const { me, locations, location, setLocationId, can, canTenant, logout } = useStaff();
  const pathname = usePathname();
  const homePath = homeFor(me);
  const items = NAV.filter((n) => canSee(n, can, canTenant));
  const role = primaryRole(me.memberships, location.id);
  return (
    <div className="min-h-dvh bg-ink-50 lg:pl-64">
      <aside
        className={clsx(
          "sticky top-0 z-30 flex flex-wrap items-center gap-x-2 bg-ink-950 px-3 pt-2.5 text-ink-300 shadow-[0_1px_0_rgb(255_255_255/0.06)]",
          "lg:fixed lg:inset-y-0 lg:left-0 lg:w-64 lg:flex-col lg:flex-nowrap lg:items-stretch lg:px-3 lg:py-5 lg:shadow-none",
          "bg-[radial-gradient(400px_260px_at_0%_0%,rgb(217_98_44/0.22),transparent_70%)]",
        )}
      >
        <Link href={homePath} className="order-1 mr-auto flex min-w-0 items-center gap-3 rounded-xl px-1.5 py-1 lg:mr-0 lg:mb-7">
          <LogoMark className="h-9 w-9" />
          <span className="min-w-0 leading-tight">
            <span className="block font-display text-[1.15rem] font-semibold tracking-[-0.01em] text-white">SmartServe</span>
            <span className="hidden truncate text-xs text-ink-400 lg:block">{location.name}</span>
          </span>
        </Link>

        <div className="order-2 flex items-center gap-1 lg:order-3 lg:mt-auto lg:flex-col lg:items-stretch lg:gap-3 lg:border-t lg:border-white/10 lg:pt-4">
          {locations.length > 1 && (
            <Select
              aria-label="Location"
              className="h-9 w-40 border-white/10 bg-white/5 text-white shadow-none hover:border-white/20 lg:w-full [&>option]:text-ink-900"
              value={location.id}
              onChange={(e) => setLocationId(e.target.value)}
            >
              {locations.map((l) => (
                <option key={l.id} value={l.id}>
                  {l.name}
                </option>
              ))}
            </Select>
          )}
          <div className="flex items-center gap-1 lg:gap-2.5 lg:px-1.5">
            <span className="hidden lg:inline-flex">
              <Avatar name={me.display_name} className="h-9 w-9 text-xs" />
            </span>
            <div className="hidden min-w-0 flex-1 leading-tight lg:block">
              <p className="truncate text-sm font-semibold text-white">{me.display_name}</p>
              {role && <p className="truncate text-xs text-ink-400">{role}</p>}
            </div>
            <NotificationsBell />
            <button
              type="button"
              onClick={() => void logout()}
              title="Sign out"
              className="inline-flex h-9 w-9 items-center justify-center rounded-xl text-ink-300 transition-colors hover:bg-white/10 hover:text-white"
            >
              <Icon name="logout" className="h-[18px] w-[18px]" />
              <span className="sr-only">Sign out</span>
            </button>
          </div>
        </div>

        <nav
          aria-label="Main"
          className="scroll-rail order-3 -mx-3 mt-2 flex w-[calc(100%+1.5rem)] gap-1 overflow-x-auto px-3 pb-2.5 lg:order-2 lg:mx-0 lg:mt-0 lg:w-auto lg:flex-1 lg:flex-col lg:gap-6 lg:overflow-y-auto lg:px-0 lg:pb-0"
        >
          {GROUPS.map((g) => {
            const groupItems = items.filter((n) => n.group === g);
            if (groupItems.length === 0) return null;
            return (
              <div key={g} className="flex gap-1 lg:block">
                <p className="mb-2 hidden px-3 text-[11px] font-semibold uppercase tracking-[0.16em] text-ink-400 lg:block">{g}</p>
                <ul className="flex gap-1 lg:flex-col lg:gap-0.5">
                  {groupItems.map((n) => {
                    const active = isActive(n.href, pathname);
                    return (
                      <li key={n.href}>
                        <Link
                          href={n.href}
                          aria-current={active ? "page" : undefined}
                          className={clsx(
                            "relative flex shrink-0 items-center gap-2.5 whitespace-nowrap rounded-xl px-3 py-2 text-sm font-medium transition-colors",
                            active
                              ? "bg-white/[0.09] text-white shadow-[inset_0_1px_0_rgb(255_255_255/0.06)]"
                              : "text-ink-300 hover:bg-white/5 hover:text-white",
                          )}
                        >
                          {active && (
                            <span aria-hidden="true" className="absolute inset-y-2 left-0 hidden w-[3px] rounded-full bg-brand-400 lg:block" />
                          )}
                          <Icon name={n.icon} className={clsx("h-[18px] w-[18px]", active ? "text-brand-300" : "text-ink-400")} />
                          {n.label}
                        </Link>
                      </li>
                    );
                  })}
                </ul>
              </div>
            );
          })}
        </nav>
      </aside>

      <main className="mx-auto w-full max-w-[1600px] bg-[radial-gradient(900px_300px_at_80%_-120px,rgb(217_98_44/0.07),transparent)] px-4 py-6 sm:px-6 lg:px-10 lg:py-9">
        {children}
      </main>
    </div>
  );
}

function primaryRole(memberships: { location_id: string | null; roles: string[] }[], locationId: string): string | null {
  const m = memberships.find((x) => x.location_id === locationId) ?? memberships.find((x) => x.location_id === null);
  const r = m?.roles[0];
  return r ? humanize(r) : null;
}
