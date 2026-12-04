import { act, renderHook, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { useLiveQuery } from "./live";

class FakeEventSource {
  static instances: FakeEventSource[] = [];
  listeners = new Map<string, ((ev: MessageEvent) => void)[]>();
  onerror: (() => void) | null = null;
  closed = false;
  constructor(public url: string) {
    FakeEventSource.instances.push(this);
  }
  addEventListener(type: string, fn: (ev: MessageEvent) => void) {
    this.listeners.set(type, [...(this.listeners.get(type) ?? []), fn]);
  }
  emit(type: string, data = "{}") {
    for (const fn of this.listeners.get(type) ?? []) fn(new MessageEvent(type, { data }));
  }
  close() {
    this.closed = true;
  }
}

beforeEach(() => {
  FakeEventSource.instances = [];
  vi.stubGlobal("EventSource", FakeEventSource);
});
afterEach(() => {
  vi.unstubAllGlobals();
});

describe("useLiveQuery", () => {
  it("resyncs on hello, goes offline immediately, and reopens the stream when back online", async () => {
    let n = 0;
    const fetcher = vi.fn(async () => ++n);
    const { result } = renderHook(() => useLiveQuery(fetcher, { sseUrl: "/sse", fallbackMs: 60_000 }));
    await waitFor(() => expect(result.current.data).toBe(1));
    expect(FakeEventSource.instances).toHaveLength(1);

    act(() => FakeEventSource.instances[0].emit("hello"));
    expect(result.current.connected).toBe(true);

    act(() => {
      window.dispatchEvent(new Event("offline"));
    });
    expect(result.current.connected).toBe(false);

    const before = fetcher.mock.calls.length;
    act(() => {
      window.dispatchEvent(new Event("online"));
    });
    await waitFor(() => expect(fetcher.mock.calls.length).toBeGreaterThan(before));
    expect(FakeEventSource.instances).toHaveLength(2);
    expect(FakeEventSource.instances[0].closed).toBe(true);
    act(() => FakeEventSource.instances[1].emit("hello"));
    expect(result.current.connected).toBe(true);
  });

  it("keeps the last snapshot and exposes the error when a refresh fails", async () => {
    let fail = false;
    const fetcher = vi.fn(async () => {
      if (fail) throw new Error("down");
      return "ok";
    });
    const { result } = renderHook(() => useLiveQuery(fetcher, { sseUrl: null, fallbackMs: 60_000 }));
    await waitFor(() => expect(result.current.data).toBe("ok"));
    fail = true;
    await act(() => result.current.refresh());
    expect(result.current.data).toBe("ok");
    expect((result.current.error as Error).message).toBe("down");
  });
});
