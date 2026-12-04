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

describe("parseMoney edge cases", () => {
  it("rejects malformed input and handles currencies", () => {
    expect(parseMoney("12.5", "USD")).toBe(1250);
    expect(parseMoney("0.07", "USD")).toBe(7);
    expect(parseMoney("12.345", "USD")).toBeNull();
    expect(parseMoney("-1", "USD")).toBeNull();
    expect(parseMoney("1,000", "USD")).toBeNull();
    expect(parseMoney("1500", "JPY")).toBe(1500);
    expect(parseMoney("1.5", "JPY")).toBeNull();
    expect(parseMoney("1.234", "KWD")).toBe(1234);
  });
});
