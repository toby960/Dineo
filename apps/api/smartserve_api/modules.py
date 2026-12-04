"""Enabled modules, in registration order. Each exposes `register(registry)` in public.py."""

from __future__ import annotations

import importlib
import os

from shared_kernel.registry import ModuleRegistry

# Release 1 modules in dependency order. Override with SMARTSERVE_MODULES=a,b,c
# (used while modules are developed in parallel).
ALL_MODULES: list[str] = [
    "identity",
    "restaurants",
    "menu",
    "tables",
    "kitchen",
    "tasks",
    "ordering",
    "billing",
    "payments",
    "notifications",
    "analytics",
]


def _enabled() -> list[str]:
    raw = os.environ.get("SMARTSERVE_MODULES")
    if not raw:
        return list(ALL_MODULES)
    names = [m.strip() for m in raw.split(",") if m.strip()]
    for required in ("identity", "restaurants"):
        if required not in names:
            names.insert(0, required)
    return names


ENABLED_MODULES: list[str] = _enabled()


def build_registry(modules: list[str] | None = None) -> ModuleRegistry:
    registry = ModuleRegistry()
    for name in modules or ENABLED_MODULES:
        public = importlib.import_module(f"modules.{name}.public")
        public.register(registry)
        registry.modules.append(name)
    return registry


def import_all_models(modules: list[str] | None = None) -> None:
    """Import every module's ORM models so Base.metadata is complete."""
    import shared_kernel.audit
    import shared_kernel.dispatcher
    import shared_kernel.events
    import shared_kernel.idempotency  # noqa: F401

    for name in modules or ENABLED_MODULES:
        try:
            importlib.import_module(f"modules.{name}.infrastructure.models")
        except ModuleNotFoundError as exc:
            if exc.name != f"modules.{name}.infrastructure.models":
                raise
