"""Synthetic Member adapters and a read-only view of M01/M02 records."""
from __future__ import annotations

from datetime import datetime, timezone
from threading import RLock
from uuid import UUID

from longhao_platform.synthetic_identities import PERSONAS
from longhao_platform.synthetic_world import SyntheticWorld

from .ports import ADVISOR, MemberDecisionReference, MemberService, MemberSourceSnapshot

SYNTHETIC_MEMBER_SERVICE_CODE = "MEMBER_PORTFOLIO"


class SyntheticMemberEligibility:
    def __init__(self, world: SyntheticWorld) -> None:
        self.world = world
        self.advisors = frozenset(persona.id for persona in PERSONAS if ADVISOR in persona.roles)

    def _read_services(self, tenant_id: UUID, contract_id: UUID | None = None) -> tuple[MemberService, ...]:
        binding = self.world.modules.get("M02")
        if binding is None:
            return ()
        now = datetime.now(timezone.utc)
        tenant = str(tenant_id)

        def project(state):
            rows = []
            contract_services = {
                row.contract_id for (owner, _), row in state.contract_services.items()
                if owner == tenant and row.service_code == SYNTHETIC_MEMBER_SERVICE_CODE
            }
            for (owner, _), contract in state.contracts.items():
                if owner != tenant or contract.id not in contract_services:
                    continue
                if contract_id is not None and contract.id != str(contract_id):
                    continue
                valid = []
                if contract.status == "effective" and contract.effective_at is not None and contract.effective_at <= now:
                    valid = [
                        entitlement for (row_tenant, _), entitlement in state.entitlements.items()
                        if row_tenant == tenant and entitlement.contract_id == contract.id
                        and entitlement.customer_id == contract.customer_id
                        and entitlement.feature_code == SYNTHETIC_MEMBER_SERVICE_CODE
                        and entitlement.status == "active"
                        and entitlement.valid_from <= now < entitlement.valid_until
                    ]
                entitlement = max(valid, key=lambda row: (row.valid_until, row.id), default=None)
                rows.append(MemberService(
                    UUID(contract.id), UUID(contract.customer_id), UUID(entitlement.id) if entitlement else None,
                    entitlement.version if entitlement else None, entitlement.valid_until if entitlement else None,
                ))
            return tuple(rows)

        return binding.repository.read(project)

    def contracts(self, tenant_id: UUID) -> tuple[MemberService, ...]:
        return self._read_services(tenant_id)

    def contract(self, tenant_id: UUID, contract_id: UUID) -> MemberService | None:
        return next(iter(self._read_services(tenant_id, contract_id)), None)

    def owned_contract_ids(self, tenant_id: UUID, customer_id: UUID) -> tuple[UUID, ...]:
        """Read only M02 contract ownership. Service permissions are irrelevant to withdrawal."""
        binding = self.world.modules.get("M02")
        if binding is None or str(tenant_id) != self.world.tenant_id:
            return ()
        return binding.repository.read(lambda state: tuple(
            UUID(contract.id) for (tenant, _), contract in state.contracts.items()
            if tenant == str(tenant_id) and contract.customer_id == str(customer_id)
        ))

    def profile_version(self, tenant_id: UUID, customer_id: UUID) -> int | None:
        binding = self.world.modules.get("M01")
        if binding is None:
            return None
        customer = binding.repository.read(lambda state: state.customers.get((str(tenant_id), str(customer_id))))
        return customer.version if customer is not None and customer.status == "active" else None

    def customer_for(self, tenant_id: UUID, member_id: UUID) -> UUID | None:
        if str(tenant_id) != self.world.tenant_id:
            return None
        return UUID(self.world.customer_for(str(member_id)))

    def advisor_is_authorized(self, tenant_id: UUID, actor_id: UUID) -> bool:
        return str(tenant_id) == self.world.tenant_id and actor_id in self.advisors


class SyntheticMemberInputs:
    """Trusted fixture injection only. No public endpoint accepts provider assertions."""

    def __init__(self) -> None:
        self._sources: dict[tuple[UUID, UUID], MemberSourceSnapshot] = {}
        self._decisions: dict[tuple[UUID, UUID, UUID], MemberDecisionReference] = {}
        self._lock = RLock()

    def register_source(self, row: MemberSourceSnapshot) -> None:
        with self._lock:
            existing = self._sources.setdefault((row.tenant_id, row.id), row)
            if existing != row:
                raise ValueError("Conflicting immutable source snapshot")

    def register_decision(self, row: MemberDecisionReference) -> None:
        with self._lock:
            key = (row.tenant_id, row.member_portfolio_ref, row.id)
            previous = self._decisions.get(key)
            if previous is not None:
                # A published decision is immutable here once the read-side port observes it.
                if previous == row:
                    return
                if previous.publication_id is not None or (
                    previous.customer_id, previous.agent_ref, previous.authorization_id, previous.profile_version,
                    previous.source_snapshot_id, previous.decision_at,
                ) != (row.customer_id, row.agent_ref, row.authorization_id, row.profile_version, row.source_snapshot_id, row.decision_at):
                    raise ValueError("Conflicting immutable member decision")
            self._decisions[key] = row

    def source(self, tenant_id: UUID, source_id: UUID) -> MemberSourceSnapshot | None:
        with self._lock:
            return self._sources.get((tenant_id, source_id))

    def decisions(self, tenant_id: UUID, member_portfolio_ref: UUID) -> tuple[MemberDecisionReference, ...]:
        with self._lock:
            return tuple(
                row for (tenant, portfolio, _), row in self._decisions.items()
                if tenant == tenant_id and portfolio == member_portfolio_ref
            )
