"""Alembic entry point with per-module version locations (one branch label per module).

Usage:
  python -m smartserve_api.migrate upgrade heads
  python -m smartserve_api.migrate revision --autogenerate -m "add x" --head menu@head
"""

from __future__ import annotations

import sys
from pathlib import Path

from alembic.config import CommandLine, Config

ROOT = Path(__file__).resolve().parents[3]


def version_locations() -> list[str]:
    locs = [str(ROOT / "packages/shared_kernel/migrations/versions")]
    locs += sorted(str(p) for p in ROOT.glob("modules/*/migrations/versions") if p.is_dir())
    return locs


def alembic_config(database_url: str | None = None) -> Config:
    cfg = Config()
    cfg.set_main_option("script_location", str(ROOT / "apps/api/migrations"))
    cfg.set_main_option("version_locations", " ".join(version_locations()))
    cfg.set_main_option("path_separator", "space")
    if database_url:
        cfg.attributes["database_url"] = database_url
    return cfg


def main(argv: list[str] | None = None) -> None:
    cli = CommandLine(prog="smartserve-migrate")
    options = cli.parser.parse_args(argv if argv is not None else sys.argv[1:])
    if not hasattr(options, "cmd"):
        cli.parser.error("too few arguments")
    cli.run_cmd(alembic_config(), options)


if __name__ == "__main__":
    main()
