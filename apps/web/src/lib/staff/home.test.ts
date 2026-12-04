import { describe, expect, it } from "vitest";
import { homeFor, safeNext } from "./home";

const L = "loc-1";
const user = (roles: string[], perms: string[] = []) => ({
  memberships: [{ location_id: L, roles }],
  permissions_by_location: { [L]: perms },
});

describe("homeFor", () => {
  it("routes by role", () => {
    expect(homeFor(user(["kitchen"], ["kitchen.operate", "orders.read"]))).toBe("/kitchen");
    expect(homeFor(user(["server"]))).toBe("/staff");
    expect(homeFor(user(["cashier"]))).toBe("/staff");
    expect(homeFor(user(["manager"]))).toBe("/admin");
    expect(homeFor(user(["admin"]))).toBe("/admin");
  });

  it("prefers the broader role when a user has several", () => {
    expect(homeFor(user(["kitchen", "server"]))).toBe("/staff");
    expect(homeFor(user(["kitchen", "manager"]))).toBe("/admin");
  });

  it("uses tenant-wide memberships too", () => {
    expect(homeFor({ memberships: [{ location_id: null, roles: ["admin"] }], permissions_by_location: { "*": [] } })).toBe("/admin");
  });

  it("falls back to permissions for read-only roles", () => {
    expect(homeFor(user(["auditor"], ["reports.read", "payments.read", "orders.read"]))).toBe("/admin/reports");
    expect(homeFor(user(["inventory"], ["menu.read"]))).toBe("/admin/menu");
    expect(homeFor(user([], []))).toBe("/staff");
  });
});

describe("safeNext", () => {
  it("accepts same-origin paths only", () => {
    expect(safeNext("/kitchen")).toBe("/kitchen");
    expect(safeNext("/admin/menu?x=1")).toBe("/admin/menu?x=1");
    expect(safeNext(null)).toBeNull();
    expect(safeNext("https://evil.example")).toBeNull();
    expect(safeNext("//evil.example")).toBeNull();
    expect(safeNext("/\\evil.example")).toBeNull();
    expect(safeNext("/login?next=/x")).toBeNull();
  });
});
