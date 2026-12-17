"""Read-only UC-10 boundary; the Member Portfolio authority owns these facts."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Protocol


@dataclass(frozen=True)
class MemberPortfolioBinding:
    tenant_id: str
    member_portfolio_ref: str
    member_id: str
    customer_id: str
    approved_agent_ref: str
    approved_agent_version: str
    authorization_id: str
    authorization_version: int
    profile_id: str
    profile_version: int
    entitlement_id: str
    entitlement_version: int
    authorization_active: bool
    entitlement_active: bool
    effective_from: datetime
    effective_until: datetime | None

    # Persist the authority snapshot with the case for later equality checks.
    # Older demo receipts predate these M02 fields.
    source_snapshot_id: str | None = None
    authorization_record_id: str | None = None
    revoked_at: datetime | None = None

    def usable_at(self, decided_at: datetime, now: datetime) -> bool:
        return (
            self.authorization_active and self.entitlement_active and self.revoked_at is None
            and min(self.authorization_version, self.profile_version, self.entitlement_version) > 0
            and self.effective_from <= decided_at <= now
            and (self.effective_until is None or now < self.effective_until)
        )

    def versions(self) -> dict[str, str | int]:
        return {
            "member_id": self.member_id, "customer_id": self.customer_id,
            "approved_agent_ref": self.approved_agent_ref, "approved_agent_version": self.approved_agent_version,
            "authorization_id": self.authorization_id, "authorization_version": self.authorization_version,
            "profile_id": self.profile_id, "profile_version": self.profile_version,
            "entitlement_id": self.entitlement_id, "entitlement_version": self.entitlement_version,
        }


class MemberPortfolioLookup(Protocol):
    def lookup(self, tenant_id: str, member_portfolio_ref: str) -> MemberPortfolioBinding | None:
        """Return the current authority binding for the exact pair, or None."""
        ...
