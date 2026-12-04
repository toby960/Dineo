"""Event consumers of the payments module.

Release 1: payments consumes no events. Bill state is read on demand through
`billing.public.get_payable_bill`; billing consumes our payment.* events.
"""

from __future__ import annotations

from shared_kernel.registry import ModuleRegistry


def subscribe(registry: ModuleRegistry) -> None:
    """Kept so `public.register` has a stable shape; nothing to subscribe yet."""
    return None
