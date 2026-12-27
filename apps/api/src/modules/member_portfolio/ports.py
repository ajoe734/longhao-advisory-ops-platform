"""Read contracts between Member Portfolio, contract eligibility and decision intake."""
from dataclasses import dataclass
from datetime import datetime
from typing import Callable, Literal, Protocol
from uuid import UUID

ADVISOR = "member_portfolio_advisor"
SUPERVISOR = "member_portfolio_supervisor"
CONTRACT_OPERATOR = "contract_operator"
CONTRACT_SUPERVISOR = "contract_supervisor"


@dataclass(frozen=True)
class MemberPortfolioPolicy:
    """Configurable draft policy parameters for UC-09 / UC-10.

    Business thresholds, freshness windows, commercial-use policies, and return
    calculation methods remain unapproved (`TBD`) until signed off by named
    governance owners. Commercial workspace consent is mandatory and never
    configurable off.
    """

    policy_status: Literal["TBD", "approved"] = "TBD"
    version: str = "synthetic-member-portfolio-v1"
    freshness_window_seconds: int | None = None
    return_method: str = "period_return_dietz_v1"
    return_policy_approved: bool = False
    administrative_closure: bool = False  # TBD, synthetic host opt-in only
    commercial_analysis_roles: frozenset[str] = frozenset({SUPERVISOR, ADVISOR})
    conflict_resolution_roles: frozenset[str] = frozenset({SUPERVISOR})


@dataclass(frozen=True)
class MemberService:
    contract_id: UUID
    customer_id: UUID
    entitlement_id: UUID | None
    entitlement_version: int | None
    valid_until: datetime | None


class MemberEligibilityPort(Protocol):
    def contracts(self, tenant_id: UUID) -> tuple[MemberService, ...]: ...
    def contract(self, tenant_id: UUID, contract_id: UUID) -> MemberService | None: ...
    def owned_contract_ids(self, tenant_id: UUID, customer_id: UUID) -> tuple[UUID, ...]: ...
    def profile_version(self, tenant_id: UUID, customer_id: UUID) -> int | None: ...
    def customer_for(self, tenant_id: UUID, member_id: UUID) -> UUID | None: ...
    def advisor_is_authorized(self, tenant_id: UUID, actor_id: UUID) -> bool: ...


@dataclass(frozen=True)
class MemberSourceSnapshot:
    id: UUID
    tenant_id: UUID
    customer_id: UUID
    profile_version: int
    agent_ref: str
    source_ref: str
    source_kind: str
    observed_at: datetime
    received_at: datetime
    valid_until: datetime
    evidence_sha256: str
    investment_condition_ref: str
    holdings_digest: str | None = None


@dataclass(frozen=True)
class MemberPortfolioBinding:
    tenant_id: UUID
    member_portfolio_ref: UUID
    contract_id: UUID
    member_id: UUID
    customer_id: UUID
    agent_ref: str
    authorization_id: UUID
    authorization_record_id: UUID
    authorization_version: int
    profile_version: int
    entitlement_id: UUID
    entitlement_version: int
    entitlement_valid_until: datetime
    source_snapshot_id: UUID
    source_as_of: datetime
    source_valid_until: datetime
    bound_at: datetime


class MemberPortfolioBindingPort(Protocol):
    """UX4-DECISION reads the current authority using only tenant and reference."""

    def lookup_binding(self, tenant_id: UUID, member_portfolio_ref: UUID) -> MemberPortfolioBinding | None: ...


@dataclass(frozen=True)
class MemberPortfolioBindingReader:
    """The M02 composition exports only the lookup capability to consumers."""

    _lookup: Callable[[UUID, UUID], MemberPortfolioBinding | None]

    def lookup_binding(self, tenant_id: UUID, member_portfolio_ref: UUID) -> MemberPortfolioBinding | None:
        return self._lookup(tenant_id, member_portfolio_ref)


@dataclass(frozen=True)
class MemberDecisionReference:
    id: UUID
    tenant_id: UUID
    member_portfolio_ref: UUID
    customer_id: UUID
    agent_ref: str
    authorization_id: UUID
    profile_version: int
    source_snapshot_id: UUID
    decision_at: datetime
    research_kind: str | None = None
    report_version_id: UUID | None = None
    publication_id: UUID | None = None
    published_at: datetime | None = None
    recipient_customer_id: UUID | None = None


class MemberInputPort(Protocol):
    """Verified read-side references. No holding or trade writes belong here."""

    def source(self, tenant_id: UUID, source_id: UUID) -> MemberSourceSnapshot | None: ...
    def decisions(self, tenant_id: UUID, member_portfolio_ref: UUID) -> tuple[MemberDecisionReference, ...]: ...


@dataclass(frozen=True)
class ExternalReferenceReceipt:
    """Receipt from an external dedicated-member reference provider (G21)."""

    request_id: UUID
    tenant_id: UUID
    contract_id: UUID
    customer_id: UUID
    status: Literal["created", "pending", "not_found", "mismatch"]
    agent_ref: str | None = None
    provider_ref: str | None = None
    observed_at: datetime | None = None


class ExternalReferencePort(Protocol):
    """Create or query the original dedicated member reference request.

    A lost receipt raises ``OSError``. Callers must query ``query_reference``
    with the original ``request_id`` rather than issuing a second creation.
    """

    def create_reference(
        self, tenant_id: UUID, contract_id: UUID, customer_id: UUID, request_id: UUID,
    ) -> ExternalReferenceReceipt: ...

    def query_reference(
        self, tenant_id: UUID, contract_id: UUID, customer_id: UUID, request_id: UUID,
    ) -> ExternalReferenceReceipt: ...


@dataclass(frozen=True)
class DeliveryStageSnapshot:
    """Read-only M09 delivery receipt stages for a member decision (G13)."""

    delivery_id: str
    state: str
    accepted_at: str | None
    delivered_at: str | None
    read_at: str | None
    version: int | None = None


class DeliveryStagePort(Protocol):
    def stage_for(
        self, tenant_id: UUID, publication_id: UUID, customer_id: UUID,
    ) -> DeliveryStageSnapshot | None: ...


@dataclass(frozen=True)
class BenchmarkReference:
    """Read-only model or pool comparison metadata; never substitutes for member returns (G17)."""

    kind: Literal["model", "pool"]
    reference_id: str
    label: str
    period_start: str | None
    period_end: str | None
    return_bps: int | None
    policy_status: Literal["TBD"] = "TBD"


class BenchmarkReferencePort(Protocol):
    def references_for(
        self, target: "ExecutionTarget", period_start: datetime | None, period_end: datetime | None,
    ) -> tuple[BenchmarkReference | None, BenchmarkReference | None]: ...


ExecutionPurpose = Literal["service", "internal_business_analysis"]


@dataclass(frozen=True)
class ExecutionTarget:
    """Both references must be independently resolved by the source adapter."""

    binding: MemberPortfolioBinding
    decision: MemberDecisionReference


@dataclass(frozen=True)
class ExecutionAccess:
    """Existing purpose and reader authority, pinned to the current source head."""

    id: UUID
    target: ExecutionTarget
    reader_id: UUID
    purpose: ExecutionPurpose
    valid_from: datetime
    valid_until: datetime
    revoked_at: datetime | None
    source_id: UUID
    head_version: int
    head_sha256: str


@dataclass(frozen=True)
class MemberFill:
    id: UUID
    executed_at: datetime


@dataclass(frozen=True)
class PeriodFacts:
    """One reconciled account period. Missing or incomplete totals must be None."""

    start: datetime | None
    end: datetime | None
    complete: bool
    currency: str
    opening_minor: int | None
    closing_before_costs_minor: int | None
    net_external_flow_minor: int | None
    costs_minor: int | None
    historical_costs_complete: bool


@dataclass(frozen=True)
class ExecutionRevision:
    """Full statement including original fills and cumulative cancellation references."""

    target: ExecutionTarget
    source_id: UUID
    source_kind: str
    version: int
    evidence_sha256: str
    observed_at: datetime
    fills: tuple[MemberFill, ...]
    cancelled_fill_ids: tuple[UUID, ...]
    period: PeriodFacts | None
    previous_sha256: str | None = None
    correction_reason: str | None = None


class ExecutionEvidencePort(Protocol):
    """Read only. Verify source provenance, evidence and authority upstream.

    No permission or no data returns None or (). An unavailable adapter raises
    OSError. Never build an attestation by copying the caller's target.
    """

    def access(self, target: ExecutionTarget, reader_id: UUID, purpose: ExecutionPurpose) -> ExecutionAccess | None: ...
    def revisions(self, access: ExecutionAccess) -> tuple[ExecutionRevision, ...]: ...
