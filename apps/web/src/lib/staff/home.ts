/**
 * Where a staff member lands after sign-in (and where the brand link points).
 * Role first (kitchen → KDS, floor roles → floor map, managers → admin); permissions
 * decide for custom or read-only roles so nobody lands on a "no permission" page.
 */
export interface HomeSubject {
  memberships: { location_id: string | null; roles: string[] }[];
  permissions_by_location: Record<string, string[]>;
}

export function homeFor(user: HomeSubject): string {
  const roles = new Set(user.memberships.flatMap((m) => m.roles));
  const perms = new Set(Object.values(user.permissions_by_location).flat());
  if (roles.has("admin") || roles.has("manager")) return "/admin";
  if (roles.has("server") || roles.has("cashier")) return "/staff";
  if (roles.has("kitchen")) return "/kitchen";
  if (perms.has("tables.operate")) return "/staff";
  if (perms.has("kitchen.operate")) return "/kitchen";
  if (perms.has("reports.read")) return "/admin/reports";
  if (perms.has("payments.read")) return "/admin/payments";
  if (perms.has("orders.read")) return "/staff/orders";
  if (perms.has("menu.manage") || perms.has("menu.read")) return "/admin/menu";
  return "/staff";
}

/** Only same-origin relative paths are accepted as a post-login `next` target. */
export function safeNext(next: string | null): string | null {
  if (!next || !next.startsWith("/") || next.startsWith("//") || next.startsWith("/\\")) return null;
  if (next.startsWith("/login")) return null;
  return next;
}
