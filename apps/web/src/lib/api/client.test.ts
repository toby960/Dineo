import { afterEach, describe, expect, it, vi } from "vitest";
import { api, ApiError, STAFF_UNAUTHORIZED_EVENT } from "./client";

afterEach(() => {
  vi.restoreAllMocks();
  document.cookie = "ss_csrf=; expires=Thu, 01 Jan 1970 00:00:00 GMT";
});

describe("api client", () => {
  it("sends CSRF and idempotency headers on unsafe requests", async () => {
    document.cookie = "ss_csrf=abc123";
    const spy = vi.spyOn(globalThis, "fetch").mockResolvedValue(new Response("{}", { status: 201 }));
    await api("/api/v1/x", { method: "POST", body: { a: 1 }, idempotencyKey: "k-123456789" });
    const headers = spy.mock.calls[0][1]?.headers as Record<string, string>;
    expect(headers["X-CSRF-Token"]).toBe("abc123");
    expect(headers["Idempotency-Key"]).toBe("k-123456789");
  });

  it("parses the error envelope", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValue(
      new Response(
        JSON.stringify({ error: { code: "ORDER_ITEM_UNAVAILABLE", message: "gone", details: [], correlation_id: "c1" } }),
        { status: 409 },
      ),
    );
    await expect(api("/api/v1/x")).rejects.toMatchObject({ status: 409, code: "ORDER_ITEM_UNAVAILABLE", correlationId: "c1" });
  });

  it("maps network failure to NETWORK_ERROR", async () => {
    vi.spyOn(globalThis, "fetch").mockRejectedValue(new TypeError("Failed to fetch"));
    const err = (await api("/api/v1/x").catch((e: unknown) => e)) as ApiError;
    expect(err).toBeInstanceOf(ApiError);
    expect(err.code).toBe("NETWORK_ERROR");
  });

  it("announces an expired staff session, but not for customer calls or the login call", async () => {
    const seen = vi.fn();
    window.addEventListener(STAFF_UNAUTHORIZED_EVENT, seen);
    const unauthorized = () => new Response(JSON.stringify({ error: { code: "UNAUTHENTICATED", message: "no", details: [] } }), { status: 401 });
    vi.spyOn(globalThis, "fetch").mockImplementation(async () => unauthorized());
    await api("/api/v1/locations/x/tables").catch(() => undefined);
    expect(seen).toHaveBeenCalledTimes(1);
    await api("/api/v1/customer/menu", { auth: "customer" }).catch(() => undefined);
    await api("/api/v1/auth/login", { method: "POST", body: {} }).catch(() => undefined);
    expect(seen).toHaveBeenCalledTimes(1);
    window.removeEventListener(STAFF_UNAUTHORIZED_EVENT, seen);
  });
});
