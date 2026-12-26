"""UC-19 authorization inputs and synthetic rules separated from company policy."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Protocol
from uuid import UUID

from longhao_platform.synthetic_identities import SYNTHETIC_TENANT_ID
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
REQUIRED_COURSES = {SIGNING_ROLE: frozenset({PURPOSE})}

# The synthetic mode uses explicit, approved dates on each record. Company
# policies for review cadence, training, declarations and delegability are TBD.
ACCESS_KINDS = frozenset({"grant", "delegate"})


@dataclass(frozen=True)
class AccessRule:
    """One indivisible permission. UUIDs belong to the configuring tenant."""
    role: str
    purpose: str
    classification: str
    resource: str  # Exact UUID, an M07 report version, or explicit tenant scope.
    max_seconds: int
    delegable: bool = False

    def __post_init__(self):
        if (self.role not in MANAGED_ROLES or not self.purpose.strip() or len(self.purpose) > 80
                or self.classification not in {"internal", "customer_confidential", "research_confidential", "aml_restricted"}
                or type(self.max_seconds) is not int or not 0 < self.max_seconds <= 2**31 - 1
                or not isinstance(self.delegable, bool)):
            raise ValueError("Invalid People access rule")
        if self.resource not in {"tenant", "report_version"} and str(UUID(self.resource)) != self.resource:
            raise ValueError("Expected a canonical resource UUID")
        if self.resource == "report_version" and self.role != SIGNING_ROLE:
            raise ValueError("Only signing rules can resolve M07 report versions")
        if self.role == SIGNING_ROLE and (self.purpose, self.classification) != (PURPOSE, CLASSIFICATION):
            raise ValueError("Invalid signing scope")

    def matches(self, kind: str, details: dict, duration: timedelta) -> bool:
        if (kind not in ACCESS_KINDS or "resource_id" not in details or (kind == "delegate" and not self.delegable)
                or not timedelta(0) < duration <= timedelta(seconds=self.max_seconds)
                or (details["role"], details["purpose"], details["classification"])
                != (self.role, self.purpose, self.classification)):
            return False
        resource = details["resource_id"]
        if self.resource == "report_version":
            return resource is not None  # Tenant ownership checked against M07 before commit.
        return resource == (None if self.resource == "tenant" else self.resource)


@dataclass(frozen=True)
class AccessPolicy:
    version: str
    rules: tuple[AccessRule, ...] = ()
    mutually_exclusive_roles: tuple[tuple[str, str], ...] = ()

    def __post_init__(self):
        if not self.version.strip() or len(self.version) > 80:
            raise ValueError("Expected a People policy version")
        for pair in self.mutually_exclusive_roles:
            if (len(pair) != 2 or pair[0] == pair[1]
                    or pair[0] not in MANAGED_ROLES or pair[1] not in MANAGED_ROLES):
                raise ValueError("Invalid People SoD role pair")

    def sod_conflict(self, roles: set[str] | frozenset[str]) -> tuple[str, str] | None:
        present = set(roles)
        for pair in self.mutually_exclusive_roles:
            if pair[0] in present and pair[1] in present:
                return pair
        return None

    def allows(self, kind: str, details: dict, start: datetime, end: datetime) -> bool:
        return any(rule.matches(kind, details, end - start) for rule in self.rules)

    def project(self, *, include_rules: bool = False) -> dict:
        result = {
            "status": "TBD", "mode": "synthetic", "version": self.version,
            "pending_company_decisions": [
                "職務資格對照、訓練時數與有效期", "定期職權複核週期", "個人交易申報週期",
                "利益衝突政策與代理範圍", "職務用途、資料分類、資源範圍及授權期限",
            ],
        }
        if include_rules:
            result["access_rules"] = [asdict(rule) for rule in self.rules]
        return result


UNCONFIGURED = AccessPolicy("unconfigured")
# Synthetic signing fixtures only. No other tenant or purpose is enabled.
SYNTHETIC_POLICIES = {
    str(SYNTHETIC_TENANT_ID): AccessPolicy(POLICY_VERSION, tuple(
        AccessRule(SIGNING_ROLE, PURPOSE, CLASSIFICATION, scope, 30 * 86400, delegable=True)
        for scope in ("report_version", "tenant")
    )),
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
class RecoveryAccess:
    """Current duties for investigating originals only. Never a login principal."""
    roles: frozenset[str]
    signer_resources: frozenset[str | None]  # None covers all reports owned by this signer.

    @classmethod
    def from_roles(cls, roles: frozenset[str]) -> RecoveryAccess:
        return cls(roles, frozenset({None}) if SIGNING_ROLE in roles else frozenset())

    def covers_signature(self, version_id: str) -> bool:
        return None in self.signer_resources or version_id in self.signer_resources


@dataclass(frozen=True)
class ResearchWork:
    version_id: str
    title: str
    instruments: tuple[str, ...]
    status: str
    expires_at: datetime
    report_revision: int | None = None


class ResearchQueue(Protocol):
    def list_for_tenant(self, tenant: str) -> list[ResearchWork]: ...

    def signing_work(self, principal: Principal, resource: str) -> ResearchWork | None: ...

    def credential_expiry(self, tenant: str, actor: str, credential_id: str) -> datetime | None: ...


@dataclass(frozen=True)
class SigningCheck:
    """Internal only. Never serialize the set of staff credentials."""
    blocking_reason: str | None = None
    report_revision: int | None = None
    credentials: dict[str, datetime] = field(default_factory=dict)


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
    # Tenant projection only. Older snapshots have no ordering within a tick.
    approval_order: int = 0
    proposed_revision: int = 0
    decided_revision: int = 0
    # Historical SQLite projections were written exclusively under v1.
    policy_version: str = POLICY_VERSION

    def covers(self, role: str, purpose: str, classification: str, resource: str | None) -> bool:
        return (self.details["role"] == role and self.details["purpose"] == purpose
                and self.details["classification"] == classification
                and self.details.get("resource_id") in {None, resource})

    def project(self) -> dict[str, Any]:
        return {
            "id": self.id, "staff_id": self.staff_id, "kind": self.kind,
            "revision": self.revision, "state": self.state, "maker_id": self.maker_id,
            "checker_id": self.checker_id, "effective_at": wire(self.effective_at),
            "proposed_at": wire(self.proposed_at), "decided_at": wire(self.decided_at),
            "details": self.details, "reason": self.reason, "evidence_id": self.evidence_id,
            "decision_reason": self.decision_reason, "policy_version": self.policy_version,
        }


@dataclass
class StaffState:
    employment: str = "active"
    roles: set[str] = field(default_factory=set)
    appointment: Change | None = None
    credentials: dict[str, datetime] = field(default_factory=dict)
    training: dict[str, datetime] = field(default_factory=dict)
    reviewed_until: datetime | None = None
    review_expired: bool = False
    grants: dict[str, Change] = field(default_factory=dict)
    delegations: dict[str, Change] = field(default_factory=dict)
    qualification_block: str | None = None

    def valid_credentials(self, now: datetime) -> dict[str, datetime]:
        return {identifier: until for identifier, until in self.credentials.items() if now < until}

    @property
    def signing_required(self) -> bool:
        return SIGNING_ROLE in self.roles or any(
            row.details["role"] == SIGNING_ROLE for row in (*self.grants.values(), *self.delegations.values())
        )

    @property
    def effective_access(self) -> tuple[Change, ...]:
        # A scoped permission must never become a global issuer role. No temporary
        # permission outlives an overdue review, whichever role it carries.
        if self.employment != "active" or self.review_expired:
            return ()
        return tuple(row for row in (*self.grants.values(), *self.delegations.values())
                     if row.details["role"] != SIGNING_ROLE or self.qualification_block is None)

    @property
    def effective_roles(self) -> set[str]:
        if self.employment != "active":
            return set()
        roles = self.roles.copy()
        if self.signing_required and self.qualification_block is None:
            roles.add(SIGNING_ROLE)
        else:
            roles.discard(SIGNING_ROLE)
        return roles


@dataclass
class WorkAssignment:
    assignee: str | None = None
    revision: int = 1
    recusals: set[str] = field(default_factory=set)
    history: list[dict[str, Any]] = field(default_factory=list)
