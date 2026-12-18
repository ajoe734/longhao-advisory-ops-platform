"""Explicit finance fixtures for one synthetic M13 registration."""
from threading import RLock

from .fulfillment import FulfillmentRef
from .ports import FinanceCosts


class SyntheticFinanceCosts:
    is_fake = True

    def __init__(self, *, environment: str) -> None:
        if environment not in {"development", "test"}:
            raise RuntimeError("synthetic M13 costs require development or test")
        self._lock = RLock()
        self._offline = False
        self._fixtures: dict[tuple[str, tuple[FulfillmentRef, ...]], FinanceCosts] = {}

    def register(self, snapshot: FinanceCosts) -> None:
        """Set the current response for this exact work set. M13 owns revision history."""
        with self._lock:
            self._fixtures[snapshot.tenant_id, snapshot.targets] = snapshot

    def set_offline(self, offline: bool) -> None:
        with self._lock:
            self._offline = offline

    def lookup(self, tenant_id: str, targets: tuple[FulfillmentRef, ...]) -> FinanceCosts | None:
        with self._lock:
            if self._offline:
                raise TimeoutError("synthetic finance cost source offline")
            return self._fixtures.get((tenant_id, targets))
