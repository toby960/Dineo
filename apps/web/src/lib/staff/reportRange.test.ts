import { describe, expect, it } from "vitest";
import { reportRangeError } from "./reportRange";

describe("report range", () => {
  it("accepts a single day and up to 366 days", () => {
    expect(reportRangeError("2026-12-09", "2026-12-09")).toBeNull();
    expect(reportRangeError("2026-01-01", "2026-12-31")).toBeNull(); // 364 days apart
    expect(reportRangeError("2024-01-01", "2024-12-31")).toBeNull(); // leap year, 365 apart
  });
  it("rejects reversed and too-long ranges", () => {
    expect(reportRangeError("2026-12-10", "2026-12-09")).toMatch(/on or after/);
    expect(reportRangeError("2025-01-01", "2026-01-02")).toMatch(/at most 366 days/); // 366 apart
    expect(reportRangeError("", "2026-01-02")).toBeTruthy();
  });
});
