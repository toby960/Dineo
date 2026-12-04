"""Module registry: how a module plugs routers and event consumers into the app."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass, field

from fastapi import APIRouter
from sqlalchemy.orm import Session

from shared_kernel.events import EventEnvelope

EventHandler = Callable[[Session, EventEnvelope], None]
PeriodicJob = Callable[[Session], None]  # runs in its own transaction; must be idempotent


@dataclass(frozen=True)
class Job:
    name: str
    interval_seconds: float
    run: PeriodicJob


@dataclass(frozen=True)
class Subscription:
    event_type: str
    consumer: str  # globally unique, e.g. "kitchen.create_ticket"
    handler: EventHandler


@dataclass
class ModuleRegistry:
    routers: list[APIRouter] = field(default_factory=list)
    subscriptions: dict[str, list[Subscription]] = field(default_factory=lambda: defaultdict(list))
    modules: list[str] = field(default_factory=list)
    jobs: list[Job] = field(default_factory=list)

    def add_job(self, name: str, interval_seconds: float, run: PeriodicJob) -> None:
        """Register a periodic background job (retries, expiry sweeps...)."""
        self.jobs.append(Job(name, interval_seconds, run))

    def add_router(self, router: APIRouter) -> None:
        self.routers.append(router)

    def subscribe(self, event_type: str, consumer: str, handler: EventHandler) -> None:
        for existing in self.subscriptions[event_type]:
            if existing.consumer == consumer:
                raise ValueError(f"duplicate consumer {consumer} for {event_type}")
        self.subscriptions[event_type].append(Subscription(event_type, consumer, handler))

    def consumers_for(self, event_type: str) -> list[Subscription]:
        return list(self.subscriptions.get(event_type, []))
