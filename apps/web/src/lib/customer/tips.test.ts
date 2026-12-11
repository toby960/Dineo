import { describe, expect, it } from "vitest";
import { clampTip, safeReturnPath, tipFor, withReturnPath } from "./tips";

describe("tips and redirects", () => {
  it("computes percentage tips rounding half up", () => {
    expect(tipFor(4567, 15)).toBe(685); // 685.05
    expect(tipFor(1000, 0)).toBe(0);
    expect(tipFor(333, 50)).toBe(167); // 166.5 -> 167
    expect(clampTip(5000, 1000)).toBe(1000);
  });

  it("adds a return path only for the fake provider on our origin", () => {
    const o = "http://localhost:3000";
    expect(withReturnPath(`${o}/fake-pay/abc`, "/t/x/payment/1", o)).toBe(`${o}/fake-pay/abc?return=%2Ft%2Fx%2Fpayment%2F1`);
    expect(withReturnPath("https://psp.example/pay/1", "/t/x", o)).toBe("https://psp.example/pay/1");
  });

  it("rejects open redirects", () => {
    expect(safeReturnPath("/t/abc/payment/1")).toBe("/t/abc/payment/1");
    expect(safeReturnPath("//evil.example")).toBeNull();
    expect(safeReturnPath("https://evil.example")).toBeNull();
    expect(safeReturnPath("/\\evil")).toBeNull();
  });
});

import { effectiveTip, normalizeSplitParts, parseSplitParts } from "./tips";

describe("split parts", () => {
  it("accepts whole numbers 2–20 only", () => {
    expect(parseSplitParts("3")).toBe(3);
    expect(parseSplitParts("2.5")).toBeNull();
    expect(parseSplitParts("1")).toBeNull();
    expect(parseSplitParts("21")).toBeNull();
    expect(parseSplitParts("")).toBeNull();
  });
  it("normalises on blur", () => {
    expect(normalizeSplitParts("2.5")).toBe(3);
    expect(normalizeSplitParts("1")).toBe(2);
    expect(normalizeSplitParts("99")).toBe(20);
    expect(normalizeSplitParts("abc")).toBe(2);
  });
});

describe("effective tip", () => {
  it("ignores an invalid custom tip so the Pay label stays payable", () => {
    expect(effectiveTip("custom", 3206, 4000)).toEqual({ tip: 0, customInvalid: true });
    expect(effectiveTip("custom", 3206, null)).toEqual({ tip: 0, customInvalid: true });
    expect(effectiveTip("custom", 3206, 500)).toEqual({ tip: 500, customInvalid: false });
    expect(effectiveTip("15", 3206, null)).toEqual({ tip: 481, customInvalid: false });
    expect(effectiveTip("none", 3206, 999)).toEqual({ tip: 0, customInvalid: false });
  });
});
