# ADR-0002: Python 3.12, FastAPI, Pydantic v2, SQLAlchemy 2 (sync), PostgreSQL 16
Status: accepted (2026-12-04)
Decision: stack from CLAUDE.md §5. SQLAlchemy is used synchronously (FastAPI runs sync
endpoints in a threadpool): simpler transactions and fewer async pitfalls for agents.
Request transaction = `DbSession` dependency with `scope="function"` so COMMIT happens
before the response is sent. Money as integer minor units. uv for dependency management.
Operating cost: one Postgres instance (managed ~$15–50/mo at pilot scale), one container.
