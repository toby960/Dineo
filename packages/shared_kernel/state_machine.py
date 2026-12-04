"""Tiny explicit state-machine helper for lifecycle invariants."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from enum import StrEnum

from shared_kernel.errors import InvalidStateTransition


class StateMachine[S: StrEnum]:
    def __init__(self, name: str, transitions: Mapping[S, Iterable[S]]) -> None:
        self.name = name
        self._transitions: dict[S, frozenset[S]] = {k: frozenset(v) for k, v in transitions.items()}

    def can(self, current: S, target: S) -> bool:
        return target in self._transitions.get(current, frozenset())

    def check(self, current: S, target: S) -> None:
        if not self.can(current, target):
            raise InvalidStateTransition(
                f"{self.name}: cannot transition from {current} to {target}",
                details=[{"from": str(current), "to": str(target)}],
            )

    def allowed_from(self, current: S) -> frozenset[S]:
        return self._transitions.get(current, frozenset())
