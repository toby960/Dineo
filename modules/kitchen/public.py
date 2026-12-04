"""Public interface of the kitchen module."""

from __future__ import annotations

from shared_kernel.registry import ModuleRegistry


def register(registry: ModuleRegistry) -> None:
    from modules.kitchen.api.routes import router
    from modules.kitchen.application.consumers import subscribe

    registry.add_router(router)
    subscribe(registry)
