"""Alembic entry point with per-module version locations (one branch label per module).

Usage:
  python -m smartserve_api.migrate upgrade heads
  python -m smartserve_api.migrate revision --autogenerate -m "add x" --head menu@head
"""

from __future__ import annotations

import re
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


# One Alembic branch per module: only `<branch>@<revision>` (incl. `<branch>@base`) is scoped to a
# single module. `base`, `-1`, `<branch>@-1` or `<rev>-1` can resolve to the global base and drop
# EVERY module's tables, so they need an explicit override.
_SAFE_DOWNGRADE = re.compile(r"^[a-z][a-z0-9_]*@\w+$")
DROP_ALL_FLAG = "--yes-drop-all"


def unsafe_downgrade_target(argv: list[str]) -> str | None:
    """Return the downgrade target if it is not branch-qualified to an absolute revision."""
    if not argv or "downgrade" not in argv:
        return None
    rest = [
        a for a in argv[argv.index("downgrade") + 1 :] if not a.startswith("-") or re.fullmatch(r"-\d+", a)
    ]
    target = rest[0] if rest else ""
    if _SAFE_DOWNGRADE.fullmatch(target) and not re.search(r"@[-+]?\d+$", target):
        return None
    return target


def main(argv: list[str] | None = None) -> None:
    args = list(argv if argv is not None else sys.argv[1:])
    override = DROP_ALL_FLAG in args
    args = [a for a in args if a != DROP_ALL_FLAG]
    target = unsafe_downgrade_target(args)
    if target is not None and not override:
        raise SystemExit(
            f"Refusing `downgrade {target}`: with one branch per module this can drop every module's "
            f"tables. Use `downgrade <module>@<revision>` (or `<module>@base`), or pass {DROP_ALL_FLAG} "
            "if you really mean to remove everything. See docs/operations/RUNBOOK.md."
        )
    cli = CommandLine(prog="smartserve-migrate")
    options = cli.parser.parse_args(args)
    if not hasattr(options, "cmd"):
        cli.parser.error("too few arguments")
    cli.run_cmd(alembic_config(), options)


if __name__ == "__main__":
    main()
