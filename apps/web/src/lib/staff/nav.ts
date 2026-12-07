import type { IconName } from "@/components/ui/icons";

/** Staff navigation and the permissions each screen needs (any one of `anyOf`). */
export interface NavItem {
  href: string;
  label: string;
  icon: IconName;
  group: "Service" | "Manage";
  anyOf: string[];
  /** Tenant-level screen: the permission must be granted tenant-wide (membership without a location). */
  tenantWide?: boolean;
}

export const NAV: NavItem[] = [
  { href: "/staff", icon: "floor", group: "Service", label: "Floor", anyOf: ["tables.operate"] },
  { href: "/staff/orders", icon: "orders", group: "Service", label: "Orders", anyOf: ["orders.read"] },
  { href: "/staff/tasks", icon: "tasks", group: "Service", label: "Tasks", anyOf: ["tasks.operate"] },
  { href: "/kitchen", icon: "flame", group: "Service", label: "Kitchen", anyOf: ["kitchen.operate"] },
  // Kitchen staff use the menu screen to 86 items (availability only).
  { href: "/admin/menu", icon: "menu", group: "Manage", label: "Menu", anyOf: ["menu.manage", "kitchen.operate"] },
  { href: "/admin/tables", icon: "qr", group: "Manage", label: "Tables & QR", anyOf: ["tables.manage"] },
  { href: "/admin/payments", icon: "card", group: "Manage", label: "Payments", anyOf: ["payments.read"] },
  { href: "/admin/reports", icon: "chart", group: "Manage", label: "Reports", anyOf: ["reports.read"] },
  { href: "/admin/users", icon: "users", group: "Manage", label: "Users", anyOf: ["users.manage"], tenantWide: true },
  { href: "/admin/settings", icon: "settings", group: "Manage", label: "Settings", anyOf: ["settings.manage"] },
];

export function isActive(href: string, pathname: string): boolean {
  return href === "/staff" ? pathname === "/staff" : pathname === href || pathname.startsWith(`${href}/`);
}

/** The nav entry that governs a pathname (most specific match), if any. */
export function navFor(pathname: string): NavItem | undefined {
  return NAV.filter((n) => isActive(n.href, pathname)).sort((a, b) => b.href.length - a.href.length)[0];
}

export function canSee(item: NavItem, can: (p: string) => boolean, canTenant: (p: string) => boolean = can): boolean {
  return item.anyOf.some(item.tenantWide ? canTenant : can);
}
