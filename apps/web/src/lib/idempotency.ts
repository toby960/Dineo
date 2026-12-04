import { ApiError, newIdempotencyKey } from "./api/client";

/** Errors after which the same key must NOT be reused (the server recorded an outcome). */
const RESET_CODES = new Set(["PROVIDER_UNAVAILABLE", "IDEMPOTENCY_KEY_REUSED"]);

export function shouldResetKey(e: unknown): boolean {
  return e instanceof ApiError && RESET_CODES.has(e.code);
}

/**
 * Wraps a retryable write so that:
 *  - one Idempotency-Key is used for an attempt and all its retries until success,
 *  - concurrent calls (double tap) share the in-flight promise instead of sending twice,
 *  - after success (or an error that records an outcome) the next call gets a fresh key.
 */
export function createIdempotentAction<A extends unknown[], T>(
  fn: (key: string, ...args: A) => Promise<T>,
  genKey: () => string = newIdempotencyKey,
) {
  let key: string | null = null;
  let inflight: Promise<T> | null = null;
  const run = (...args: A): Promise<T> => {
    if (inflight) return inflight;
    key ??= genKey();
    const k = key;
    inflight = fn(k, ...args)
      .then((r) => {
        key = null;
        return r;
      })
      .catch((e: unknown) => {
        if (shouldResetKey(e)) key = null;
        throw e;
      })
      .finally(() => {
        inflight = null;
      });
    return inflight;
  };
  return {
    run,
    reset: () => {
      key = null;
    },
    get currentKey() {
      return key;
    },
  };
}
