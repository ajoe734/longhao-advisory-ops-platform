"""UC-21-D local, read-only projections. No provider calls or dispatch authority."""
from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from typing import Literal, Protocol
from uuid import UUID

from longhao_platform.types import Principal


def _wire(value: UUID | datetime) -> str:
    if isinstance(value, UUID):
        return str(value)
    if isinstance(value, datetime) and value.utcoffset() is not None:
        return value.astimezone(timezone.utc).isoformat()
    raise TypeError("Invalid projection field")


@dataclass(frozen=True)
class Notice:
    """One original operation for one audience. Only a safe package hash crosses this port."""
    operation_id: UUID
    audience_id: UUID
    content_sha256: str
    due_at: datetime | None


@dataclass(frozen=True)
class Impact:
    """Immutable revision of all material, including the policy and proposed remediation.

    Known items and unresolved dimensions can coexist. notices=None means still
    under investigation. An empty tuple explicitly proposes no notification.
    """
    tenant_id: UUID
    incident_id: UUID
    revision: int
    origin: Literal["monitor", "staff", "vendor"]
    detected_at: datetime
    owner_id: UUID
    severity: str
    investigation_id: UUID
    systems: tuple[str, ...]
    data_classes: tuple[str, ...]
    groups: tuple[str, ...]
    unresolved: tuple[Literal["systems", "data_classes", "groups"], ...]
    policy_version: str | None
    repair_sha256: str | None
    notices: tuple[Notice, ...] | None
    synthetic: bool

    def material(self) -> dict:
        return json.loads(json.dumps(asdict(self), default=_wire))

    @property
    def digest(self) -> str:
        data = json.dumps(self.material(), sort_keys=True, separators=(",", ":"), ensure_ascii=False)
        return hashlib.sha256(data.encode()).hexdigest()


@dataclass(frozen=True)
class Evidence:
    """Attested action against the exact pre-command version, never caller assertions."""
    tenant_id: UUID
    incident_id: UUID
    action: Literal["contain", "preserve", "approve", "verify"]
    expected_version: int
    digest: str
    actor_id: UUID
    evidence_id: UUID
    observed_at: datetime
    outcome: Literal["contained", "preserved", "approved", "passed", "failed"]
    synthetic: bool
    verified: bool
    approval_id: UUID | None = None  # Mandatory for repair verification only.


@dataclass(frozen=True)
class Receipt:
    tenant_id: UUID
    incident_id: UUID
    approval_id: UUID
    digest: str
    operation_id: UUID
    audience_id: UUID
    content_sha256: str
    observed_at: datetime
    outcome: Literal["unknown", "pending", "sent", "failed", "returned", "delivered"]
    evidence_id: UUID
    synthetic: bool
    verified: bool


class IncidentAccess(Protocol):
    def allowed(self, actor: Principal, incident_id: UUID, action: str) -> bool:
        """Current native duty, employment, purpose, tenant, action and object scope."""
        ...


class IncidentEvidence(Protocol):
    def incidents(self, tenant_id: UUID) -> tuple[UUID, ...]:
        """Every known case number, including cases that have not been assessed."""
        ...

    def impact(self, tenant_id: UUID, incident_id: UUID) -> Impact | None: ...

    def evidence(self, tenant_id: UUID, incident_id: UUID, action: str, version: int) -> Evidence | None:
        """Local verified evidence, including the precise scope and authority at occurrence.

        For approve, return the original decision only while still effective.
        Superseded or withdrawn approval must return None.
        """
        ...


class IncidentReceipts(Protocol):
    def lookup(self, tenant_id: UUID, incident_id: UUID, operation_id: UUID) -> Receipt | None:
        """Read the verified original. Absence or timeout means unknown."""
        ...
