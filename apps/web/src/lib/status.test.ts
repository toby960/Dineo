import { describe, expect, it } from "vitest";
import { humanize, initiatorLabel, orderStatus, tableStatus } from "./status";

describe("status labels", () => {
  it("labels payment initiators without exposing user IDs", () => {
    expect(initiatorLabel("customer", "sess-1", "me")).toBe("Guest (table QR)");
    expect(initiatorLabel("staff", "me", "me")).toBe("You");
    expect(initiatorLabel("staff", "3f1c0e2a-uuid", "me")).toBe("Staff member");
    expect(initiatorLabel("system", "x", "me")).toBe("System");
    expect(initiatorLabel("webhook_job", "x", "me")).toBe("Webhook job");
  });

  it("falls back to a humanized label for unknown statuses", () => {
    expect(orderStatus("READY").label).toBe("Ready");
    expect(tableStatus("SOMETHING_NEW")).toEqual({ label: "Something new", tone: "neutral" });
    expect(humanize("PAID_AWAITING_CLEARANCE")).toBe("Paid awaiting clearance");
  });
});
