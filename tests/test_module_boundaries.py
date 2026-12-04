"""CLAUDE.md §4: modules may import other modules ONLY through `modules.<name>.public`.

shared_kernel and contracts must never import modules (no business logic in shared).
"""

from __future__ import annotations

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _imports(path: Path) -> list[str]:
    tree = ast.parse(path.read_text(), filename=str(path))
    out: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            out += [a.name for a in node.names]
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            if node.module.startswith("modules.") and node.module.count(".") == 1:
                # `from modules.x import public` -> modules.x.public
                out += [f"{node.module}.{a.name}" for a in node.names]
            elif node.module == "modules":
                out += [f"modules.{a.name}" for a in node.names]
            else:
                out.append(node.module)
    return out


def test_modules_only_import_other_modules_public_interface() -> None:
    violations: list[str] = []
    for module_dir in sorted(p for p in (ROOT / "modules").iterdir() if p.is_dir()):
        own = module_dir.name
        for py in module_dir.rglob("*.py"):
            for name in _imports(py):
                parts = name.split(".")
                if parts[0] != "modules" or len(parts) < 2 or parts[1] == own:
                    continue
                if len(parts) == 2 or parts[2] != "public":
                    violations.append(f"{py.relative_to(ROOT)} imports {name}")
    assert not violations, "Module boundary violations:\n" + "\n".join(violations)


def test_shared_packages_do_not_import_modules() -> None:
    violations = []
    for pkg in ("packages/shared_kernel", "packages/contracts"):
        for py in (ROOT / pkg).rglob("*.py"):
            for name in _imports(py):
                if name.split(".")[0] in {"modules", "smartserve_api"}:
                    violations.append(f"{py.relative_to(ROOT)} imports {name}")
    assert not violations, "\n".join(violations)


def test_modules_own_prefixed_tables() -> None:
    """Every ORM table of module X is named X_* (data ownership is visible)."""
    from shared_kernel.db import Base
    from smartserve_api.modules import ENABLED_MODULES, import_all_models

    import_all_models(ENABLED_MODULES)
    module_dirs = {p.name for p in (ROOT / "modules").iterdir() if p.is_dir()}
    for table in Base.metadata.tables.values():
        prefix = table.name.split("_", 1)[0]
        assert prefix in module_dirs | {"platform"}, table.name
