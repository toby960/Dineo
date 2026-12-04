"use client";

import { useCallback, useRef, useState } from "react";
import { staffError } from "./errors";

/**
 * Runs one async action at a time per key, tracking busy state and a friendly error.
 * Re-entrant calls with the same key while busy are ignored (double-tap safe).
 */
export function useAction() {
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const inflight = useRef(new Set<string>());

  const run = useCallback(async <T,>(key: string, fn: () => Promise<T>): Promise<T | undefined> => {
    if (inflight.current.has(key)) return undefined;
    inflight.current.add(key);
    setBusy(key);
    setError(null);
    try {
      return await fn();
    } catch (e) {
      setError(staffError(e));
      return undefined;
    } finally {
      inflight.current.delete(key);
      setBusy((b) => (b === key ? null : b));
    }
  }, []);

  return { busy, error, setError, run };
}
