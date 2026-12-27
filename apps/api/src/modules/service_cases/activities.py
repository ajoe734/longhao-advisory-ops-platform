"""UC-14-E. A member activity keeps attendance, absence and contact willingness as separate facts."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from typing import Any

from .domain import wire_time

ATTENDANCE = {"attended", "absent", "unknown"}
FOLLOW_UP = {"granted", "declined", "unknown"}


@dataclass(frozen=True)
class AttendanceRevision:
    attendance: str
    follow_up: str
    reason: str
    evidence_asset_id: str
    contact_consent_id: str | None
    recorded_by: str
    recorded_at: datetime

    def to_api(self) -> dict[str, Any]:
        return {
            "attendance": self.attendance, "follow_up": self.follow_up, "reason": self.reason,
            "evidence_asset_id": self.evidence_asset_id, "contact_consent_id": self.contact_consent_id,
            "recorded_by": self.recorded_by, "recorded_at": wire_time(self.recorded_at),
        }


@dataclass
class ActivityParticipant:
    customer_id: str
    contract_id: str
    contract_service_id: str
    entitlement_id: str
    revisions: list[AttendanceRevision] = field(default_factory=list)

    @property
    def attendance(self) -> str:
        return self.revisions[-1].attendance if self.revisions else "unknown"

    @property
    def follow_up(self) -> str:
        return self.revisions[-1].follow_up if self.revisions else "unknown"

    @property
    def contact_consent_id(self) -> str | None:
        return self.revisions[-1].contact_consent_id if self.revisions else None

    def to_api(self) -> dict[str, Any]:
        return {
            "customer_id": self.customer_id, "contract_id": self.contract_id,
            "contract_service_id": self.contract_service_id, "entitlement_id": self.entitlement_id,
            "attendance": self.attendance, "follow_up": self.follow_up, "contact_consent_id": self.contact_consent_id,
            "revisions": [row.to_api() for row in self.revisions],
        }


@dataclass
class ServiceActivity:
    id: str
    tenant_id: str
    version: int
    created_at: datetime
    updated_at: datetime
    status: str
    title: str
    scheduled_at: datetime
    publication_id: str
    report_version_id: str
    created_by: str
    budget_amount: Decimal
    budget_currency: str
    participants: list[ActivityParticipant] = field(default_factory=list)
    cancel_reason: str | None = None

    def participant(self, customer_id: str | None) -> ActivityParticipant | None:
        return next((row for row in self.participants if row.customer_id == customer_id), None)

    def count(self, attendance: str) -> int:
        return sum(row.attendance == attendance for row in self.participants)

    def to_api(self, allowed_actions: list[str]) -> dict[str, Any]:
        return {
            "id": self.id, "tenant_id": self.tenant_id, "version": self.version, "created_at": wire_time(self.created_at),
            "updated_at": wire_time(self.updated_at), "allowed_actions": allowed_actions, "state": self.status,
            "title": self.title, "scheduled_at": wire_time(self.scheduled_at), "publication_id": self.publication_id,
            "report_version_id": self.report_version_id,
            "budget": {"amount": format(self.budget_amount, "f"), "currency": self.budget_currency},
            "participants": [row.to_api() for row in self.participants],
            "attended_count": self.count("attended"), "absent_count": self.count("absent"),
            "unknown_count": self.count("unknown"), "cancel_reason": self.cancel_reason,
        }
