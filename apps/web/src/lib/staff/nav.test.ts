import { describe, expect, it } from "vitest";
import { canSee, isActive, NAV, navFor } from "./nav";

const kitchen = new Set(["kitchen.operate", "orders.read", "menu.read", "notifications.read"]);
const can = (p: string) => kitchen.has(p);

describe("staff nav", () => {
  it("matches the most specific entry", () => {
    expect(navFor("/admin/settings")?.anyOf).toEqual(["settings.manage"]);
    expect(navFor("/staff/orders")?.href).toBe("/staff/orders");
    expect(navFor("/staff")?.href).toBe("/staff");
    expect(navFor("/login")).toBeUndefined();
  });

  it("does not treat a prefix of another word as active", () => {
    expect(isActive("/staff/orders", "/staff/ordersX")).toBe(false);
    expect(isActive("/staff", "/staff/tasks")).toBe(false);
  });

  it("shows a kitchen user only kitchen, orders and menu (86)", () => {
    expect(NAV.filter((n) => canSee(n, can)).map((n) => n.label)).toEqual(["Orders", "Kitchen", "Menu"]);
    expect(canSee(navFor("/admin/users")!, can)).toBe(false);
    expect(canSee(navFor("/admin/settings")!, can)).toBe(false);
  });

  it("requires tenant-wide permission for tenant screens (a location manager cannot manage users)", () => {
    const manager = (p: string) => p === "users.manage" || p === "settings.manage";
    const none = () => false;
    expect(canSee(navFor("/admin/users")!, manager, none)).toBe(false);
    expect(canSee(navFor("/admin/users")!, manager, manager)).toBe(true);
    expect(canSee(navFor("/admin/settings")!, manager, none)).toBe(true);
  });
});
