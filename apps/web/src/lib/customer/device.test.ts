import { afterEach, describe, expect, it } from "vitest";
import { deviceKey, newDeviceKey } from "./device";

describe("device key", () => {
  afterEach(() => localStorage.clear());

  it("is 43 url-safe characters without padding", () => {
    const k = newDeviceKey();
    expect(k).toMatch(/^[A-Za-z0-9_-]{43}$/);
    expect(newDeviceKey((a) => a.fill(255))).toBe("_".repeat(42) + "8");
  });

  it("is created once and reused", () => {
    const a = deviceKey();
    expect(deviceKey()).toBe(a);
    expect(localStorage.getItem("ss.device")).toBe(a);
  });

  it("replaces a corrupt stored value", () => {
    localStorage.setItem("ss.device", "short");
    expect(deviceKey()).toMatch(/^[A-Za-z0-9_-]{43}$/);
  });
});
