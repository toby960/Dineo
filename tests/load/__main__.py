"""SmartServe load harness CLI.

    uv run python -m tests.load --profile pilot
    uv run python -m tests.load --quick            # < 60 s smoke, suitable for CI
    uv run python -m tests.load --profile stepup --steps 50,100,200,400 --step-s 30

See tests/load/README.md. Exit code 1 if any correctness check fails or any 5xx was seen.
"""

from __future__ import annotations

import argparse
import asyncio
import os
import random
import resource
import sys
import time
from typing import Any

from tests.load import scenarios as sc
from tests.load import verify
from tests.load.client import Api
from tests.load.metrics import Recorder, Sampler
from tests.load.world import build_world, run_id

ALL = ["s1", "s2", "s3", "s4", "s5", "s6", "s7"]


def _psycopg_dsn(url: str) -> str:
    return url.replace("postgresql+psycopg://", "postgresql://")


def parse() -> argparse.Namespace:
    ap = argparse.ArgumentParser(prog="python -m tests.load")
    ap.add_argument("--base-url", default=os.environ.get("LOAD_API_URL", "http://127.0.0.1:8100"))
    ap.add_argument(
        "--db-url",
        default=os.environ.get(
            "SMARTSERVE_DATABASE_URL",
            "postgresql+psycopg://smartserve:smartserve@localhost:55432/smartserve_load",
        ),
        help="the API's database (read-only sampling and verification)",
    )
    ap.add_argument("--bootstrap-token", default=os.environ.get("SMARTSERVE_BOOTSTRAP_TOKEN", ""))
    ap.add_argument(
        "--webhook-secret",
        default=os.environ.get("SMARTSERVE_FAKE_PAYMENT_WEBHOOK_SECRET", "dev-fake-webhook-secret"),
    )
    ap.add_argument("--profile", choices=[*sc.PROFILES, "stepup"], default="pilot")
    ap.add_argument("--quick", action="store_true", help="tiny smoke profile, < 60 s")
    ap.add_argument("--scenarios", default=",".join(ALL), help="comma list of s1..s7")
    ap.add_argument("--soak-s", type=float, help="override soak duration")
    ap.add_argument("--steps", default="50,100,200,300,400,600,800", help="step-up device counts")
    ap.add_argument("--step-s", type=float, default=30)
    ap.add_argument("--stepup-locations", type=int, default=3)
    ap.add_argument("--stepup-tables", type=int, default=60)
    ap.add_argument("--worker-pid", type=int, action="append", default=[], help="separate worker pid(s)")
    ap.add_argument("--out", default="", help="write JSON results here")
    ap.add_argument("--seed", type=int, default=7)
    return ap.parse_args()


async def main() -> int:
    a = parse()
    if a.quick:
        a.profile = "quick"
    if not a.bootstrap_token:
        print("set SMARTSERVE_BOOTSTRAP_TOKEN (same value as the API's)")
        return 2
    _, hard = resource.getrlimit(resource.RLIMIT_NOFILE)
    resource.setrlimit(resource.RLIMIT_NOFILE, (min(hard, 65536) if hard > 0 else 65536, hard))
    dsn = _psycopg_dsn(a.db_url)
    dbname = dsn.rsplit("/", 1)[1].split("?")[0]
    port = int(a.base_url.rsplit(":", 1)[1].split("/")[0])
    api = Api(a.base_url, Recorder())
    sampler = Sampler(dsn, dbname, port, interval=1.0 if a.quick else 2.0, worker_pids=a.worker_pid)
    print(f"API pids sampled: {sampler.pids}  worker pids: {a.worker_pid}")
    await sampler.start()
    rng = random.Random(a.seed)
    rid = run_id()
    results: dict[str, Any] = {
        "profile": a.profile,
        "run_id": rid,
        "started": time.strftime("%Y-%m-%dT%H:%M:%S"),
    }
    t_start = time.monotonic()
    try:
        if a.profile == "stepup":
            t0 = time.monotonic()
            world = await build_world(api, a.bootstrap_token, a.stepup_locations, a.stepup_tables, rid)
            print(f"world built in {time.monotonic() - t0:.1f}s")
            ctx = sc.Ctx(api, world, sampler, dsn, a.webhook_secret, rng)
            await sc.step_up(ctx, [int(x) for x in a.steps.split(",")], a.step_s)
        else:
            p = sc.PROFILES[a.profile]
            if a.soak_s is not None:
                p.soak_s = a.soak_s
            t0 = time.monotonic()
            world = await build_world(api, a.bootstrap_token, p.locations, p.tables, rid)
            results["setup"] = {"seconds": round(time.monotonic() - t0, 1), "http": api.rec.summary()}
            built = results["setup"]["seconds"]
            print(f"world: {p.locations} location(s) x {p.tables} tables, built in {built}s")
            sc.Bots.poll_s = p.poll_s
            ctx = sc.Ctx(api, world, sampler, dsn, a.webhook_secret, rng)
            wanted = a.scenarios.split(",")
            if a.quick and a.scenarios == ",".join(ALL):
                wanted = ["s1", "s2", "s3", "s4", "s5", "s7"]  # S7 already includes dashboards
            try:
                if any(s in wanted for s in ("s1", "s2", "s3", "s4", "s5")):
                    await sc.s1_browse(ctx, p)  # opens the sessions the next scenarios reuse
                if "s2" in wanted:
                    await sc.s2_concurrent_carts(ctx, p, rounds=1 if a.quick else 2)
                if "s3" in wanted:
                    await sc.s3_burst(ctx, p)
                if "s4" in wanted:
                    await sc.s4_kds(ctx, p)
                if "s5" in wanted:
                    await sc.s5_webhooks(ctx, p)
                if "s6" in wanted:
                    await sc.s6_dashboard(ctx, p)
                if "s7" in wanted:
                    await sc.s7_soak(ctx, p)
            except Exception as exc:  # degraded server: keep partial results, fail the run
                print(f"scenario aborted: {exc!r}"[:500])
                results["aborted"] = repr(exc)[:500]
        results.update(ctx.results)
        drain = await asyncio.to_thread(verify.wait_outbox_drained, dsn, 120)
        reports = {}
        for loc in ctx.world.locations:
            reports[loc.id] = {
                "payments": await loc.staff.req("GET", "/reports/payments", "GET /reports/payments"),
                "sales": await loc.staff.req("GET", "/reports/sales", "GET /reports/sales"),
            }
        results["final_outbox_drain_s"] = round(drain, 2)
        results["reports"] = reports
        results["verify"] = await asyncio.to_thread(verify.check_all, dsn, ctx.world.tenant_id, reports)
    finally:
        await sampler.stop()
        await api.close()
    results["total_s"] = round(time.monotonic() - t_start, 1)
    results["resources_whole_run"] = sampler.summary()
    total_5xx = sum(
        v["http"]["http_5xx"]
        for v in results.values()
        if isinstance(v, dict) and isinstance(v.get("http"), dict)
    ) + sum(s["http"]["http_5xx"] for s in results.get("step_up", []))
    results["total_5xx"] = total_5xx
    ok = results["verify"]["ok"] and total_5xx == 0 and "aborted" not in results
    print("\nCorrectness checks:")
    for name, c in results["verify"]["checks"].items():
        detail = {k: v for k, v in c.items() if k != "ok"}
        print(f"  [{'ok' if c.get('ok', True) else 'FAIL'}] {name}: {detail}")
    print(f"total 5xx: {total_5xx}   total time: {results['total_s']}s   => {'PASS' if ok else 'FAIL'}")
    if a.out:
        sc.dump(results, a.out)
        print(f"results written to {a.out}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
