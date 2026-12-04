"""Simple in-process sliding-window rate limiter (single instance MVP).

Multi-instance deployments should swap this for a Redis-backed limiter (follow-up).

Two usage styles:
- `hit(key)`: count every attempt and raise once the window is full.
- `check(key)` + `record(key)`: count only some outcomes (e.g. failed logins), so that
  legitimate traffic never consumes the budget.

Memory is bounded: idle keys are swept periodically and the number of tracked keys is capped,
so an attacker cycling through unique keys (e.g. random emails) cannot grow the process
without limit.
"""

from __future__ import annotations

import threading
import time
from collections import deque

from shared_kernel.errors import RateLimited

_SWEEP_EVERY = 1024  # operations between idle-key sweeps
DEFAULT_MAX_KEYS = 50_000


class RateLimiter:
    def __init__(self, limit: int, window_seconds: float, max_keys: int = DEFAULT_MAX_KEYS) -> None:
        self.limit = limit
        self.window = window_seconds
        self.max_keys = max_keys
        self._hits: dict[str, deque[float]] = {}
        self._lock = threading.Lock()
        self._ops = 0

    # -- internals (call with lock held) ------------------------------------------------
    def _prune(self, key: str, now: float) -> deque[float] | None:
        q = self._hits.get(key)
        if q is None:
            return None
        while q and now - q[0] > self.window:
            q.popleft()
        if not q:
            del self._hits[key]
            return None
        return q

    def _maybe_sweep(self, now: float) -> None:
        self._ops += 1
        if self._ops % _SWEEP_EVERY and len(self._hits) < self.max_keys:
            return
        for k in list(self._hits):
            self._prune(k, now)
        # Still at the cap after expiring idle keys: drop the oldest-touched 10% in one batch
        # (so the sort is amortised). This weakens limiting only under a key-flooding attack
        # and never lets memory grow unbounded.
        overflow = len(self._hits) - int(self.max_keys * 0.9) if len(self._hits) >= self.max_keys else 0
        if overflow > 0:
            oldest = sorted(self._hits.items(), key=lambda kv: kv[1][-1])[:overflow]
            for k, _ in oldest:
                del self._hits[k]

    def _append(self, key: str, now: float) -> None:
        self._maybe_sweep(now)
        self._hits.setdefault(key, deque()).append(now)

    # -- public API -----------------------------------------------------------------------
    def hit(self, key: str) -> None:
        now = time.monotonic()
        with self._lock:
            q = self._prune(key, now)
            if q is not None and len(q) >= self.limit:
                raise RateLimited("Too many requests, slow down", code="RATE_LIMITED")
            self._append(key, now)

    def check(self, key: str) -> None:
        """Raise if `key` has exhausted its budget; does not consume budget."""
        now = time.monotonic()
        with self._lock:
            q = self._prune(key, now)
            if q is not None and len(q) >= self.limit:
                raise RateLimited("Too many requests, slow down", code="RATE_LIMITED")

    def record(self, key: str) -> None:
        """Consume one unit of budget for `key` (e.g. after a failed attempt)."""
        now = time.monotonic()
        with self._lock:
            self._prune(key, now)
            self._append(key, now)

    def tracked_keys(self) -> int:
        with self._lock:
            return len(self._hits)

    def reset(self, key: str | None = None) -> None:
        with self._lock:
            if key is None:
                self._hits.clear()
            else:
                self._hits.pop(key, None)


_all: list[RateLimiter] = []


def limiter(limit: int, window_seconds: float, max_keys: int = DEFAULT_MAX_KEYS) -> RateLimiter:
    rl = RateLimiter(limit, window_seconds, max_keys)
    _all.append(rl)
    return rl


def reset_all() -> None:
    for rl in _all:
        rl.reset()
