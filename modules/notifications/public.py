"""Public interface of the notifications module."""

from __future__ import annotations

from shared_kernel.registry import ModuleRegistry


def register(registry: ModuleRegistry) -> None:
    from modules.notifications.api.routes import router
    from modules.notifications.application.consumers import subscribe

    registry.add_router(router)
    subscribe(registry)
