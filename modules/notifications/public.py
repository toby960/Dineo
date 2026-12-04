"""Public interface of the notifications module."""

from __future__ import annotations

from shared_kernel.registry import ModuleRegistry


def register(registry: ModuleRegistry) -> None:
    from modules.notifications.api.routes import customer_router, router
    from modules.notifications.application.consumers import subscribe

    registry.add_router(router)
    # tables must be registered before notifications (it is a dependency); otherwise the
    # customer route fails closed (401) instead of importing a disabled module.
    registry.add_router(customer_router(tables_enabled="tables" in registry.modules))
    subscribe(registry)
