"""Schema review as executable rules (CLAUDE.md §4, §7.1, §7.2, §10), run on pg_catalog.

Known, triaged exceptions are listed explicitly with the finding id from the QA report;
anything new fails the build.
"""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Connection

from smartserve_api.modules import ENABLED_MODULES

pytestmark = pytest.mark.integration

# Tables that are legitimately not tenant-owned.
NOT_TENANT_OWNED = {
    "identity_tenants": "the tenant root itself",
    "platform_inbox": "technical dedup record keyed by event_id (event carries tenant)",
    "platform_delivery_failures": "technical retry record keyed by event_id",
    "platform_idempotency_keys": "scope string embeds tenant id (see run_idempotent callers)",
    "payments_fake_refunds": "sandbox provider simulator state, not tenant data (DB-S4)",
}
# tenant_id columns allowed to be NULL.
NULLABLE_TENANT_ID = {
    "payments_webhook_events": "provider event that could not be matched to a payment yet",
}
# FK columns allowed without a covering index (DB-S1: recommend an index).
UNINDEXED_FK_KNOWN = {("identity_memberships", "location_id")}

DEDUP_COLUMN_NAMES = {"dedup_key", "idempotency_key", "provider_event_id", "qr_token"}


@pytest.fixture(scope="module")
def conn(database_url: str) -> Iterator[Connection]:
    engine = create_engine(database_url)
    with engine.connect() as c:
        yield c
    engine.dispose()


def _module_tables(conn: Connection) -> list[str]:
    prefixes = {"platform", *ENABLED_MODULES}
    rows = conn.execute(text("select tablename from pg_tables where schemaname='public'"))
    return sorted(r[0] for r in rows if r[0].split("_", 1)[0] in prefixes)


def _columns(conn: Connection) -> list[tuple[str, str, str, str]]:
    return [
        (r[0], r[1], r[2], r[3])
        for r in conn.execute(
            text(
                "select table_name, column_name, data_type, is_nullable from information_schema.columns "
                "where table_schema='public' and table_name <> 'alembic_version'"
            )
        )
    ]


def _index_leading_columns(conn: Connection) -> dict[str, list[list[str]]]:
    """table -> list of index column lists (in index order), PK and unique included."""
    rows = conn.execute(
        text(
            """
            select t.relname, array_agg(a.attname order by k.ord)
            from pg_index i
            join pg_class t on t.oid = i.indrelid
            join pg_namespace n on n.oid = t.relnamespace and n.nspname = 'public'
            cross join lateral unnest(i.indkey::int2[]) with ordinality k(attnum, ord)
            join pg_attribute a on a.attrelid = t.oid and a.attnum = k.attnum
            group by t.relname, i.indexrelid
            """
        )
    )
    out: dict[str, list[list[str]]] = {}
    for table, cols in rows:
        out.setdefault(table, []).append(list(cols))
    return out


def test_every_table_has_a_primary_key(conn: Connection) -> None:
    missing = conn.execute(
        text(
            """
            select c.relname from pg_class c join pg_namespace n on n.oid=c.relnamespace
            where n.nspname='public' and c.relkind='r'
              and not exists (select 1 from pg_constraint p where p.conrelid=c.oid and p.contype='p')
            """
        )
    ).all()
    assert [r[0] for r in missing] == []


def test_tenant_owned_tables_have_non_null_tenant_id(conn: Connection) -> None:
    cols = _columns(conn)
    tables = _module_tables(conn)
    with_tenant = {t for t, c, *_ in cols if c == "tenant_id"}
    missing = sorted(set(tables) - with_tenant - NOT_TENANT_OWNED.keys())
    assert missing == [], f"tables without tenant_id: {missing}"
    nullable = sorted(
        t for t, c, _, n in cols if c == "tenant_id" and n == "YES" and t not in NULLABLE_TENANT_ID
    )
    assert nullable == [], f"nullable tenant_id: {nullable}"


def test_tenant_owned_tables_have_tenant_leading_index(conn: Connection) -> None:
    idx = _index_leading_columns(conn)
    cols = _columns(conn)
    with_tenant = sorted({t for t, c, *_ in cols if c == "tenant_id"} & set(_module_tables(conn)))
    missing = [t for t in with_tenant if not any(ix[0] == "tenant_id" for ix in idx.get(t, []))]
    assert missing == [], f"tenant-owned tables without an index led by tenant_id: {missing}"


def test_foreign_keys_are_indexed_and_never_cross_modules(conn: Connection) -> None:
    rows = conn.execute(
        text(
            """
            select c.conrelid::regclass::text, c.confrelid::regclass::text,
                   array_agg(a.attname order by k.ord)
            from pg_constraint c
            cross join lateral unnest(c.conkey) with ordinality k(attnum, ord)
            join pg_attribute a on a.attrelid = c.conrelid and a.attnum = k.attnum
            where c.contype = 'f'
            group by c.oid, 1, 2
            """
        )
    ).all()
    idx = _index_leading_columns(conn)
    cross, unindexed = [], []
    for table, ref, cols in rows:
        if table.split("_", 1)[0] != ref.split("_", 1)[0]:
            cross.append((table, ref))
        cols = list(cols)
        covered = any(ix[: len(cols)] == cols for ix in idx.get(table, []))
        if not covered and (table, ",".join(cols)) not in UNINDEXED_FK_KNOWN:
            unindexed.append((table, cols))
    assert cross == [], f"cross-module foreign keys: {cross}"
    assert unindexed == [], f"foreign keys without a leading index: {unindexed}"


def test_money_is_integer_minor_units(conn: Connection) -> None:
    bad = [
        (t, c, ty)
        for t, c, ty, _ in _columns(conn)
        if (c.endswith("_minor") and ty != "bigint")
        or ty in {"real", "double precision", "money"}
        or (ty == "numeric" and "percent" not in c)
    ]
    assert bad == [], f"money must be bigint minor units; floats forbidden: {bad}"


def test_timestamps_are_timezone_aware(conn: Connection) -> None:
    bad = [
        (t, c, ty)
        for t, c, ty, _ in _columns(conn)
        if ty in {"timestamp without time zone", "time without time zone"}
        or (ty == "date" and c != "business_date")
    ]
    assert bad == [], f"store instants as timestamptz (dates only for local business_date): {bad}"


def test_dedup_and_idempotency_keys_are_unique(conn: Connection) -> None:
    """Any dedup/idempotency column must be covered by a unique index (alone or with scope)."""
    uniques = conn.execute(
        text(
            """
            select t.relname, array_agg(a.attname)
            from pg_index i join pg_class t on t.oid = i.indrelid
            join pg_namespace n on n.oid = t.relnamespace and n.nspname = 'public'
            cross join lateral unnest(i.indkey::int2[]) k(attnum)
            join pg_attribute a on a.attrelid = t.oid and a.attnum = k.attnum
            where i.indisunique and i.indpred is null
            group by t.relname, i.indexrelid
            """
        )
    ).all()
    covered = {(t, c) for t, cols in uniques for c in cols}
    needed = [(t, c) for t, c, *_ in _columns(conn) if c in DEDUP_COLUMN_NAMES]
    missing = [x for x in needed if x not in covered]
    assert missing == [], f"dedup/idempotency columns without a unique index: {missing}"
    for table, cols in [
        ("platform_outbox", ["event_id"]),
        ("platform_idempotency_keys", ["scope", "key"]),
        ("payments_webhook_events", ["provider", "provider_event_id"]),
        ("payments_payments", ["provider", "provider_reference"]),
    ]:
        if table.split("_", 1)[0] in {"platform", *ENABLED_MODULES}:
            assert any(t == table and sorted(c) == sorted(cols) for t, c in uniques), (table, cols)
