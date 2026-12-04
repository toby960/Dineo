import { describe, expect, it, vi } from "vitest";
import { ApiError } from "./api/client";
import { createIdempotentAction } from "./idempotency";

function keys() {
  let n = 0;
  return () => `k${++n}`;
}

describe("createIdempotentAction", () => {
  it("shares one request between concurrent calls (double tap)", async () => {
    const fn = vi.fn(async (key: string) => key);
    const a = createIdempotentAction(fn, keys());
    const [r1, r2] = await Promise.all([a.run(), a.run()]);
    expect(fn).toHaveBeenCalledTimes(1);
    expect(r1).toBe("k1");
    expect(r2).toBe("k1");
  });

  it("reuses the key on retry after a network error, then rotates after success", async () => {
    const fn = vi
      .fn<(key: string) => Promise<string>>()
      .mockRejectedValueOnce(new ApiError(0, "NETWORK_ERROR", "offline"))
      .mockResolvedValue("ok");
    const a = createIdempotentAction(fn, keys());
    await expect(a.run()).rejects.toMatchObject({ code: "NETWORK_ERROR" });
    await a.run();
    expect(fn.mock.calls.map((c) => c[0])).toEqual(["k1", "k1"]);
    await a.run();
    expect(fn.mock.calls[2][0]).toBe("k2");
  });

  it("uses a fresh key after the provider recorded a failure", async () => {
    const fn = vi
      .fn<(key: string) => Promise<string>>()
      .mockRejectedValueOnce(new ApiError(503, "PROVIDER_UNAVAILABLE", "down"))
      .mockResolvedValue("ok");
    const a = createIdempotentAction(fn, keys());
    await expect(a.run()).rejects.toBeInstanceOf(ApiError);
    await a.run();
    expect(fn.mock.calls.map((c) => c[0])).toEqual(["k1", "k2"]);
  });
});
