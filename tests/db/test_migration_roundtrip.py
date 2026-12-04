"""Migration lifecycle: from empty, re-run, full and per-revision downgrade, subsets.

Each test uses a private scratch database (tests/db/conftest.py).
"""

from __future__ import annotations

import ast
import os
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from alembic.runtime.migration import MigrationContext
from alembic.script import Script, ScriptDirectory
from sqlalchemy import create_engine, text

from shared_kernel.db import Base
from smartserve_api.migrate import ROOT, alembic_config, version_locations
from smartserve_api.modules import ALL_MODULES, import_all_models

from .catalog import diff, snapshot, user_tables
from .conftest import scratch_db

pytestmark = pytest.mark.integration


def _heads(url: str) -> set[str]:
    engine = create_engine(url)
    with engine.connect() as c:
        heads = set(MigrationContext.configure(c).get_current_heads())
    engine.dispose()
    return heads


def _snap(url: str) -> dict:
    engine = create_engine(url)
    with engine.connect() as c:
        snap = snapshot(c)
    engine.dispose()
    return snap


def _script() -> ScriptDirectory:
    return ScriptDirectory.from_config(alembic_config())


def _branch_of(script: ScriptDirectory, rev: Script) -> str:
    cur: Script | None = rev
    while cur is not None:
        if cur.branch_labels:
            return sorted(cur.branch_labels)[0]
        down = cur.down_revision
        assert isinstance(down, str | None), f"merge revisions are not expected: {cur.revision}"
        cur = script.get_revision(down) if down else None
    raise AssertionError(f"revision {rev.revision} has no labelled branch root")


def test_upgrade_from_empty_and_rerun_is_noop(empty_db: str, alembic_cfg: Config) -> None:
    assert user_tables_of(empty_db) == []
    command.upgrade(alembic_cfg, "heads")
    expected_heads = set(_script().get_heads())
    assert _heads(empty_db) == expected_heads
    first = _snap(empty_db)
    command.upgrade(alembic_cfg, "heads")  # second run must be a no-op
    assert _heads(empty_db) == expected_heads
    assert diff(first, _snap(empty_db)) == {}


def test_full_downgrade_to_base_then_upgrade_restores_identical_schema(
    empty_db: str, alembic_cfg: Config
) -> None:
    command.upgrade(alembic_cfg, "heads")
    before = _snap(empty_db)
    command.downgrade(alembic_cfg, "base")
    assert _heads(empty_db) == set()
    leftovers = _snap(empty_db)
    assert user_tables_of(empty_db) == ["alembic_version"], "downgrade left tables behind"
    assert leftovers["types"] == [] and leftovers["sequences"] == [], leftovers
    command.upgrade(alembic_cfg, "heads")
    assert diff(before, _snap(empty_db)) == {}


def test_every_revision_downgrades_alone_and_reapplies(empty_db: str, alembic_cfg: Config) -> None:
    """Each revision's downgrade works, touches only its own branch, and upgrade restores it."""
    script = _script()
    command.upgrade(alembic_cfg, "heads")
    full = _snap(empty_db)
    all_heads = _heads(empty_db)
    for rev in script.walk_revisions():
        branch = _branch_of(script, rev)
        target = f"{branch}@{rev.down_revision}" if rev.down_revision else f"{branch}@base"
        # bring the branch to exactly this revision first (later revisions on top are undone)
        command.upgrade(alembic_cfg, "heads")
        command.downgrade(alembic_cfg, f"{branch}@{rev.revision}")
        before = _snap(empty_db)
        heads_before = _heads(empty_db)
        command.downgrade(alembic_cfg, target)
        after_down = _snap(empty_db)
        others = heads_before - {rev.revision}
        assert others <= _heads(empty_db), f"downgrading {rev.revision} touched other branches"
        changed = diff(before, after_down)
        assert changed, f"downgrade of {rev.revision} changed nothing (stub downgrade?)"
        foreign = [
            item
            for section in changed.values()
            for side in section.values()
            for item in side
            if isinstance(item, tuple) and str(item[0]).split("_", 1)[0] != branch
        ]
        assert foreign == [], f"downgrade of {rev.revision} changed other modules' objects: {foreign}"
        command.upgrade(alembic_cfg, f"{branch}@{rev.revision}")
        assert diff(before, _snap(empty_db)) == {}, f"re-upgrade of {rev.revision} is not identical"
    command.upgrade(alembic_cfg, "heads")
    assert _heads(empty_db) == all_heads
    assert diff(full, _snap(empty_db)) == {}


def test_migrations_match_models_exactly_at_catalog_level() -> None:
    """Stronger drift check: pg_catalog of `upgrade heads` == pg_catalog of create_all(models).

    Catches what alembic autogenerate cannot: CHECK constraints, partial-index predicates,
    FK ON DELETE actions, NULLS NOT DISTINCT, server defaults.
    """
    import_all_models(ALL_MODULES)
    with scratch_db() as migrated, scratch_db() as created:
        command.upgrade(alembic_config(migrated), "heads")
        engine = create_engine(created)
        Base.metadata.create_all(engine)
        engine.dispose()
        delta = diff(_snap(migrated), _snap(created))
    assert delta == {}, "migrations (left) differ from models (right):\n" + "\n".join(
        f"{k}: {v}" for k, v in delta.items()
    )


def _migration_files() -> list[Path]:
    return sorted(p for loc in version_locations() for p in Path(loc).glob("*.py"))


@pytest.mark.parametrize("path", _migration_files(), ids=lambda p: p.stem)
def test_downgrade_is_implemented(path: Path) -> None:
    tree = ast.parse(path.read_text())
    funcs = {n.name: n for n in tree.body if isinstance(n, ast.FunctionDef)}
    assert "upgrade" in funcs and "downgrade" in funcs, f"{path.name} lacks upgrade/downgrade"
    body = [
        n
        for n in funcs["downgrade"].body
        if not (isinstance(n, ast.Expr) and isinstance(n.value, ast.Constant))  # docstring
        and not isinstance(n, ast.Pass)
    ]
    assert body, f"{path.name}: downgrade() is a stub"
    raises = [n for n in body if isinstance(n, ast.Raise)]
    assert not raises, f"{path.name}: downgrade() raises (irreversible migration needs an ADR)"


def test_no_module_migration_depends_on_another_module() -> None:
    """Branches are independent (ADR-0004): no depends_on / cross-branch down_revision."""
    script = _script()
    for rev in script.walk_revisions():
        assert not rev.dependencies, f"{rev.revision} declares depends_on={rev.dependencies}"
        if rev.down_revision:
            parent = script.get_revision(str(rev.down_revision))
            assert parent is not None
            assert _branch_of(script, parent) == _branch_of(script, rev)


SUBSET_SCRIPT = textwrap.dedent(
    """
    import json, sys
    from alembic import command
    from fastapi.testclient import TestClient
    from sqlalchemy import create_engine, inspect
    from smartserve_api.migrate import alembic_config
    from smartserve_api.modules import ENABLED_MODULES
    from tests.test_migrations import schema_diff

    url = sys.argv[1]
    cfg = alembic_config(url)
    for branch in ["platform", *ENABLED_MODULES]:
        command.upgrade(cfg, f"{branch}@head")
    command.upgrade(cfg, "platform@head")  # re-run is a no-op
    engine = create_engine(url)
    with engine.connect() as conn:
        drift = schema_diff(conn, ENABLED_MODULES)
    tables = sorted(inspect(engine).get_table_names())
    engine.dispose()
    from shared_kernel.db import configure_engine
    configure_engine(url)
    from smartserve_api.main import create_app
    with TestClient(create_app()) as c:
        ready = c.get("/api/health/ready")
    print(json.dumps({"enabled": ENABLED_MODULES, "drift": [str(d) for d in drift],
                      "tables": tables, "ready": ready.status_code, "body": ready.json()}))
    """
)


@pytest.mark.parametrize("subset", ["menu,tables", "kitchen", "ordering,billing,payments"])
def test_migrating_a_subset_of_modules(subset: str) -> None:
    import json

    with scratch_db() as url:
        env = {
            **os.environ,
            "SMARTSERVE_MODULES": subset,
            "SMARTSERVE_DATABASE_URL": url,
            "PYTHONPATH": os.pathsep.join(
                str(ROOT / p) for p in [".", "packages", "apps/api", "apps/worker"]
            ),
        }
        out = subprocess.run(  # noqa: S603 - fixed interpreter and script
            [sys.executable, "-c", SUBSET_SCRIPT, url],
            env=env,
            cwd=ROOT,
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )
        assert out.returncode == 0, out.stderr[-3000:]
        result = json.loads(out.stdout.strip().splitlines()[-1])
    enabled = result["enabled"]
    assert enabled[:2] == ["identity", "restaurants"] or {"identity", "restaurants"} <= set(enabled)
    assert result["drift"] == []
    prefixes = {t.split("_", 1)[0] for t in result["tables"] if t != "alembic_version"}
    assert prefixes == {"platform", *enabled}, f"unexpected module tables migrated: {prefixes}"
    assert result["ready"] == 200 and result["body"]["modules"] == enabled


def user_tables_of(url: str) -> list[str]:
    engine = create_engine(url)
    with engine.connect() as c:
        tables = user_tables(c)
        c.execute(text("select 1"))
    engine.dispose()
    return tables
