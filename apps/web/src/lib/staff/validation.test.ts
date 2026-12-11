import { describe, expect, it } from "vitest";
import { intFieldError, nameError, tableLabelError } from "./validation";

describe("staff form validation", () => {
  it("checks whole-number ranges", () => {
    expect(intFieldError("60", 0, 3600)).toBeNull();
    expect(intFieldError("4000", 0, 3600)).toMatch(/0 to 3600/);
    expect(intFieldError("2.5", 0, 3600)).toBeTruthy();
    expect(intFieldError("", 15, 1440)).toBeTruthy();
    expect(intFieldError("-1", 0, 10)).toBeTruthy();
  });
  it("mirrors the server's table label pattern", () => {
    expect(tableLabelError("T12")).toBeNull();
    expect(tableLabelError("Patio 3/A #2")).toBeNull();
    expect(tableLabelError("-T")).toMatch(/starting with a letter or number/);
    expect(tableLabelError("T 1!")).toMatch(/letters, numbers/);
    expect(tableLabelError("x".repeat(41))).toMatch(/40/);
    expect(tableLabelError("  ")).toBe("Enter a label");
  });
  it("limits names", () => {
    expect(nameError("Lemon Tart", 160)).toBeNull();
    expect(nameError("x".repeat(161), 160)).toMatch(/160/);
    expect(nameError(" ", 120)).toBe("Enter a name");
  });
});
