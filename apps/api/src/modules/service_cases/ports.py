from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Protocol

from .domain import ConflictError, DependencyUnavailableError, ServiceCase, new_id
from .fulfillment import FulfillmentRef


@dataclass(frozen=True)
class LaborRate:
    source_id: str
    version: int
    actor_id: str
    valid_from: datetime
    valid_until: datetime
    per_minute: Decimal | None
    approved: bool


@dataclass(frozen=True)
class AllocationWeight:
    fulfillment_id: str
    version: int
    weight: int


@dataclass(frozen=True)
class ActivityCost:
    """One consolidated expense, excluding M13 labor, and its entire allocation basis."""
    activity_id: str
    source_id: str
    version: int
    policy_version: str
    amount: Decimal | None
    weights: tuple[AllocationWeight, ...]
    share_labor: bool
    approved: bool
    # Kept beside the settled amount so the difference stays visible.
    budget: Decimal | None = None
    estimate: Decimal | None = None


@dataclass(frozen=True)
class FinanceCosts:
    """One tenant, currency and finance revision for exactly the requested work."""
    tenant_id: str
    version: int
    targets: tuple[FulfillmentRef, ...]
    currency: str
    rates: tuple[LaborRate, ...]
    activities: tuple[ActivityCost, ...]
    complete: bool


class FinanceCostPort(Protocol):
    is_fake: bool

    def lookup(self, tenant_id: str, targets: tuple[FulfillmentRef, ...]) -> FinanceCosts | None: ...


@dataclass(frozen=True)
class WorkSession:
    """One measured call or meeting. Time spent with a page open is never a source."""
    source_id: str
    actor_id: str
    occurred_at: datetime
    minutes: int


class WorkTimePort(Protocol):
    is_fake: bool

    def sessions(self, tenant_id: str, case_id: str) -> tuple[WorkSession, ...]: ...


class FakeWorkTimes:
    is_fake = True

    def __init__(self) -> None:
        self._sessions: dict[tuple[str, str], dict[str, WorkSession]] = {}

    def register(self, tenant_id: str, case_id: str, session: WorkSession) -> None:
        self._sessions.setdefault((tenant_id, case_id), {})[session.source_id] = session

    def sessions(self, tenant_id: str, case_id: str) -> tuple[WorkSession, ...]:
        return tuple(self._sessions.get((tenant_id, case_id), {}).values())


@dataclass(frozen=True)
class PublicationFact:
    id: str
    report_version_id: str
    state: str
    valid_until: datetime
    published_at: datetime | None = None
    title: str | None = None
    withdrawal_reason: str | None = None
    replacement_publication_id: str | None = None
    review_case_id: str | None = None


@dataclass(frozen=True)
class OwnedFact:
    """The owning module's current word on a contract, payment, refund or delivery."""
    id: str
    customer_id: str
    state: str
    ended_at: datetime | None = None


class CaseSourcePort(Protocol):
    """Reads the original records a case refers to. It never changes them.

    An unreachable owner raises OSError, so the case shows it as unavailable instead of absent.
    """

    is_fake: bool

    def publication(self, tenant_id: str, publication_id: str, at: datetime) -> PublicationFact | None: ...

    def contract(self, tenant_id: str, contract_id: str) -> OwnedFact | None: ...

    def payment(self, tenant_id: str, payment_id: str) -> OwnedFact | None: ...

    def case_refund(self, tenant_id: str, case_id: str) -> OwnedFact | None: ...

    def delivery(
        self, tenant_id: str, customer_id: str, *, delivery_id: str | None = None, publication_id: str | None = None,
    ) -> OwnedFact | None: ...


class ObjectAssetPort(Protocol):
    is_fake: bool

    def exists(self, tenant_id: str, asset_id: str) -> bool: ...

    def store(self, tenant_id: str, content: str) -> str: ...


class KnowledgeBasePort(Protocol):
    is_fake: bool

    def approved(self, tenant_id: str, knowledge_version: str, source_ref: str) -> bool: ...


class ChannelBindingPort(Protocol):
    is_fake: bool

    def verified(self, tenant_id: str, customer_id: str, channel_binding_id: str, channel: str) -> bool: ...


class SuppressionRequestPort(Protocol):
    is_fake: bool

    def request(self, tenant_id: str, customer_id: str, scope: str, reason_code: str) -> str: ...


class IntegrationKeyPort(Protocol):
    """Resolves the shared secret bound to an inbound X-Integration-Key-Id.

    Used to verify the X-Webhook-Signature HMAC on receive_service_response_receipt;
    never stores or returns the secret in any API response.
    """

    is_fake: bool

    def secret(self, tenant_id: str, key_id: str) -> bytes | None: ...


class FakeObjectAssetStore:
    """Synthetic object asset registry. No production evidence is accepted."""

    is_fake = True

    def __init__(self) -> None:
        self._assets: dict[tuple[str, str], str] = {}

    def add(self, tenant_id: str, asset_id: str, content: str = "") -> None:
        self._assets[(tenant_id, asset_id)] = content

    def exists(self, tenant_id: str, asset_id: str) -> bool:
        return (tenant_id, asset_id) in self._assets

    def store(self, tenant_id: str, content: str) -> str:
        asset_id = new_id()
        self._assets[(tenant_id, asset_id)] = content
        return asset_id

    def read(self, tenant_id: str, asset_id: str) -> str | None:
        return self._assets.get((tenant_id, asset_id))


class FakeKnowledgeBase:
    is_fake = True

    def __init__(self) -> None:
        self._approved: set[tuple[str, str, str]] = set()

    def approve(self, tenant_id: str, knowledge_version: str, source_ref: str) -> None:
        self._approved.add((tenant_id, knowledge_version, source_ref))

    def approved(self, tenant_id: str, knowledge_version: str, source_ref: str) -> bool:
        return (tenant_id, knowledge_version, source_ref) in self._approved


class FakeChannelBindings:
    is_fake = True

    def __init__(self) -> None:
        self._bindings: dict[tuple[str, str], tuple[str, str]] = {}

    def add(self, tenant_id: str, binding_id: str, customer_id: str, channel: str) -> None:
        self._bindings[(tenant_id, binding_id)] = (customer_id, channel)

    def verified(self, tenant_id: str, customer_id: str, channel_binding_id: str, channel: str) -> bool:
        return self._bindings.get((tenant_id, channel_binding_id)) == (customer_id, channel)


@dataclass
class SuppressionRequestRecord:
    tenant_id: str
    customer_id: str
    scope: str
    reason_code: str
    suppression_id: str


class FakeSuppressionRequests:
    """Local stand-in for the M10 suppression intake; marked NOT_CONNECTED upstream."""

    is_fake = True

    def __init__(self) -> None:
        self.requests: list[SuppressionRequestRecord] = []

    def request(self, tenant_id: str, customer_id: str, scope: str, reason_code: str) -> str:
        suppression_id = new_id()
        self.requests.append(SuppressionRequestRecord(tenant_id, customer_id, scope, reason_code, suppression_id))
        return suppression_id


@dataclass(frozen=True)
class RefundOutcome:
    status: str | None
    # The originating service obligation, customer, contract and original payment.
    owner: tuple[str, str, str, str] | None


class RefundOutcomePort(Protocol):
    """A single read of ownership and settlement, never a finance command."""

    is_fake: bool

    def lookup(self, tenant_id: str, refund_id: str) -> RefundOutcome | None: ...


def verified_refund(port: RefundOutcomePort | None, case: ServiceCase, refund_id: str) -> str:
    """Used for event projection, explicit resolution and rechecking historical links."""
    if case.linked_refund_id and case.linked_refund_id != refund_id:
        raise ConflictError("cannot replace the original refund", code="refund_already_linked")
    if port is None:
        raise DependencyUnavailableError("refund outcome confirmation is unavailable")
    try:
        result = port.lookup(case.tenant_id, refund_id)
    except OSError as exc:
        raise DependencyUnavailableError("refund lookup unavailable") from exc
    if not result or result.status not in ("confirmed", "accounting_adjusted", "closed", "rejected"):
        raise ConflictError("refund outcome is not yet confirmed", code="refund_outcome_pending")
    expected = (case.id, case.customer_id, case.contract_id, case.payment_id)
    if not all(expected) or result.owner != expected:
        raise ConflictError("refund ownership is missing or inconsistent", code="refund_ownership_mismatch")
    return result.status


class FakeRefundOutcomes:
    is_fake = True

    def __init__(self) -> None:
        self._statuses: dict[tuple[str, str], str] = {}
        self._owners: dict[tuple[str, str], tuple[str, str, str, str]] = {}

    def set_status(self, tenant_id: str, refund_id: str, status: str) -> None:
        self._statuses[(tenant_id, refund_id)] = status

    def link(self, tenant_id: str, refund_id: str, customer_id: str, contract_id: str,
             payment_id: str, *, case_id: str) -> None:
        self._owners[(tenant_id, refund_id)] = (case_id, customer_id, contract_id, payment_id)

    def lookup(self, tenant_id: str, refund_id: str) -> RefundOutcome:
        key = (tenant_id, refund_id)
        return RefundOutcome(self._statuses.get(key), self._owners.get(key))


class FakeIntegrationKeys:
    is_fake = True

    def __init__(self) -> None:
        self._secrets: dict[tuple[str, str], bytes] = {}

    def add(self, tenant_id: str, key_id: str, secret: bytes) -> None:
        self._secrets[(tenant_id, key_id)] = secret

    def secret(self, tenant_id: str, key_id: str) -> bytes | None:
        return self._secrets.get((tenant_id, key_id))


class TechnicalResultPort(Protocol):
    """Result of one originating case or technical handoff, scoped to its tenant."""
    is_fake: bool

    def status(self, tenant_id: str, case_id: str, obligation_id: str) -> str | None: ...


class FakeTechnicalResults:
    is_fake = True

    def __init__(self) -> None:
        self._results: dict[tuple[str, str, str], str] = {}

    def set_result(self, tenant_id: str, case_id: str, obligation_id: str, status: str) -> None:
        self._results[tenant_id, case_id, obligation_id] = status

    def status(self, tenant_id: str, case_id: str, obligation_id: str) -> str | None:
        return self._results.get((tenant_id, case_id, obligation_id))


class ContactEvidencePort(Protocol):
    """Independently attested contact or explicit decision for an immutable interaction."""
    is_fake: bool

    def result(self, tenant_id: str, case_id: str, interaction_id: str, asset_id: str) -> str | None: ...


class FakeContactEvidence:
    is_fake = True

    def __init__(self) -> None:
        self._records: dict[tuple[str, str, str, str], str] = {}

    def attest(self, tenant_id: str, case_id: str, interaction_id: str, asset_id: str, result: str) -> None:
        self._records[tenant_id, case_id, interaction_id, asset_id] = result

    def result(self, tenant_id: str, case_id: str, interaction_id: str, asset_id: str) -> str | None:
        return self._records.get((tenant_id, case_id, interaction_id, asset_id))
