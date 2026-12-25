"""UC-21-F local proposals. All ports read verified local projections, never providers."""
from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from typing import Literal, Protocol
from uuid import UUID

from longhao_platform.types import Principal


def digest(material: dict) -> str:
    canonical = json.dumps(material, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(canonical.encode()).hexdigest()


@dataclass(frozen=True)
class VendorScope:
    """One canonical engagement per vendor/service. Version increases on changes or renewal.

    Class and access codes identify the entire data and account/key inventory to
    reconcile on exit. No actual records, credentials or payment instruments.
    """
    tenant_id: UUID
    engagement_id: UUID
    vendor_id: UUID
    service_id: UUID
    version: int
    contract_version_id: UUID
    purpose: str
    data_classes: tuple[str, ...]
    access_scope: tuple[str, ...]
    cost: str
    currency: str
    synthetic: bool
    # From the approved contract version. None means the contract source has not stated one.
    valid_until: datetime | None = None

    def material(self) -> dict:
        return {
            **asdict(self), "tenant_id": str(self.tenant_id), "engagement_id": str(self.engagement_id),
            "vendor_id": str(self.vendor_id), "service_id": str(self.service_id),
            "contract_version_id": str(self.contract_version_id),
            "data_classes": sorted(self.data_classes), "access_scope": sorted(self.access_scope),
            "valid_until": self.valid_until.astimezone(timezone.utc).isoformat() if self.valid_until else None,
        }

    @property
    def digest(self) -> str:
        return digest(self.material())


@dataclass(frozen=True)
class Terms:
    """A new immutable assessment ID is required for each change of findings."""
    tenant_id: UUID
    engagement_id: UUID
    scope_digest: str
    assessment_id: UUID
    assessor_id: UUID
    responsibility: bool | None
    service_level: bool | None
    data_use: bool | None
    exit: bool | None
    incident: bool | None


@dataclass(frozen=True)
class ExitReceipt:
    """Verified observation of one obligation on an exact approved revision."""
    tenant_id: UUID
    engagement_id: UUID
    operation_id: UUID
    digest: str
    kind: Literal["data", "access"]
    item: str
    outcome: Literal["returned", "deleted", "revoked", "failed", "unknown", "pending", "payment_stopped"]
    evidence_id: UUID | None
    observed_at: datetime


class VendorAccess(Protocol):
    def allowed(self, actor: Principal, engagement_id: UUID, action: str) -> bool:
        """Current native role, employment, tenant and object authority. No fallback."""
        ...


class VendorScopes(Protocol):
    def engagements(self, tenant_id: UUID) -> tuple[UUID, ...]:
        """Every canonical engagement, including those not yet submitted."""
        ...

    def scope(self, tenant_id: UUID, engagement_id: UUID) -> VendorScope | None: ...


class VendorAssessments(Protocol):
    def assessment(self, tenant_id: UUID, engagement_id: UUID, scope_digest: str) -> Terms | None: ...


class VendorReceipts(Protocol):
    def lookup(self, tenant_id: UUID, engagement_id: UUID, operation_id: UUID) -> ExitReceipt | None: ...
