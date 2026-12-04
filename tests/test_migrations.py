"""Migrations apply from an empty database and match the ORM models (no drift)."""

from __future__ import annotations

from alembic.autogenerate import compare_metadata
from alembic.runtime.migration import MigrationContext
from sqlalchemy import create_engine

from shared_kernel.db import Base
from smartserve_api.modules import ENABLED_MODULES, import_all_models


def test_migrated_schema_matches_models(database_url: str) -> None:
    import_all_models(ENABLED_MODULES)
    engine = create_engine(database_url)
    with engine.connect() as conn:
        prefixes = {"platform", *ENABLED_MODULES}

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
            opts={"compare_type": True, "include_name": include_name, "include_object": include_object},
        )
        diff = compare_metadata(ctx, Base.metadata)
    engine.dispose()
    assert diff == [], f"Schema drift between migrations and models: {diff}"


def test_every_module_migration_dir_is_a_branch() -> None:
    from alembic.script import ScriptDirectory

    from smartserve_api.migrate import alembic_config

    script = ScriptDirectory.from_config(alembic_config())
    labels = {lbl for rev in script.walk_revisions() for lbl in (rev.branch_labels or ())}
    for m in ENABLED_MODULES:
        assert m in labels, f"module {m} has no migration branch labelled '{m}'"
