from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass, field
from threading import RLock
from typing import Callable, TypeVar

from .domain import CatalogAuditEvent, CatalogIdempotencyReceipt, CatalogOutboxEvent, PortfolioCatalogRecord


@dataclass
class CatalogStore:
    records: dict[tuple[str, str], PortfolioCatalogRecord] = field(default_factory=dict)
    external_event_ids: dict[tuple[str, str], str] = field(default_factory=dict)
    external_event_hashes: dict[tuple[str, str], str] = field(default_factory=dict)
    lineage: dict[tuple[str, str], list[str]] = field(default_factory=dict)
    idempotency: dict[tuple[str, str, str, str], CatalogIdempotencyReceipt] = field(default_factory=dict)
    audit_events: list[CatalogAuditEvent] = field(default_factory=list)
    outbox: dict[tuple[str, str], CatalogOutboxEvent] = field(default_factory=dict)


T = TypeVar("T")


class CatalogRepository:
    """Copy-on-write local adapter; all command facts, audit and outbox share one commit."""

    is_fake = True

    def __init__(self) -> None:
        self._store = CatalogStore()
        self._lock = RLock()

    def atomic(self, callback: Callable[[CatalogStore], T]) -> T:
        with self._lock:
            working = deepcopy(self._store)
            result = callback(working)
            self._store = working
            return deepcopy(result)

    def read(self, callback: Callable[[CatalogStore], T]) -> T:
        with self._lock:
            return deepcopy(callback(self._store))

    def snapshot(self) -> CatalogStore:
        return self.read(lambda state: state)
