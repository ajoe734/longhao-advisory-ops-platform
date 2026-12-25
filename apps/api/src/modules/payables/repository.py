"""The transactional storage contract behind ``Payables.execute``/``read``.

``longhao_platform.store.InMemoryAtomicStore`` already satisfies this shape
structurally; it is the default when no durable store is injected.
``PostgresRepository`` is the durable, cross-process adapter that composition
wires in instead, without any second command path or dual write.
"""
from __future__ import annotations

from contextlib import AbstractContextManager, nullcontext
from copy import deepcopy
from typing import Protocol
from uuid import UUID

from longhao_platform.store import Handler
from longhao_platform.types import AggregateRecord, Command, CommandResult, Principal


class PayablesRepository(Protocol):
    """Shape required by ``CommandBus.execute`` and ``Payables.read``/``execute``."""

    def execute(self, command: Command, principal: Principal, *, producer: str, handler: Handler) -> CommandResult:
        """Idempotent, atomic command application. A raised error leaves no partial commit."""
        ...

    def record_denial(self, command: Command, principal: Principal, code: str) -> None:
        """Record a denial that must survive rollback of the command it blocked."""
        ...

    def aggregate(self, tenant_id: UUID, aggregate_type: str, aggregate_id: UUID) -> AggregateRecord | None:
        """Return the current committed revision, or ``None`` when it does not exist."""
        ...


def rows(store: PayablesRepository, tenant_id: UUID, kind: str) -> list[AggregateRecord]:
    """Every current record of one kind in one tenant, oldest first.

    The platform's in-process store has no listing call, so its rows are copied under the lock its
    own commands use. A durable repository answers for itself.
    """
    listed = getattr(store, "rows", None)
    if listed is not None:
        return listed(tenant_id, kind)
    with store._lock:
        return [deepcopy(row) for (tenant, name, _), row in store._aggregates.items() if (tenant, name) == (tenant_id, kind)]


def snapshot(store: PayablesRepository, tenant_id: UUID) -> AbstractContextManager[None]:
    """One consistent view for a page that reads several records. The in-process store needs none."""
    taken = getattr(store, "snapshot", None)
    return nullcontext() if taken is None else taken(tenant_id)
