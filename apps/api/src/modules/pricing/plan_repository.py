"""UC-13-A service plan storage port. The storage behind it is not implemented yet."""
from __future__ import annotations

from collections.abc import Callable
from contextlib import AbstractContextManager
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol
from uuid import UUID

from longhao_platform.types import Command, CommandResult, PlatformError, Principal

from .plans import Plan
from .postgres_repository import AuditChain


# The database checks the same names. A command name is also its idempotency scope.
_DECISIONS = {"decide_service_plan": ("approve", "return"), "suspend_service_plan": ("suspend",),
              "resume_service_plan": ("resume",)}
PLAN_OPERATIONS = ("create_service_plan", "edit_service_plan", "revise_service_plan", "submit_service_plan",
                   *_DECISIONS)



@dataclass(frozen=True, slots=True)
class PlanChange:
    """Who changed the plan, and the decision evidence if the change was a decision."""

    aggregate_version: int
    number: int
    operation: str
    actor_id: UUID
    evidence_id: str | None
    occurred_at: datetime


class PlanReader(Protocol):
    def load(self, version: int | None = None) -> Plan | None:
        """The plan as it stood at one aggregate version, by default the latest."""
        ...

    def history(self) -> tuple[PlanChange, ...]: ...


class PlanTransaction(PlanReader, Protocol):
    """Authorize against load() first, then replay(), then save() what the Plan command returned."""

    def replay(self) -> CommandResult | None:
        """Reserve the tenant key, or return its original receipt."""
        ...

    def save(self, plan: Plan, status: str) -> CommandResult: ...


class PlanRepository(Protocol):
    def read(self, principal: Principal, plan_id: UUID) -> AbstractContextManager[PlanReader]: ...

    def write(self, principal: Principal, cmd: Command,
              apply: Callable[[PlanTransaction], CommandResult]) -> CommandResult:
        """Run the entire authorized decision again on a retry. Return only after commit."""
        ...


def _unavailable() -> PlatformError:
    return PlatformError(503, "PLAN_PERSISTENCE_UNAVAILABLE", retryable=True)


class PostgresPlanRepository:
    def __init__(self, dsn: str, *, audit_chain: AuditChain):
        if not dsn.strip() or not callable(getattr(audit_chain, "lock_prior_hash", None)):
            raise ValueError("M02 connection and transactional audit chain required")

    def read(self, principal: Principal, plan_id: UUID) -> AbstractContextManager[PlanReader]:
        raise _unavailable()

    def write(self, principal: Principal, cmd: Command,
              apply: Callable[[PlanTransaction], CommandResult]) -> CommandResult:
        raise _unavailable()
