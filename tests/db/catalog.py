"""Canonical pg_catalog snapshot of the public schema, for exact schema comparisons.

Uses PostgreSQL's own deparsers (format_type, pg_get_indexdef, pg_get_constraintdef,
pg_get_expr), so it sees what alembic autogenerate does not: CHECK constraints, partial
index predicates, FK actions, NULLS NOT DISTINCT, column defaults, sequences and types.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import text
from sqlalchemy.engine import Connection

_COLUMNS = """
select c.relname, a.attname, format_type(a.atttypid, a.atttypmod), a.attnotnull,
       coalesce(pg_get_expr(d.adbin, d.adrelid), '')
from pg_attribute a
join pg_class c on c.oid = a.attrelid
join pg_namespace n on n.oid = c.relnamespace
left join pg_attrdef d on d.adrelid = a.attrelid and d.adnum = a.attnum
where n.nspname = 'public' and c.relkind = 'r' and a.attnum > 0 and not a.attisdropped
"""
_INDEXES = """
select tablename, indexname, indexdef from pg_indexes where schemaname = 'public'
"""
_CONSTRAINTS = """
select c.conrelid::regclass::text, c.conname, c.contype, pg_get_constraintdef(c.oid)
from pg_constraint c join pg_namespace n on n.oid = c.connamespace
where n.nspname = 'public' and c.contype in ('p','u','f','c','x')
"""
_TYPES = """
select t.typname from pg_type t join pg_namespace n on n.oid = t.typnamespace
where n.nspname = 'public' and t.typtype in ('e','d','c') and t.typrelid = 0
"""
_SEQUENCES = "select sequencename from pg_sequences where schemaname = 'public'"


def snapshot(conn: Connection, *, exclude: frozenset[str] = frozenset({"alembic_version"})) -> dict[str, Any]:
    def keep(table: str) -> bool:
        return table not in exclude

    return {
        "columns": sorted(tuple(r) for r in conn.execute(text(_COLUMNS)) if keep(r[0])),
        "indexes": sorted(tuple(r) for r in conn.execute(text(_INDEXES)) if keep(r[0])),
        "constraints": sorted(tuple(r) for r in conn.execute(text(_CONSTRAINTS)) if keep(r[0])),
        "types": sorted(r[0] for r in conn.execute(text(_TYPES))),
        "sequences": sorted(
            r[0] for r in conn.execute(text(_SEQUENCES)) if not any(r[0].startswith(t) for t in exclude)
        ),
    }


def diff(a: dict[str, Any], b: dict[str, Any]) -> dict[str, dict[str, list[Any]]]:
    out: dict[str, dict[str, list[Any]]] = {}
    for key in a.keys() | b.keys():
        left, right = set(a.get(key, [])), set(b.get(key, []))
        if left != right:
            out[key] = {"only_left": sorted(left - right), "only_right": sorted(right - left)}
    return out


def user_tables(conn: Connection) -> list[str]:
    return [
        r[0]
        for r in conn.execute(text("select tablename from pg_tables where schemaname = 'public' order by 1"))
    ]


def row_counts(conn: Connection) -> dict[str, int]:
    # table names come from pg_tables, not user input
    return {
        t: conn.execute(text(f'select count(*) from "{t}"')).scalar_one()  # noqa: S608
        for t in user_tables(conn)
    }
