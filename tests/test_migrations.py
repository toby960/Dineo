"""Migrations apply from an empty database and match the ORM models (no drift).

The drift check is only as good as what it can see, so this file also proves it is sound:
negative controls plant real drift and assert the check reports it, and every table in a
migrated database must belong to a known module prefix (anything else would be invisible
to the prefix-based filter below).
"""

from __future__ import annotations

from typing import Any

import pytest
from alembic.autogenerate import compare_metadata
from alembic.runtime.migration import MigrationContext
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.engine import Connection

from shared_kernel.db import Base
from smartserve_api.modules import ALL_MODULES, ENABLED_MODULES, import_all_models

pytestmark = pytest.mark.integration


def schema_diff(conn: Connection, modules: list[str]) -> list[Any]:
    """Alembic autogenerate diff between the live schema and the models of `modules`."""
    import_all_models(modules)
    prefixes = {"platform", *modules}

    def include_name(name: str | None, type_: str, _parent: object) -> bool:
        if type_ == "table" and name is not None:
            return name.split("_", 1)[0] in prefixes
        return True

    def include_object(obj: object, name: str | None, type_: str, *_: object) -> bool:
        # ignore models of disabled modules that happen to be imported in this process
        table = obj if type_ == "table" else getattr(obj, "table", None)
        tname = getattr(table, "name", None) or name or ""
        return tname.split("_", 1)[0] in prefixes

    ctx = MigrationContext.configure(
        conn,
        opts={
            "compare_type": True,
            "compare_server_default": True,
            "include_name": include_name,
            "include_object": include_object,
        },
    )
    return list(compare_metadata(ctx, Base.metadata))


def test_migrated_schema_matches_models(database_url: str) -> None:
    engine = create_engine(database_url)
    with engine.connect() as conn:
        diff = schema_diff(conn, ENABLED_MODULES)
    engine.dispose()
    assert diff == [], f"Schema drift between migrations and models: {diff}"


def test_every_table_has_a_known_module_prefix(database_url: str) -> None:
    """The drift filter silently ignores tables whose prefix is not a module name."""
    engine = create_engine(database_url)
    tables = set(inspect(engine).get_table_names()) - {"alembic_version"}
    engine.dispose()
    allowed = {"platform", *ALL_MODULES}
    stray = sorted(t for t in tables if t.split("_", 1)[0] not in allowed)
    assert stray == [], f"tables outside any module namespace (invisible to drift check): {stray}"


@pytest.mark.parametrize(
    ("ddl", "expect"),
    [
        ("ALTER TABLE menu_items ADD COLUMN qa_extra integer", "remove_column"),
        ("ALTER TABLE menu_items DROP COLUMN description", "add_column"),
        ("ALTER TABLE menu_items ALTER COLUMN name TYPE text", "modify_type"),
        ("ALTER TABLE menu_items ALTER COLUMN name DROP NOT NULL", "modify_nullable"),
        ("DROP INDEX ix_menu_items_location_id", "add_index"),
        ("CREATE INDEX ix_qa_extra ON menu_items (name)", "remove_index"),
        ("ALTER TABLE menu_items ALTER COLUMN name SET DEFAULT 'x'", "modify_default"),
        ("CREATE TABLE menu_qa_orphan (id integer primary key)", "remove_table"),
    ],
)
def test_drift_check_detects_planted_drift(database_url: str, ddl: str, expect: str) -> None:
    """Negative control: each planted change must be reported (run in a rolled-back tx)."""
    if "menu" not in ENABLED_MODULES:
        pytest.skip("menu module disabled")
    engine = create_engine(database_url)
    with engine.connect() as conn:
        trans = conn.begin()
        try:
            conn.execute(text(ddl))
            diff = schema_diff(conn, ENABLED_MODULES)
        finally:
            trans.rollback()
    engine.dispose()
    flat = [d for entry in diff for d in (entry if isinstance(entry, list) else [entry])]
    kinds = {d[0] for d in flat}
    assert expect in kinds, f"drift check missed {ddl!r}: {diff}"


def test_every_module_migration_dir_is_a_branch() -> None:
    from alembic.script import ScriptDirectory

    from smartserve_api.migrate import alembic_config

    script = ScriptDirectory.from_config(alembic_config())
    labels = {lbl for rev in script.walk_revisions() for lbl in (rev.branch_labels or ())}
    for m in ENABLED_MODULES:
        assert m in labels, f"module {m} has no migration branch labelled '{m}'"


@pytest.mark.parametrize(
    ("argv", "unsafe"),
    [
        (["downgrade", "menu@menu_0001"], False),
        (["downgrade", "menu@base"], False),
        (["downgrade", "--sql", "menu@base"], False),
        (["upgrade", "heads"], False),
        (["downgrade", "base"], True),
        (["downgrade", "-1"], True),
        (["downgrade", "menu@-1"], True),
        (["downgrade", "menu_0001-1"], True),
        (["downgrade", "menu_0001"], True),
        (["downgrade"], True),
    ],
)
def test_migrate_cli_refuses_downgrades_that_can_drop_every_module(argv: list[str], unsafe: bool) -> None:
    from smartserve_api.migrate import unsafe_downgrade_target

    assert (unsafe_downgrade_target(argv) is not None) is unsafe


def test_migrate_cli_exits_before_touching_the_database() -> None:
    from smartserve_api.migrate import main

    with pytest.raises(SystemExit, match="Refusing"):
        main(["downgrade", "-1"])
