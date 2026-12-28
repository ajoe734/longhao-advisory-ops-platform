"""Synthetic Member adapters and a read-only view of M01/M02 records."""
from __future__ import annotations

from collections.abc import Callable
from datetime import datetime, timezone
from hashlib import sha256
from threading import RLock
from uuid import UUID

from longhao_platform.synthetic_identities import PERSONAS
from longhao_platform.synthetic_world import SyntheticWorld

from .ports import (
    ADVISOR,
    BenchmarkReference,
    DeliveryStageSnapshot,
    ExecutionAccess,
    ExecutionPurpose,
    ExecutionRevision,
    ExecutionTarget,
    ExternalReferenceReceipt,
    MemberDecisionReference,
    MemberService,
    MemberSourceSnapshot,
)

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
        self._withdrawn: set[tuple[UUID, UUID]] = set()
        self._authorities: dict[tuple[UUID, UUID], Callable] = {}
        self._decisions: dict[tuple[UUID, UUID, UUID], MemberDecisionReference] = {}
        self._lock = RLock()

    def register_source(self, row: MemberSourceSnapshot) -> None:
        with self._lock:
            existing = self._sources.setdefault((row.tenant_id, row.id), row)
            if existing != row:
                raise ValueError("Conflicting immutable source snapshot")

    def withdraw_publication(self, tenant: UUID, publication: UUID) -> None:
        with self._lock:
            self._withdrawn.add((tenant, publication))

    def project_decision(self, row: MemberDecisionReference, resolve: Callable) -> None:
        with self._lock:
            self.register_decision(row)
            self._authorities[row.tenant_id, row.publication_id] = resolve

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

    def latest_source(self, tenant_id: UUID, customer_id: UUID) -> MemberSourceSnapshot | None:
        """Return newest valid source snapshot metadata for this customer (G22)."""
        now = datetime.now(timezone.utc)
        with self._lock:
            candidates = [
                row for (tenant, _), row in self._sources.items()
                if tenant == tenant_id and row.customer_id == customer_id
                and row.source_kind in {"member_self_report", "authorized_member_snapshot"}
                and row.observed_at <= row.received_at <= now < row.valid_until
            ]
        if not candidates:
            return None
        return max(candidates, key=lambda row: (row.observed_at, row.received_at, str(row.id)))

    def projected_history(self, tenant_id: UUID, portfolio_ref: UUID) -> tuple[MemberDecisionReference, ...]:
        """Only immutable, previously verified M08 projections. Never a use grant."""
        with self._lock:
            return tuple(row for (tenant, ref, _), row in self._decisions.items()
                         if tenant == tenant_id and ref == portfolio_ref
                         and (tenant, row.publication_id) in self._authorities)

    def decisions(self, tenant_id: UUID, member_portfolio_ref: UUID) -> tuple[MemberDecisionReference, ...]:
        with self._lock:
            candidates = [
                (row, self._authorities.get((tenant, row.publication_id)))
                for (tenant, portfolio, _), row in self._decisions.items()
                if tenant == tenant_id and portfolio == member_portfolio_ref
                and (tenant, row.publication_id) not in self._withdrawn
            ]
        # Resolve projected M08 rows outside the input lock. Direct fixture
        # injections have no M08 owner. Never replace an immutable projection.
        return tuple(row for row, resolve in candidates
                     if resolve is None or resolve(str(tenant_id), str(row.publication_id)) == row)


class SyntheticExternalReferenceAdapter:
    """In-repo fake provider for G21 dedicated member agent reference requests.

    Supports normal creation, simulated lost-receipt recovery (provider created
    the record before raising ``OSError``), ``not_found`` retries, wrong-customer
    mismatch detection, and per-tenant uniqueness. Never used in production.
    """

    is_fake = True

    def __init__(self, *, lose_next_receipt: bool = False) -> None:
        self._lock = RLock()
        self._by_request: dict[tuple[UUID, UUID], ExternalReferenceReceipt] = {}
        self._by_customer: dict[tuple[UUID, UUID], str] = {}
        self._by_agent: dict[tuple[UUID, str], UUID] = {}
        self.lose_next_receipt = lose_next_receipt
        self.create_calls = 0
        self.query_calls = 0

    def _allocate_agent_ref(self, tenant_id: UUID, customer_id: UUID) -> str:
        existing = self._by_customer.get((tenant_id, customer_id))
        if existing is not None:
            return existing
        digest = sha256(f"{tenant_id}:{customer_id}".encode("utf-8")).hexdigest()[:12]
        agent_ref = f"synthetic-member-agent-{digest}"
        owner = self._by_agent.get((tenant_id, agent_ref))
        if owner is not None and owner != customer_id:
            agent_ref = f"synthetic-member-agent-{customer_id.hex[:12]}"
        self._by_customer[(tenant_id, customer_id)] = agent_ref
        self._by_agent[(tenant_id, agent_ref)] = customer_id
        return agent_ref

    def create_reference(
        self, tenant_id: UUID, contract_id: UUID, customer_id: UUID, request_id: UUID,
    ) -> ExternalReferenceReceipt:
        with self._lock:
            self.create_calls += 1
            key = (tenant_id, request_id)
            existing = self._by_request.get(key)
            if existing is not None:
                if existing.customer_id != customer_id or existing.contract_id != contract_id:
                    return ExternalReferenceReceipt(
                        request_id, tenant_id, contract_id, customer_id, "mismatch",
                        observed_at=datetime.now(timezone.utc),
                    )
                if self.lose_next_receipt:
                    self.lose_next_receipt = False
                    raise OSError("synthetic lost receipt after reference exists")
                return existing
            agent_ref = self._allocate_agent_ref(tenant_id, customer_id)
            receipt = ExternalReferenceReceipt(
                request_id=request_id, tenant_id=tenant_id, contract_id=contract_id, customer_id=customer_id,
                status="created", agent_ref=agent_ref, provider_ref=f"prov-{request_id.hex[:16]}",
                observed_at=datetime.now(timezone.utc),
            )
            self._by_request[key] = receipt
            if self.lose_next_receipt:
                self.lose_next_receipt = False
                raise OSError("synthetic lost receipt after remote creation")
            return receipt

    def query_reference(
        self, tenant_id: UUID, contract_id: UUID, customer_id: UUID, request_id: UUID,
    ) -> ExternalReferenceReceipt:
        with self._lock:
            self.query_calls += 1
            existing = self._by_request.get((tenant_id, request_id))
            if existing is None:
                return ExternalReferenceReceipt(
                    request_id, tenant_id, contract_id, customer_id, "not_found",
                    observed_at=datetime.now(timezone.utc),
                )
            if existing.customer_id != customer_id or existing.contract_id != contract_id:
                return ExternalReferenceReceipt(
                    request_id, tenant_id, contract_id, customer_id, "mismatch",
                    observed_at=datetime.now(timezone.utc),
                )
            return existing


class SyntheticDeliveryStageAdapter:
    """Read-only M09 delivery receipt stage adapter for S10.2 / G13."""

    is_fake = True

    def __init__(self, world: SyntheticWorld) -> None:
        self.world = world

    def stage_for(
        self, tenant_id: UUID, publication_id: UUID, customer_id: UUID,
    ) -> DeliveryStageSnapshot | None:
        binding = self.world.modules.get("M09")
        if binding is None or str(tenant_id) != self.world.tenant_id:
            return None
        tenant = str(tenant_id)
        pub_id = str(publication_id)
        cust_id = str(customer_id)

        def project(state):
            matches = [
                row for (owner, _), row in state.deliveries.items()
                if owner == tenant and row.publication_id == pub_id and row.customer_id == cust_id
            ]
            if not matches:
                return None
            row = max(matches, key=lambda item: (item.created_at, item.id))
            payload = row.to_api([])
            return DeliveryStageSnapshot(
                delivery_id=payload["id"],
                version=payload["version"],
                state=payload["state"],
                accepted_at=payload.get("accepted_at"),
                delivered_at=payload.get("delivered_at"),
                read_at=payload.get("read_at"),
            )

        return binding.repository.read(project)


class SyntheticExecutionEvidenceAdapter:
    """Explicit test/dev ExecutionEvidencePort adapter for G15 verification.

    Returns no grants/records unless explicitly registered by a test harness or
    dev fixture. Missing grants yield ``access_denied`` and no trade or return.
    Never wired in production.
    """

    is_fake = True

    def __init__(self) -> None:
        self._lock = RLock()
        self._grants: dict[tuple[UUID, UUID, UUID, ExecutionPurpose], ExecutionAccess] = {}
        self._revisions: dict[UUID, tuple[ExecutionRevision, ...]] = {}

    def register(self, grant: ExecutionAccess, revisions: tuple[ExecutionRevision, ...]) -> None:
        with self._lock:
            key = (grant.target.binding.tenant_id, grant.target.decision.id, grant.reader_id, grant.purpose)
            self._grants[key] = grant
            self._revisions[grant.source_id] = revisions

    def access(self, target: ExecutionTarget, reader_id: UUID, purpose: ExecutionPurpose) -> ExecutionAccess | None:
        with self._lock:
            key = (target.binding.tenant_id, target.decision.id, reader_id, purpose)
            grant = self._grants.get(key)
            if grant is None or grant.target != target:
                return None
            return grant

    def revisions(self, access: ExecutionAccess) -> tuple[ExecutionRevision, ...]:
        with self._lock:
            return self._revisions.get(access.source_id, ())


class SyntheticBenchmarkReferenceAdapter:
    """Explicit test/dev BenchmarkReferencePort adapter for G17 comparison metadata.

    Returns ``(None, None)`` unless explicitly registered by a test harness or
    dev fixture, so unseeded benchmarks stay unknown and never fabricate rates.
    """

    is_fake = True

    def __init__(self, world: SyntheticWorld | None = None) -> None:
        self.world = world
        self._lock = RLock()
        self._by_decision: dict[tuple[UUID, UUID], tuple[BenchmarkReference | None, BenchmarkReference | None]] = {}
        self._by_portfolio: dict[tuple[UUID, UUID], tuple[BenchmarkReference | None, BenchmarkReference | None]] = {}

    def register(
        self,
        tenant_id: UUID,
        member_portfolio_ref: UUID,
        *,
        model_reference: BenchmarkReference | None = None,
        pool_reference: BenchmarkReference | None = None,
        decision_id: UUID | None = None,
    ) -> None:
        with self._lock:
            pair = (model_reference, pool_reference)
            if decision_id is not None:
                self._by_decision[(tenant_id, decision_id)] = pair
            else:
                self._by_portfolio[(tenant_id, member_portfolio_ref)] = pair

    def references_for(
        self,
        target: ExecutionTarget,
        period_start: datetime | None,
        period_end: datetime | None,
    ) -> tuple[BenchmarkReference | None, BenchmarkReference | None]:
        tenant_id = target.binding.tenant_id
        with self._lock:
            found = self._by_decision.get((tenant_id, target.decision.id))
            if found is not None:
                return found
            return self._by_portfolio.get((tenant_id, target.binding.member_portfolio_ref), (None, None))
