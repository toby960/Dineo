"""Backup/restore scripts (scripts/backup_db.sh, scripts/restore_db.sh) round-trip a database.

Needs either the dev container (SMARTSERVE_PG_CONTAINER, default smartserve-pg) or local
client tools at least as new as the server; skipped otherwise.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import uuid
from pathlib import Path

import pytest
from alembic import command
from sqlalchemy import create_engine
from sqlalchemy.engine import make_url
from sqlalchemy.orm import sessionmaker

from shared_kernel.events import Actor, emit
from smartserve_api.migrate import ROOT, alembic_config

from .catalog import diff, row_counts, snapshot
from .conftest import ADMIN_URL, drop_scratch_db, scratch_db

pytestmark = pytest.mark.integration

CONTAINER = os.environ.get("SMARTSERVE_PG_CONTAINER", "smartserve-pg")


def _env() -> dict[str, str]:
    url = make_url(ADMIN_URL)
    env = {**os.environ, "PGUSER": url.username or "", "PGPASSWORD": url.password or ""}
    if shutil.which("docker"):
        probe = subprocess.run(  # noqa: S603
            ["docker", "inspect", "-f", "{{.State.Running}}", CONTAINER],  # noqa: S607 - fixed args
            capture_output=True,
            text=True,
            check=False,
        )
        if probe.stdout.strip() == "true":
            env["SMARTSERVE_PG_CONTAINER"] = CONTAINER
            return env
    env.update(PGHOST=url.host or "localhost", PGPORT=str(url.port or 5432))
    env.pop("SMARTSERVE_PG_CONTAINER", None)
    return env


def _run(*args: str, env: dict[str, str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(  # noqa: S603 - repository scripts
        [str(ROOT / "scripts" / args[0]), *args[1:]],
        env=env,
        stdin=subprocess.DEVNULL,  # docker exec -i would otherwise wait on the caller's stdin
        capture_output=True,
        text=True,
        timeout=300,
        check=False,
    )


def test_backup_then_restore_reproduces_schema_and_data(tmp_path: Path) -> None:
    env = _env()
    with scratch_db("smartserve_qa_bk") as url:
        command.upgrade(alembic_config(url), "heads")
        engine = create_engine(url)
        with sessionmaker(bind=engine)() as s:
            for _ in range(250):
                emit(
                    s,
                    "qa.backup.v1",
                    tenant_id=uuid.uuid4(),
                    location_id=None,
                    aggregate_id=uuid.uuid4(),
                    payload={"note": "naïve ✓ 'quoted'"},
                    actor=Actor.system(),
                )
            s.commit()
        with engine.connect() as c:
            source_snap, source_counts = snapshot(c), row_counts(c)
        engine.dispose()

        dump = tmp_path / "qa.dump"
        source_db = str(make_url(url).database)
        backup = _run("backup_db.sh", "-d", source_db, "-o", str(dump), env=env)
        if backup.returncode == 3:
            pytest.skip(backup.stderr.strip())
        assert backup.returncode == 0, backup.stderr
        assert dump.stat().st_size > 0 and Path(f"{dump}.manifest").exists()

        target = f"smartserve_qa_restored_{uuid.uuid4().hex[:8]}"
        target_url = make_url(url).set(database=target).render_as_string(hide_password=False)
        try:
            restore = _run("restore_db.sh", "-f", str(dump), "-d", target, "--verify", env=env)
            assert restore.returncode == 0, restore.stderr
            assert "verify ok" in restore.stdout
            engine = create_engine(target_url)
            with engine.connect() as c:
                assert diff(source_snap, snapshot(c)) == {}
                assert row_counts(c) == source_counts
            engine.dispose()
            # never overwrite an existing database by accident
            again = _run("restore_db.sh", "-f", str(dump), "-d", target, env=env)
            assert again.returncode == 5
            # a corrupted archive is rejected before anything is touched
            dump.write_bytes(dump.read_bytes()[:-10] + b"0123456789")
            bad = _run("restore_db.sh", "-f", str(dump), "-d", target, "--force", "--verify", env=env)
            assert bad.returncode == 4
        finally:
            drop_scratch_db(target_url)
