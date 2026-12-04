/** Staff navigation and the permissions each screen needs (any one of `anyOf`). */
export interface NavItem {
  href: string;
  label: string;
  anyOf: string[];
  /** Tenant-level screen: the permission must be granted tenant-wide (membership without a location). */
  tenantWide?: boolean;
}

export const NAV: NavItem[] = [
  { href: "/staff", label: "Floor", anyOf: ["tables.operate"] },
  { href: "/staff/orders", label: "Orders", anyOf: ["orders.read"] },
  { href: "/staff/tasks", label: "Tasks", anyOf: ["tasks.operate"] },
  { href: "/kitchen", label: "Kitchen", anyOf: ["kitchen.operate"] },
  // Kitchen staff use the menu screen to 86 items (availability only).
  { href: "/admin/menu", label: "Menu", anyOf: ["menu.manage", "kitchen.operate"] },
  { href: "/admin/tables", label: "Tables & QR", anyOf: ["tables.manage"] },
  { href: "/admin/payments", label: "Payments", anyOf: ["payments.read"] },
  { href: "/admin/reports", label: "Reports", anyOf: ["reports.read"] },
  { href: "/admin/users", label: "Users", anyOf: ["users.manage"], tenantWide: true },
  { href: "/admin/settings", label: "Settings", anyOf: ["settings.manage"] },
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
