"""Simple in-process sliding-window rate limiter (single instance MVP).

Multi-instance deployments should swap this for a Redis-backed limiter (follow-up).
"""

from __future__ import annotations

import threading
import time
from collections import defaultdict, deque

from shared_kernel.errors import RateLimited


class RateLimiter:
    def __init__(self, limit: int, window_seconds: float) -> None:
        self.limit = limit
        self.window = window_seconds
        self._hits: dict[str, deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()

    def hit(self, key: str) -> None:
        now = time.monotonic()
        with self._lock:
            q = self._hits[key]
            while q and now - q[0] > self.window:
                q.popleft()
            if len(q) >= self.limit:
                raise RateLimited("Too many requests, slow down", code="RATE_LIMITED")
            q.append(now)

    def reset(self, key: str | None = None) -> None:
        with self._lock:
            if key is None:
                self._hits.clear()
            else:
                self._hits.pop(key, None)


_all: list[RateLimiter] = []


def limiter(limit: int, window_seconds: float) -> RateLimiter:
    rl = RateLimiter(limit, window_seconds)
    _all.append(rl)
    return rl


def reset_all() -> None:
    for rl in _all:
        rl.reset()
