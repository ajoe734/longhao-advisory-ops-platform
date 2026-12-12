"""UC-19 authorization inputs and synthetic rules separated from company policy."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Protocol

from longhao_platform.types import Principal

MANAGED_ROLES = frozenset({"analyst", "analyst_signer", "analyst_reviewer", "delivery_operator", "sales"})
HR_MAKERS = frozenset({"hr_operator"})
CHECKERS = frozenset({"hr_supervisor", "compliance_supervisor"})
COMPLIANCE = frozenset({"compliance_reviewer", "compliance_supervisor"})
STAFF_READERS = HR_MAKERS | CHECKERS | COMPLIANCE
SIGNING_ROLE = "analyst_signer"
PURPOSE = "analyst_report"
CLASSIFICATION = "research_confidential"
POLICY_VERSION = "ux4-people-synthetic-v1"

# The synthetic mode uses explicit, approved dates on each record. Company
# policies for review cadence, training, declarations and delegability are TBD.
POLICY = {
    "status": "TBD",
    "mode": "synthetic",
    "version": POLICY_VERSION,
    "pending_company_decisions": [
        "資格與訓練有效期", "定期職權複核週期", "個人交易申報週期",
        "利益衝突政策與代理範圍",
    ],
}


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def wire(value: datetime | None) -> str | None:
    return value.isoformat().replace("+00:00", "Z") if value else None


@dataclass(frozen=True)
class StaffIdentity:
    principal: Principal
    name: str


@dataclass(frozen=True)
class ResearchWork:
    version_id: str
    title: str
    instruments: tuple[str, ...]
    status: str
    expires_at: datetime


class ResearchQueue(Protocol):
    def list_for_tenant(self, tenant: str) -> list[ResearchWork]: ...


@dataclass
class Change:
    id: str
    tenant: str
    staff_id: str
    maker_id: str
    kind: str
    effective_at: datetime
    details: dict[str, Any]
    reason: str
    evidence_id: str
    proposed_at: datetime
    state: str = "requested"
    revision: int = 1
    checker_id: str | None = None
    decided_at: datetime | None = None
    decision_reason: str | None = None

    def project(self) -> dict[str, Any]:
        return {
            "id": self.id, "staff_id": self.staff_id, "kind": self.kind,
            "revision": self.revision, "state": self.state, "maker_id": self.maker_id,
            "checker_id": self.checker_id, "effective_at": wire(self.effective_at),
            "proposed_at": wire(self.proposed_at), "decided_at": wire(self.decided_at),
            "details": self.details, "reason": self.reason, "evidence_id": self.evidence_id,
            "decision_reason": self.decision_reason, "policy_version": POLICY_VERSION,
        }


@dataclass
class StaffState:
    employment: str = "active"
    roles: set[str] = field(default_factory=set)
    credentials: dict[str, datetime] = field(default_factory=dict)
    qualification_managed: bool = False
    training: dict[str, datetime] = field(default_factory=dict)
    reviewed_until: datetime | None = None
    grants: dict[str, Change] = field(default_factory=dict)
    delegations: dict[str, Change] = field(default_factory=dict)


@dataclass
class WorkAssignment:
    assignee: str | None = None
    revision: int = 1
    recusals: set[str] = field(default_factory=set)
    history: list[dict[str, Any]] = field(default_factory=list)
