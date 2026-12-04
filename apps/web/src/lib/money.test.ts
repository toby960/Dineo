import { describe, expect, it } from "vitest";
import { formatMoney, parseMoney } from "./money";

describe("money", () => {
  it("formats minor units", () => {
    expect(formatMoney(1050, "USD")).toBe("$10.50");
    expect(formatMoney(500, "JPY")).toBe("¥500");
  });
  it("parses decimal input into minor units", () => {
    expect(parseMoney("12.5", "USD")).toBe(1250);
    expect(parseMoney("12.05", "USD")).toBe(1205);
    expect(parseMoney("7", "USD")).toBe(700);
    expect(parseMoney("1.234", "USD")).toBeNull();
    expect(parseMoney("-1", "USD")).toBeNull();
    expect(parseMoney("abc", "USD")).toBeNull();
    expect(parseMoney("500", "JPY")).toBe(500);
  });
});
