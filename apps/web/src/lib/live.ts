"use client";

import { useCallback, useEffect, useRef, useState } from "react";

/**
 * Loads an authoritative REST snapshot and re-fetches it when the server sends an SSE
 * "change" hint, on reconnect, when the tab becomes visible, and on a slow fallback timer.
 * SSE messages are hints only — state always comes from the snapshot (KDS resync rule).
 */
export function useLiveQuery<T>(
  fetcher: (signal: AbortSignal) => Promise<T>,
  opts: {
    sseUrl?: string | null;
    fallbackMs?: number;
    enabled?: boolean;
    filter?: (hint: Hint) => boolean;
    /** Coalesce bursts of hints into one refetch (busy screens: raise to cut snapshot load). */
    debounceMs?: number;
  } = {},
) {
  const { sseUrl, fallbackMs = 20000, enabled = true, debounceMs = 150 } = opts;
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [loading, setLoading] = useState(true);
  const [connected, setConnected] = useState(false);
  const fetcherRef = useRef(fetcher);
  const filterRef = useRef(opts.filter);
  const abortRef = useRef<AbortController | null>(null);
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);

  useEffect(() => {
    fetcherRef.current = fetcher;
    filterRef.current = opts.filter;
  });

  const refresh = useCallback(async () => {
    abortRef.current?.abort();
    const ctrl = new AbortController();
    abortRef.current = ctrl;
    try {
      const result = await fetcherRef.current(ctrl.signal);
      if (!ctrl.signal.aborted) {
        setData(result);
        setError(null);
      }
    } catch (e) {
      if ((e as Error).name !== "AbortError") setError(e);
    } finally {
      if (!ctrl.signal.aborted) setLoading(false);
    }
  }, []);

  const schedule = useCallback(() => {
    if (timer.current) clearTimeout(timer.current);
    timer.current = setTimeout(() => void refresh(), debounceMs); // coalesce bursts of hints
  }, [refresh, debounceMs]);

  useEffect(() => {
    if (!enabled) return;
    void refresh();
    const interval = setInterval(() => void refresh(), fallbackMs);
    const onVisible = () => document.visibilityState === "visible" && void refresh();
    document.addEventListener("visibilitychange", onVisible);
    return () => {
      clearInterval(interval);
      document.removeEventListener("visibilitychange", onVisible);
      abortRef.current?.abort();
    };
  }, [enabled, fallbackMs, refresh]);

  // Network drop/return (phones switching networks): mark disconnected straight away, and on
  // return reopen the stream (its "hello" triggers a resync) and refresh immediately.
  const [generation, setGeneration] = useState(0);
  useEffect(() => {
    if (!enabled) return;
    const onOffline = () => setConnected(false);
    const onOnline = () => {
      setGeneration((g) => g + 1);
      void refresh();
    };
    window.addEventListener("offline", onOffline);
    window.addEventListener("online", onOnline);
    return () => {
      window.removeEventListener("offline", onOffline);
      window.removeEventListener("online", onOnline);
    };
  }, [enabled, refresh]);

  useEffect(() => {
    if (!enabled || !sseUrl || typeof EventSource === "undefined") return;
    if (typeof navigator !== "undefined" && navigator.onLine === false) return; // "online" reopens it
    const es = new EventSource(sseUrl, { withCredentials: true });
    es.addEventListener("hello", () => {
      setConnected(true);
      schedule(); // resync after (re)connect
    });
    es.addEventListener("change", (ev) => {
      try {
        const hint = JSON.parse((ev as MessageEvent).data) as Hint;
        if (!filterRef.current || filterRef.current(hint)) schedule();
      } catch {
        schedule();
      }
    });
    es.onerror = () => setConnected(false); // EventSource reconnects automatically
    return () => {
      es.close();
      setConnected(false);
    };
  }, [enabled, sseUrl, schedule, generation]);

  return { data, error, loading, connected, refresh, setData };
}

export interface Hint {
  event_type: string;
  aggregate_id: string;
  occurred_at: string;
  order_id?: string;
  table_id?: string;
  table_session_id?: string;
  ticket_id?: string;
  station_id?: string;
  bill_id?: string;
  task_id?: string;
  status?: string;
  kind?: string;
}

/** KDS: only kitchen/order hints can change tickets; skip other stations' hints when filtered. */
export function kitchenHintFilter(stationId: string | "all") {
  return (hint: Hint) => {
    if (!hint.event_type.startsWith("kitchen.") && !hint.event_type.startsWith("order.")) return false;
    const station = (hint as Hint & { station_id?: string }).station_id;
    return stationId === "all" || !station || station === stationId;
  };
}
