"""Explicit, read-only injection seam for the authoritative M14 cost statement.

``ModuleFacts`` no longer reaches into a module's internal service registry by
a magic string. It depends on a ``CostStatementPort`` instead, injected at
construction time. There is no implicit default: a caller that does not
inject a port keeps the cost statement -- and everything derived from it --
unknown. ``SyntheticWorldCostStatementPort`` is the one place still allowed
to read the dev/test-only ``SyntheticWorld`` service registry, and it is only
ever used where a caller explicitly constructs and injects it
(``ModuleFacts(..., cost_statement_source=SyntheticWorldCostStatementPort(world))``).
The production M14 provider and its host wiring are not part of this
contract yet (see `README.md`).

A port only fetches; it may return a statement for the wrong tenant, period,
version or one stamped after the query's ``as_of``. `matches` is the single
gate `ModuleFacts` applies to every port's result -- including the synthetic
adapter -- so the tenant/period/cutoff/version isolation rule holds
regardless of which source supplied the candidate. A port that raises is
treated the same as one that returns ``None``: the cost and contribution stay
unknown, never completed from a different source.
"""
from __future__ import annotations

from typing import Any, Callable, Protocol

from .domain import CostStatement, Period

# `AnalyticsSource.version` (api/openapi.yaml) is the strictest schema field
# this version ever flows into -- `records()` stamps it onto every sample's
# Evidence, and the top-level `source_version` fields allow up to 1000. A
# version within this bound never fails response validation at any of the
# three read entry points (summary, drill-down, economics), regardless of
# which one carried it.
MAX_VERSION_LENGTH = 160


class CostStatementPort(Protocol):
    """Read-only fetch of the period-scoped cost statement for one tenant.

    Implementations only fetch the candidate as stored; they are not
    responsible for the tenant/period/cutoff/version match -- `matches`
    enforces that centrally. Raising is treated as "no statement available".
    """

    def read(self, tenant: str, period: Period) -> CostStatement | None: ...


def matches(statement: CostStatement | None, tenant: str, period: Period) -> bool:
    """The canonical completeness/isolation gate, applied to every port's result.

    Rejects a non-`CostStatement`, the wrong tenant or period bounds, a
    blank/whitespace-only or non-string version, a version longer than the
    strictest field it is ever rendered into (`MAX_VERSION_LENGTH`), and a
    `recorded_at` later than the query's `as_of`. A `recorded_at` that
    cannot be compared to `as_of` (for example a naive datetime next to an
    aware one) is rejected rather than left to raise past this gate.
    """
    if (not isinstance(statement, CostStatement) or statement.tenant != tenant
            or (statement.start, statement.end) != (period.start, period.end)
            or not isinstance(statement.version, str) or not statement.version.strip()
            or len(statement.version) > MAX_VERSION_LENGTH):
        return False
    try:
        return statement.recorded_at <= period.as_of
    except TypeError:
        return False


class SyntheticWorldCostStatementPort:
    """Dev/test-only adapter: fetches from the SyntheticWorld M14 service registry.

    This is the sole remaining caller of ``world.modules["M14"].services``
    for the cost statement. It is never used implicitly -- a caller must
    construct and inject it explicitly through
    ``ModuleFacts(..., cost_statement_source=...)``. A real provider must be
    injected the same way instead of relying on this adapter, which stays
    bound to the synthetic fixtures.
    """

    def __init__(self, world: Callable[[], Any]):
        self._world = world

    def read(self, tenant: str, period: Period) -> CostStatement | None:
        world = self._world()
        if world is None or world.tenant_id != tenant or "M14" not in world.modules:
            return None
        return world.modules["M14"].services.get("analytics_cost_statement")
