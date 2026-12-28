"""UC-21-E local proposals. All reads are side-effect-free, from authorized projections.

No command accepts customer IDs, verification, retention decisions, attachments or
provider outcomes from the caller. No port here can send, amend or destroy data.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Literal, Protocol
from uuid import UUID

from longhao_platform.types import Principal


@dataclass(frozen=True)
class ScopeItem:
    """One versioned data class in the verified request, with its owner's decision.

    allowed concerns this use/action, independently of the retention obligation.
    basis_id names evidence in the owner's store, never the contents of a hold.
    An empty inventory proves no copies. None means it is not yet known.
    """

    category: Literal["contact", "profile", "consent", "contract", "advice", "financial", "restricted"]
    purpose: Literal["service", "marketing", "evidence"]
    version_id: UUID
    allowed: bool | None
    retention: Literal["clear", "retain", "hold", "unknown"]
    policy_version: str | None
    basis_id: UUID | None
    copy_ids: tuple[UUID, ...] | None


@dataclass(frozen=True)
class SyntheticExpiredContract(ScopeItem):
    """Only the synthetic retention schedule can issue this preview evidence."""
    expires_at: datetime


@dataclass(frozen=True)
class Original:
    """Tenant-local immutable origin plus current, independently attested facts.

    request_id is the canonical original across channels. The source resolves
    identity, scope, active secure channel for that subject, and the exact safe
    response package hash (including reasons and attachments). A correction
    additionally requires a digest of the proposed change, separate from the reply.
    Restricted sources supply an opaque 'restricted' gate, never investigation data.
    """

    tenant_id: UUID
    request_id: UUID
    subject_id: UUID
    origin: Literal["legendflow", "service_case"]
    received_at: datetime
    kind: Literal["access", "correct", "stop_use", "delete"]
    verified_subject_id: UUID | None
    identity_evidence: UUID | None
    scope_evidence: UUID | None
    scope: tuple[ScopeItem, ...]
    channel_id: UUID | None
    reply_sha256: str | None
    correction_sha256: str | None = None


@dataclass(frozen=True)
class Receipt:
    """Authenticated observation of one committed operation, never an instruction."""

    tenant_id: UUID
    request_id: UUID
    operation_id: UUID
    status: Literal["unknown", "pending", "confirmed", "failed", "sent", "delivered", "returned"]
    evidence_id: UUID | None
    observed_at: datetime
    new_version_id: UUID | None = None


class PrivacyAccess(Protocol):
    def allowed(self, actor: Principal, request_id: UUID, action: str) -> bool:
        """Current employment, duty and object/subject scope for this action and tenant."""
        ...


class PrivacyOriginals(Protocol):
    def requests(self, tenant_id: UUID) -> tuple[UUID, ...]:
        """Every canonical request, including those not yet received."""
        ...

    def read(self, tenant_id: UUID, request_id: UUID) -> Original | None:
        """Resolve from a consistent local snapshot, including policy and hold gates."""
        ...


class PrivacyReceipts(Protocol):
    def lookup(self, tenant_id: UUID, request_id: UUID, operation_id: UUID) -> Receipt | None:
        """Read the original's verified observation. None/timeout means unknown.

        An operation ID binds exactly one approved version, item and copy or
        secure reply. Network reconciliation belongs outside the transaction.
        """
        ...
