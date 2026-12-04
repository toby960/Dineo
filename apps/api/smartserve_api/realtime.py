"""Server-sent events. Messages are invalidation hints; clients re-fetch REST snapshots.

- Staff:    GET /api/v1/locations/{location_id}/realtime   (any staff of the location)
- Customer: GET /api/v1/customer/realtime                  (table session token)
"""

from __future__ import annotations

import asyncio
import json
import uuid
from collections.abc import AsyncIterator
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request
from fastapi.responses import StreamingResponse

from modules.identity.public import StaffContext, require_location_staff
from shared_kernel.realtime import Subscriber, broker

router = APIRouter(prefix="/api/v1", tags=["realtime"])
HEARTBEAT_SECONDS = 15.0


async def _stream(request: Request, sub: Subscriber) -> AsyncIterator[str]:
    broker.subscribe(sub)
    try:
        yield "event: hello\ndata: {}\n\n"
        while True:
            if await request.is_disconnected():
                break
            try:
                msg: dict[str, Any] = await asyncio.wait_for(sub.queue.get(), HEARTBEAT_SECONDS)
                yield f"event: change\ndata: {json.dumps(msg)}\n\n"
            except TimeoutError:
                yield ": heartbeat\n\n"
    finally:
        broker.unsubscribe(sub)


def _sse(request: Request, sub: Subscriber) -> StreamingResponse:
    return StreamingResponse(
        _stream(request, sub),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
    )


@router.get("/locations/{location_id}/realtime")
async def staff_stream(
    location_id: uuid.UUID,
    request: Request,
    ctx: Annotated[StaffContext, Depends(require_location_staff())],
) -> StreamingResponse:
    sub = Subscriber(ctx.tenant_id, ctx.location_id, None, asyncio.get_running_loop())
    return _sse(request, sub)


def customer_router() -> APIRouter:
    """Only mounted when the tables module is enabled."""
    from modules.tables.public import require_table_session

    customer = APIRouter(prefix="/api/v1", tags=["realtime"])
    table_session = Depends(require_table_session())

    # NB: with `from __future__ import annotations`, a type imported inside this function
    # can't be resolved by FastAPI, so the dependency is declared without that annotation.
    @customer.get("/customer/realtime")
    async def customer_stream(request: Request, session_ctx: Any = table_session) -> StreamingResponse:
        sub = Subscriber(
            session_ctx.tenant_id,
            session_ctx.location_id,
            session_ctx.table_session_id,
            asyncio.get_running_loop(),
        )
        return _sse(request, sub)

    return customer
