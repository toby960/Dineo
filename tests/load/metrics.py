# ruff: noqa: S603, S607  (fixed argv: lsof/pgrep/ps with integer pids, no shell)
"""Latency/throughput recording and resource sampling for the load harness.

Stdlib + psycopg (already a project dependency) only.
"""

from __future__ import annotations

import asyncio
import contextlib
import math
import statistics
import subprocess
import time
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from typing import Any

import psycopg


def pct(values: list[float], p: float) -> float:
    """Nearest-rank percentile (p in 0..100). Empty -> nan."""
    if not values:
        return math.nan
    s = sorted(values)
    k = max(0, min(len(s) - 1, math.ceil(p / 100 * len(s)) - 1))
    return s[k]


@dataclass
class Sample:
    label: str
    status: int  # 0 = transport error / timeout
    ms: float
    t: float  # monotonic end time
    ok: bool


@dataclass
class Recorder:
    """Collects one Sample per HTTP request. Not thread-safe (single event loop)."""

    samples: list[Sample] = field(default_factory=list)
    started: float = field(default_factory=time.monotonic)
    errors: list[str] = field(default_factory=list)  # first N unexpected responses (for evidence)
    custom: dict[str, list[float]] = field(default_factory=lambda: defaultdict(list))

    def add(self, label: str, status: int, ms: float, ok: bool, detail: str = "") -> None:
        self.samples.append(Sample(label, status, ms, time.monotonic(), ok))
        if not ok and len(self.errors) < 40:
            self.errors.append(f"{label} -> {status} {detail[:300]}")

    def observe(self, metric: str, value_ms: float) -> None:
        """Non-HTTP latency (e.g. submit -> KDS visible)."""
        self.custom[metric].append(value_ms)

    def summary(self, since: float | None = None, until: float | None = None) -> dict[str, Any]:
        rows = [
            s for s in self.samples if (since is None or s.t >= since) and (until is None or s.t <= until)
        ]
        t0 = since if since is not None else self.started
        t1 = until if until is not None else time.monotonic()
        dur = max(t1 - t0, 1e-6)
        by: dict[str, list[Sample]] = defaultdict(list)
        for s in rows:
            by[s.label].append(s)
        endpoints = {}
        for label, ss in sorted(by.items()):
            ms = [s.ms for s in ss]
            endpoints[label] = {
                "count": len(ss),
                "rps": round(len(ss) / dur, 2),
                "errors": sum(1 for s in ss if not s.ok),
                "p50": round(pct(ms, 50), 1),
                "p95": round(pct(ms, 95), 1),
                "p99": round(pct(ms, 99), 1),
                "max": round(max(ms), 1),
                "codes": dict(Counter(s.status for s in ss)),
            }
        all_ms = [s.ms for s in rows]
        codes = Counter(s.status for s in rows)
        return {
            "duration_s": round(dur, 1),
            "requests": len(rows),
            "rps": round(len(rows) / dur, 1),
            "errors": sum(1 for s in rows if not s.ok),
            "error_rate": round(sum(1 for s in rows if not s.ok) / max(len(rows), 1), 4),
            "http_5xx": sum(v for k, v in codes.items() if k >= 500),
            "transport_errors": codes.get(0, 0),
            "p50": round(pct(all_ms, 50), 1),
            "p95": round(pct(all_ms, 95), 1),
            "p99": round(pct(all_ms, 99), 1),
            "codes": dict(codes),
            "endpoints": endpoints,
        }

    def custom_summary(self) -> dict[str, Any]:
        out = {}
        for k, v in sorted(self.custom.items()):
            out[k] = {
                "count": len(v),
                "p50": round(pct(v, 50), 1),
                "p95": round(pct(v, 95), 1),
                "p99": round(pct(v, 99), 1),
                "max": round(max(v), 1) if v else math.nan,
                "mean": round(statistics.fmean(v), 1) if v else math.nan,
            }
        return out


def api_pids(port: int) -> list[int]:
    """PIDs of the process listening on `port` plus its children (uvicorn workers)."""
    try:
        out = subprocess.run(
            ["lsof", "-nP", f"-iTCP:{port}", "-sTCP:LISTEN", "-t"],
            capture_output=True,
            text=True,
            check=False,
        ).stdout
    except FileNotFoundError:
        return []
    pids = {int(p) for p in out.split()}
    for pid in list(pids):
        kids = subprocess.run(["pgrep", "-P", str(pid)], capture_output=True, text=True, check=False).stdout
        pids |= {int(k) for k in kids.split()}
    return sorted(pids)


def ps_sample(pids: list[int]) -> tuple[float, float]:
    """(sum %CPU, sum RSS MiB) of the given pids via ps."""
    if not pids:
        return math.nan, math.nan
    out = subprocess.run(
        ["ps", "-o", "%cpu=,rss=", "-p", ",".join(map(str, pids))],
        capture_output=True,
        text=True,
        check=False,
    ).stdout
    cpu = rss = 0.0
    for line in out.splitlines():
        parts = line.split()
        if len(parts) == 2:
            cpu += float(parts[0])
            rss += float(parts[1]) / 1024
    return cpu, rss


@dataclass
class ResourceSample:
    t: float
    db_conns: int
    db_active: int
    db_idle_in_tx: int
    outbox_pending: int
    outbox_oldest_s: float
    dead_letters: int
    cpu_pct: float
    rss_mb: float
    worker_cpu_pct: float


class Sampler:
    """Samples Postgres + process resources every `interval` seconds in a background task."""

    def __init__(
        self, dsn: str, dbname: str, port: int, interval: float = 2.0, worker_pids: list[int] | None = None
    ) -> None:
        self.dsn = dsn
        self.dbname = dbname
        self.port = port
        self.interval = interval
        self.samples: list[ResourceSample] = []
        self._task: asyncio.Task[None] | None = None
        self.pids = api_pids(port)
        self.worker_pids = worker_pids or []

    async def start(self) -> None:
        self._task = asyncio.create_task(self._run())

    async def stop(self) -> None:
        if self._task:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task

    async def _run(self) -> None:
        async with await psycopg.AsyncConnection.connect(self.dsn, autocommit=True) as conn:
            while True:
                try:
                    await self._sample(conn)
                except Exception as exc:  # sampling must never kill the run
                    print(f"[sampler] {exc!r}")
                await asyncio.sleep(self.interval)

    async def _sample(self, conn: psycopg.AsyncConnection[Any]) -> None:
        cur = await conn.execute(
            """
            select count(*),
                   count(*) filter (where state = 'active'),
                   count(*) filter (where state like 'idle in transaction%%')
            from pg_stat_activity where datname = %s and pid <> pg_backend_pid()
            """,
            (self.dbname,),
        )
        conns, active, idle_tx = await cur.fetchone() or (0, 0, 0)
        cur = await conn.execute(
            "select count(*), coalesce(extract(epoch from now() - min(created_at)), 0) "
            "from platform_outbox where dispatched_at is null"
        )
        pending, oldest = await cur.fetchone() or (0, 0)
        cur = await conn.execute(
            "select count(*) from platform_delivery_failures where dead_lettered_at is not null"
        )
        (dead,) = await cur.fetchone() or (0,)
        cpu, rss = await asyncio.to_thread(ps_sample, self.pids)
        wcpu, _ = await asyncio.to_thread(ps_sample, self.worker_pids) if self.worker_pids else (0.0, 0.0)
        self.samples.append(
            ResourceSample(
                time.monotonic(),
                conns,
                active,
                idle_tx,
                pending,
                float(oldest),
                dead,
                cpu,
                rss,
                wcpu,
            )
        )

    def summary(self, since: float | None = None, until: float | None = None) -> dict[str, Any]:
        ss = [s for s in self.samples if (since is None or s.t >= since) and (until is None or s.t <= until)]
        if not ss:
            return {}

        def mx(attr: str) -> float:
            return round(max(getattr(s, attr) for s in ss), 1)

        def avg(attr: str) -> float:
            return round(statistics.fmean(getattr(s, attr) for s in ss), 1)

        return {
            "samples": len(ss),
            "db_conns_max": mx("db_conns"),
            "db_conns_avg": avg("db_conns"),
            "db_active_max": mx("db_active"),
            "db_idle_in_tx_max": mx("db_idle_in_tx"),
            "outbox_pending_max": mx("outbox_pending"),
            "outbox_oldest_s_max": mx("outbox_oldest_s"),
            "dead_letters_max": mx("dead_letters"),
            "api_cpu_pct_avg": avg("cpu_pct"),
            "api_cpu_pct_max": mx("cpu_pct"),
            "api_rss_mb_max": mx("rss_mb"),
            "worker_cpu_pct_avg": avg("worker_cpu_pct"),
        }
