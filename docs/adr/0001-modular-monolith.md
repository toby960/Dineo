# ADR-0001: Modular monolith
Status: accepted (2026-12-04)
Context: greenfield; small team plus parallel coding agents; pilot scale (CLAUDE.md §2, §4).
Decision: one FastAPI app + optional worker + one PostgreSQL database. Modules under
`modules/` expose only `public.py`; boundaries enforced by `tests/test_module_boundaries.py`;
no cross-module foreign keys; tables prefixed by module.
Consequences: simple deploy/test; extraction later requires replacing in-process `public`
calls with HTTP/events — kept narrow on purpose.
