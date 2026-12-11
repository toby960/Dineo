import { describe, expect, it } from "vitest";
import { canGuestCancel, nextCancelDeadline } from "./cancel";

const now = Date.parse("2026-12-11T12:00:00Z");
describe("guest cancel window", () => {
  it("follows cancellable_until and status", () => {
    expect(canGuestCancel({ status: "SUBMITTED", cancellable_until: "2026-12-11T12:00:30Z" }, now)).toBe(true);
    expect(canGuestCancel({ status: "SUBMITTED", cancellable_until: "2026-12-11T11:59:59Z" }, now)).toBe(false);
    expect(canGuestCancel({ status: "SUBMITTED", cancellable_until: null }, now)).toBe(false);
    expect(canGuestCancel({ status: "IN_PREPARATION", cancellable_until: "2026-12-11T12:00:30Z" }, now)).toBe(false);
  });
  it("finds the next window to close", () => {
    expect(
      nextCancelDeadline(
        [
          { status: "ACCEPTED", cancellable_until: "2026-12-11T12:00:40Z" },
          { status: "SUBMITTED", cancellable_until: "2026-12-11T12:00:10Z" },
          { status: "SERVED", cancellable_until: null },
        ],
        now,
      ),
    ).toBe(10_000);
    expect(nextCancelDeadline([], now)).toBeNull();
  });
});
