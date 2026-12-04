"""Public interface of the payments module."""

from __future__ import annotations

from shared_kernel.registry import ModuleRegistry


def register(registry: ModuleRegistry) -> None:
    from modules.payments.api.routes import router
    from modules.payments.application.consumers import subscribe

    registry.add_router(router)
    subscribe(registry)
