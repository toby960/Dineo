import { describe, expect, it } from "vitest";
import { passwordChangePath, passwordProblem } from "./password";

describe("passwordProblem", () => {
  it("requires length, a change and a matching confirmation", () => {
    expect(passwordProblem("old-password", "short", "short")).toMatch(/at least 10/);
    expect(passwordProblem("same-password", "same-password", "same-password")).toMatch(/different/);
    expect(passwordProblem("old-password", "brand-new-pass", "brand-new-pasS")).toMatch(/do not match/);
    expect(passwordProblem("old-password", "brand-new-pass", "brand-new-pass")).toBeNull();
  });
});

describe("passwordChangePath", () => {
  it("marks the change as required and keeps the destination", () => {
    expect(passwordChangePath("/kitchen")).toBe("/account/password?required=1&next=%2Fkitchen");
    expect(passwordChangePath(null)).toBe("/account/password?required=1");
  });
});
