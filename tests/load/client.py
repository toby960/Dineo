"""Thin async HTTP wrapper that records every request into a Recorder."""

from __future__ import annotations

import asyncio
import time
import uuid
from typing import Any

import httpx

from tests.load.metrics import Recorder


class UnexpectedStatus(Exception):
    def __init__(self, label: str, status: int, body: str) -> None:
        super().__init__(f"{label}: {status} {body[:300]}")
        self.status = status
        self.body = body


class Api:
    def __init__(self, base_url: str, rec: Recorder, timeout: float = 30.0) -> None:
        self.base = base_url.rstrip("/")
        self.rec = rec
        limits = httpx.Limits(max_connections=2000, max_keepalive_connections=500)
        self.http = httpx.AsyncClient(base_url=self.base, timeout=timeout, limits=limits)
        # SSE streams get their own pool so they never starve request connections
        self.sse = httpx.AsyncClient(
            base_url=self.base,
            timeout=httpx.Timeout(10.0, read=None),
            limits=httpx.Limits(max_connections=5000, max_keepalive_connections=0),
        )

    async def close(self) -> None:
        await self.http.aclose()
        await self.sse.aclose()

    async def call(
        self,
        method: str,
        path: str,
        label: str,
        *,
        json: Any = None,
        content: bytes | None = None,
        headers: dict[str, str] | None = None,
        expect: tuple[int, ...] = (200, 201),
        ok_also: tuple[int, ...] = (),
        raise_unexpected: bool = True,
    ) -> httpx.Response | None:
        """Send a request; `ok_also` statuses are legitimate business outcomes (e.g. 409 conflict
        on a race we provoke on purpose) and are not counted as errors."""
        for attempt in range(3):
            t0 = time.perf_counter()
            try:
                r = await self.http.request(method, path, json=json, content=content, headers=headers)
                break
            except httpx.HTTPError as exc:
                ms = (time.perf_counter() - t0) * 1000
                self.rec.add(label, 0, ms, False, repr(exc))  # always counted as an error
                # connection refused => the server never saw the request: a phone would retry
                if isinstance(exc, httpx.ConnectError) and attempt < 2:
                    await asyncio.sleep(0.5 * (attempt + 1))
                    continue
                if raise_unexpected:
                    raise UnexpectedStatus(label, 0, repr(exc)) from exc
                return None
        ms = (time.perf_counter() - t0) * 1000
        good = r.status_code in expect or r.status_code in ok_also
        self.rec.add(label, r.status_code, ms, good, "" if good else r.text)
        if not good and raise_unexpected:
            raise UnexpectedStatus(label, r.status_code, r.text)
        return r


class Staff:
    """A logged-in staff member bound to one location."""

    def __init__(self, api: Api, token: str, location_id: str) -> None:
        self.api = api
        self.token = token
        self.location_id = location_id
        self.h = {"Authorization": f"Bearer {token}"}

    def loc(self, path: str) -> str:
        return f"/api/v1/locations/{self.location_id}{path}"

    async def req(self, method: str, path: str, label: str, body: Any = None, **kw: Any) -> Any:
        r = await self.api.call(method, self.loc(path), label, json=body, headers=self.h, **kw)
        if r is None or not r.content:
            return None
        return r.json() if r.status_code < 300 else None


class Guest:
    """One customer device (phone). Each device has its own client IP (X-Forwarded-For),
    as phones would behind the production reverse proxy."""

    def __init__(self, api: Api, ip: str) -> None:
        self.api = api
        self.ip = ip
        self.token: str | None = None
        self.session_id: str | None = None

    @property
    def h(self) -> dict[str, str]:
        h = {"X-Forwarded-For": self.ip}
        if self.token:
            h["X-Table-Session"] = self.token
        return h

    async def scan(self, qr_token: str) -> dict[str, Any]:
        r = await self.api.call(
            "POST", f"/api/v1/tables/qr/{qr_token}/sessions", "POST /tables/qr/{t}/sessions", headers=self.h
        )
        assert r is not None
        data = r.json()
        self.token = data["token"]
        self.session_id = data["table_session_id"]
        return data

    async def req(self, method: str, path: str, label: str, body: Any = None, **kw: Any) -> Any:
        extra = kw.pop("headers", {})
        r = await self.api.call(
            method, f"/api/v1/customer{path}", label, json=body, headers={**self.h, **extra}, **kw
        )
        if r is None or not r.content:
            return None
        return r.json() if r.status_code < 300 else None

    async def submit_order(
        self, items: list[dict[str, Any]], key: str | None = None, **kw: Any
    ) -> dict[str, Any] | None:
        key = key or f"load-{uuid.uuid4().hex}"
        return await self.req(  # type: ignore[no-any-return]
            "POST",
            "/orders",
            "POST /customer/orders",
            {"items": items},
            headers={"Idempotency-Key": key},
            **kw,
        )
