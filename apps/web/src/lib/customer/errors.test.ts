import { describe, expect, it } from "vitest";
import { ApiError } from "@/lib/api/client";
import { customerError, sessionOpenError } from "./errors";

describe("customer error mapping", () => {
  it("extracts unavailable item ids", () => {
    const e = new ApiError(409, "ORDER_ITEM_UNAVAILABLE", "x", [{ menu_item_id: "a" }, { modifier_option_id: "o" }, {}]);
    const r = customerError(e);
    expect(r.kind).toBe("unavailable");
    expect(r.unavailableIds).toEqual(["a", "o"]);
  });

  it("maps network failures to a safe retry", () => {
    const r = customerError(new ApiError(0, "NETWORK_ERROR", "offline"));
    expect(r.kind).toBe("retry");
    expect(r.message).toMatch(/won't place a duplicate/);
  });

  it("maps session and orderability errors", () => {
    expect(customerError(new ApiError(409, "TABLE_SESSION_NOT_ORDERABLE", "x")).kind).toBe("not_orderable");
    expect(customerError(new ApiError(401, "TABLE_SESSION_CLOSED", "x")).kind).toBe("session_ended");
    expect(customerError(new ApiError(503, "PROVIDER_UNAVAILABLE", "x")).message).toMatch(/not been charged/);
    expect(customerError(new Error("boom")).kind).toBe("generic");
  });

  it("explains QR session failures", () => {
    expect(sessionOpenError(new ApiError(404, "NOT_FOUND", "Not found")).title).toMatch(/don't recognise/);
    expect(sessionOpenError(new ApiError(409, "TABLE_OCCUPIED", "x")).title).toMatch(/already in use/);
    expect(sessionOpenError(new ApiError(409, "TABLE_NOT_AVAILABLE", "x")).message).toMatch(/ask|help/i);
  });
});
