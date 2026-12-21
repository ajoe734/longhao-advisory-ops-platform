"""Explicit, read-only injection seam for the authoritative M14 cost statement.

``ModuleFacts`` no longer reaches into a module's internal service registry by
a magic string. It depends on a ``CostStatementPort`` instead, injected at
construction time. The production M14 provider and its host wiring are not
part of this contract yet (see `README.md`): until that lands, every caller
that does not inject an explicit port falls back to
``SyntheticWorldCostStatementPort``, the one place still allowed to read the
dev/test-only ``SyntheticWorld`` service registry.

A port only fetches; it may return a statement for the wrong tenant, period,
version or one stamped after the query's ``as_of``. `matches` is the single
gate `ModuleFacts` applies to every port's result -- including the synthetic
default -- so the tenant/period/cutoff/version isolation rule holds
regardless of which source supplied the candidate. A port that raises is
treated the same as one that returns ``None``: the cost and contribution stay
unknown, never completed from a different source.
"""
from __future__ import annotations

from typing import Any, Callable, Protocol

from .domain import CostStatement, Period


class CostStatementPort(Protocol):
    """Read-only fetch of the period-scoped cost statement for one tenant.

    Implementations only fetch the candidate as stored; they are not
    responsible for the tenant/period/cutoff/version match -- `matches`
    enforces that centrally. Raising is treated as "no statement available".
    """

    def read(self, tenant: str, period: Period) -> CostStatement | None: ...


def matches(statement: CostStatement | None, tenant: str, period: Period) -> bool:
    """The canonical completeness/isolation gate, applied to every port's result."""
    return (isinstance(statement, CostStatement) and statement.tenant == tenant
            and (statement.start, statement.end) == (period.start, period.end)
            and bool(statement.version) and statement.recorded_at <= period.as_of)


class SyntheticWorldCostStatementPort:
    """Dev/test-only default: fetches from the SyntheticWorld M14 service registry.

    This is the sole remaining caller of ``world.modules["M14"].services``
    for the cost statement. A real provider must be injected explicitly
    through ``ModuleFacts(..., cost_statement_source=...)`` instead of
    relying on this default, which stays bound to the synthetic fixtures.
    """

    def __init__(self, world: Callable[[], Any]):
        self._world = world

    def read(self, tenant: str, period: Period) -> CostStatement | None:
        world = self._world()
        if world is None or world.tenant_id != tenant or "M14" not in world.modules:
            return None
        return world.modules["M14"].services.get("analytics_cost_statement")
