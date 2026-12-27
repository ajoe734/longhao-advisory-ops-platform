"""Background workers for G21 reference reconciliation and G7/G8 freshness checks."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Callable
from uuid import UUID, uuid4

from longhao_platform.types import Command, PlatformError, Principal

from modules.member_portfolio.ports import SUPERVISOR
from modules.member_portfolio.service import (
    AGGREGATE,
    RECONCILE_REFERENCE,
    MemberPortfolioService,
)


class MemberReferenceReconcileWorker:
    """Queries ONLY the original pending external reference request (G21).

    Never issues a second creation request; safe to re-run after restarts.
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
        # Discover candidate workspaces from outbox events instead of scanning eligibility contracts,
        # so withdrawal ticks never touch service eligibility or Profile reads.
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
    """Detects expired or conflicting sources and notifies downstream listeners (G7/G8).

    Idempotent and read-only on member workspaces; never re-sends old advice.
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
        for contract in self.service.eligibility.contracts(self.tenant_id):
            version, state = self.service._read(self.tenant_id, contract.contract_id)
            profile = self.service.eligibility.profile_version(self.tenant_id, contract.customer_id)
            status = self.service._status(contract, state, profile)
            key = (self.tenant_id, contract.contract_id)
            if status in {"source_stale", "source_conflict", "authorization_required", "service_inactive"}:
                marker = (status, version)
                if self._reported.get(key) != marker:
                    self._reported[key] = marker
                    if self._on_restricted is not None:
                        self._on_restricted(self.tenant_id, contract.contract_id, status)
                    notified += 1
            elif status == "active":
                self._reported.pop(key, None)
        return notified
