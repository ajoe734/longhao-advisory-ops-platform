"""Release authority for new v25 capabilities, separate from simulated change reviews."""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Literal, Protocol
from uuid import UUID

MODEL_SIGNAL_SUBSCRIPTION = "model_signal_subscription"
DEDICATED_MEMBER_PORTFOLIO = "dedicated_member_portfolio"
CUSTOMER_DISPLAY = "customer_display"
SERVICE_ACTIVATION = "service_activation"

Capability = Literal["model_signal_subscription", "dedicated_member_portfolio"]
Permission = Literal["customer_display", "service_activation"]
CAPABILITIES = (MODEL_SIGNAL_SUBSCRIPTION, DEDICATED_MEMBER_PORTFOLIO)
_PERMISSIONS = frozenset({CUSTOMER_DISPLAY, SERVICE_ACTIVATION})

_SERVICE_CODES: dict[str, Capability] = {
    MODEL_SIGNAL_SUBSCRIPTION: MODEL_SIGNAL_SUBSCRIPTION,
    DEDICATED_MEMBER_PORTFOLIO: DEDICATED_MEMBER_PORTFOLIO,
    "member_portfolio": DEDICATED_MEMBER_PORTFOLIO,  # UC-09 M02 synthetic contract service code
}


def capability_for_service_code(code: str) -> Capability | None:
    return _SERVICE_CODES.get(code.strip().lower())


@dataclass(frozen=True, slots=True)
class VerifiedCompanyApproval:
    """Receipt returned only after the authority verifies company evidence."""

    id: UUID
    tenant_id: UUID
    capability: Capability
    version: int
    permissions: frozenset[Permission]
    evidence_sha256: str
    effective_from: datetime
    valid_until: datetime


class CompanyApprovalPort(Protocol):
    """Resolve the current verified company approval, respecting supersession and revocation."""

    def current(self, tenant_id: UUID, capability: Capability) -> VerifiedCompanyApproval | None: ...


class ServiceCapabilityGate:
    def __init__(self, authority: CompanyApprovalPort | None = None, *, synthetic: bool = False) -> None:
        self._authority = authority
        self._synthetic = synthetic

    def verified(self, tenant_id: UUID | str, capability: Capability) -> VerifiedCompanyApproval | None:
        if self._authority is None or capability not in CAPABILITIES:
            return None
        try:
            tenant = UUID(str(tenant_id))
            row = self._authority.current(tenant, capability)
            now = datetime.now(timezone.utc)
            if (
                isinstance(row, VerifiedCompanyApproval)
                and row.tenant_id == tenant
                and row.capability == capability
                and isinstance(row.id, UUID) and bool(row.id.int)
                and type(row.version) is int and row.version > 0
                and isinstance(row.permissions, frozenset) and bool(row.permissions) and row.permissions <= _PERMISSIONS
                and re.fullmatch(r"[0-9a-f]{64}", row.evidence_sha256) is not None
                and row.effective_from.tzinfo is not None and row.valid_until.tzinfo is not None
                and row.effective_from <= now < row.valid_until
            ):
                return row
        except Exception:
            # Missing, invalid or unavailable authority has the same safe result.
            return None
        return None

    def decision(
        self, tenant_id: UUID | str, capability: Capability, permission: Permission,
    ) -> tuple[bool, VerifiedCompanyApproval | None]:
        if capability not in CAPABILITIES or permission not in _PERMISSIONS:
            return False, None
        if self._synthetic:
            return True, None
        approval = self.verified(tenant_id, capability)
        return approval is not None and permission in approval.permissions, approval

    def permits(self, tenant_id: UUID | str, capability: Capability, permission: Permission) -> bool:
        allowed, _ = self.decision(tenant_id, capability, permission)
        return allowed

    def status(self, tenant_id: UUID | str) -> dict:
        items = []
        for capability in CAPABILITIES:
            approval = self.verified(tenant_id, capability)
            permissions = approval.permissions if approval else frozenset()
            items.append({
                "service_scope": capability,
                "company_status": "approved" if approval else "TBD",
                "customer_display_allowed": CUSTOMER_DISPLAY in permissions,
                "service_activation_allowed": SERVICE_ACTIVATION in permissions,
            })
        return {"items": items}
