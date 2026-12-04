"""Customer table-session dependency for payments routes.

Every customer route depends on the single object `customer_session_dependency`, so it can be
replaced with `app.dependency_overrides[customer_session_dependency] = fake` (tests, integration).

It delegates to `modules.tables.public.require_table_session()`, resolved LAZILY on first use:
importing the tables implementation at import time would register tables' ORM models even when
the tables module is not enabled (breaking schema-drift checks for partial builds). The
delegate is called with `(request, db)`, which is the signature of the tables implementation.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Annotated

from fastapi import Depends, Request

from modules.tables.public import TableSessionContext, require_table_session
from shared_kernel.db import DbSession
from shared_kernel.errors import Unauthenticated

_delegate: Callable[..., TableSessionContext] | None = None


def _resolve() -> Callable[..., TableSessionContext]:
    global _delegate
    if _delegate is None:
        try:
            _delegate = require_table_session()
        except ModuleNotFoundError as exc:  # tables module not built in this deployment
            if not (exc.name or "").startswith("modules.tables"):
                raise
            raise Unauthenticated("A table session is required", code="TABLE_SESSION_REQUIRED") from exc
    return _delegate


def customer_session_dependency(request: Request, db: DbSession) -> TableSessionContext:
    return _resolve()(request, db)


CustomerSession = Annotated[TableSessionContext, Depends(customer_session_dependency)]
