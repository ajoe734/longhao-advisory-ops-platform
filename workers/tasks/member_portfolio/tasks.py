"""Background workers for G21 reference reconciliation and G7/G8 freshness checks."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Callable
from uuid import UUID, uuid4

from longhao_platform.types import Command, PlatformError, Principal

from modules.member_portfolio.ports import SUPERVISOR
from modules.member_portfolio.service import (
    AGGREGATE,
    ANALYSIS,
    RECONCILE_REFERENCE,
    MemberPortfolioService,
    parse_time,
)


class MemberReferenceReconcileWorker:
    """Queries ONLY the original pending external reference request (G21).

    Never issues a second creation request; safe to re-run after restarts and
    across concurrent workers on both in-memory and PostgreSQL stores.
    """

    def __init__(
        self,
        service: MemberPortfolioService,
        tenant_id: UUID,
        supervisor_principal: Principal,
    ) -> None:
        self.service = service
        self.tenant_id = tenant_id
        self.supervisor = supervisor_principal

    def run_once(self) -> int:
        if self.service.reference_provider is None:
            return 0
        if SUPERVISOR not in self.supervisor.roles or not self.supervisor.enabled:
            return 0
        settled = 0
        contract_ids: dict[UUID, None] = {}
        for event in self.service.runtime.store.outbox(self.tenant_id):
            if event.aggregate_type == AGGREGATE and event.event_type == "member_portfolio.changed":
                contract_ids.setdefault(event.aggregate_id, None)
        for contract_id in contract_ids:
            version, state = self.service._read(self.tenant_id, contract_id)
            pending = self.service._pending_reference(state)
            if pending is None:
                continue
            command = Command(
                RECONCILE_REFERENCE,
                AGGREGATE,
                contract_id,
                version - 1,
                f"reconcile-ref:{pending['id']}:v{version}",
                {"request_id": pending["id"]},
                uuid4(),
            )
            try:
                self.service.execute(self.supervisor, command)
                settled += 1
            except PlatformError:
                continue
        return settled


class MemberSourceFreshnessWorker:
    """Detects expired, withdrawn, or conflicting sources and notifies downstream listeners (G7/G8).

    Discovers candidate workspaces from outbox events and checks purely local
    restrictions first so withdrawal ticks never trigger service eligibility or
    Profile reads. Idempotent and read-only on member workspaces; never re-sends
    old advice.
    """

    def __init__(
        self,
        service: MemberPortfolioService,
        tenant_id: UUID,
        *,
        on_restricted: Callable[[UUID, UUID, str], None] | None = None,
    ) -> None:
        self.service = service
        self.tenant_id = tenant_id
        self._on_restricted = on_restricted
        self._reported: dict[tuple[UUID, UUID], tuple[str, int]] = {}

    def run_once(self) -> int:
        if self._on_restricted is None:
            return 0
        notified = 0
        now = datetime.now(timezone.utc)
        contract_ids: dict[UUID, None] = {}
        for event in self.service.runtime.store.outbox(self.tenant_id):
            if event.aggregate_type == AGGREGATE and event.event_type == "member_portfolio.changed":
                contract_ids.setdefault(event.aggregate_id, None)
        for contract_id in contract_ids:
            version, state = self.service._read(self.tenant_id, contract_id)
            auth = self.service._authorization(state)
            portfolio = state.get("portfolio")
            if auth is None or ANALYSIS not in (auth.get("scopes") or ()):
                status = "authorization_required"
            elif self.service._active_conflict(state) is not None:
                status = "source_conflict"
            elif portfolio is not None and (
                parse_time(portfolio["source_valid_until"]) <= now
                or self.service._freshness_exceeded(parse_time(portfolio["source_as_of"]), now)
            ):
                status = "source_stale"
            else:
                contract = self.service.eligibility.contract(self.tenant_id, contract_id)
                if contract is None:
                    continue
                profile = self.service.eligibility.profile_version(self.tenant_id, contract.customer_id)
                status = self.service._status(contract, state, profile)
            key = (self.tenant_id, contract_id)
            if status in {"source_stale", "source_conflict", "authorization_required", "service_inactive"}:
                marker = (status, version)
                if self._reported.get(key) != marker:
                    self._reported[key] = marker
                    self._on_restricted(self.tenant_id, contract_id, status)
                    notified += 1
            elif status == "active":
                self._reported.pop(key, None)
        return notified
