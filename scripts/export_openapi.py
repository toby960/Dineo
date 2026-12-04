"""Export the API's OpenAPI schema to a file (used by apps/web `pnpm gen:api:file`).

Builds the app in-process (no DB access needed). Works around a backend bug: the
customer SSE route in smartserve_api/realtime.py imports TableSessionContext /
require_table_session inside a function while the module uses
`from __future__ import annotations`, so its annotation is an unresolvable forward
reference and /api/v1/openapi.json returns 500. We inject those names into the
module globals before building the schema (export only; the running API is untouched).

Usage: PYTHONPATH=.:packages:apps/api:apps/worker uv run python scripts/export_openapi.py out.json
"""

from __future__ import annotations

import json
import sys

import smartserve_api.realtime as realtime
from smartserve_api.main import create_app


def main() -> None:
    out = sys.argv[1] if len(sys.argv) > 1 else "openapi.json"
    from modules.tables.public import TableSessionContext, require_table_session

    realtime.TableSessionContext = TableSessionContext  # type: ignore[attr-defined]
    realtime.require_table_session = require_table_session  # type: ignore[attr-defined]
    app = create_app()
    schema = app.openapi()
    with open(out, "w", encoding="utf-8") as fh:
        json.dump(schema, fh, indent=1)
    print(f"wrote {out} ({len(schema.get('paths', {}))} paths)")


if __name__ == "__main__":
    main()
