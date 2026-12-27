"""UC-14 source references and actual service work records."""
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol

from .domain import wire_time

ADVISORY_ORIGINS = {"contract_service", "annual_review", "professional_request", "consented_event_followup"}
OUTCOMES = {"research_explained", "review_completed", "request_addressed", "follow_up_required"}
INVESTMENT = "investment_service"
COMPLAINT = "independent_complaint_review"


@dataclass(frozen=True)
class QualifiedHandler:
    actor_id: str
    label: str
    capability: str
    credential_ref: str
    valid_until: datetime


class ServiceQualificationPort(Protocol):
    is_fake: bool

    def handlers(self, tenant_id: str, capability: str, at: datetime) -> tuple[QualifiedHandler, ...]: ...


@dataclass(frozen=True)
class ContractServiceReference:
    contract_service_id: str
    entitlement_id: str


class ServiceEvidencePort(Protocol):
    is_fake: bool

    def contracted_service(
        self, tenant_id: str, customer_id: str, contract_id: str, at: datetime, contract_service_id: str | None = None,
    ) -> ContractServiceReference | None: ...

    def contact_consent(self, tenant_id: str, customer_id: str, consent_id: str) -> bool: ...

    def published_report(
        self, tenant_id: str, customer_id: str, publication_id: str, at: datetime,
    ) -> str | None: ...


@dataclass(frozen=True)
class FulfillmentRef:
    """Minimum M13 source identity for a rate and allocation lookup."""
    fulfillment_id: str
    version: int
    contract_service_id: str | None
    actor_id: str
    occurred_at: datetime


@dataclass(frozen=True)
class FulfillmentRecord:
    id: str
    tenant_id: str
    case_id: str
    # Administrative work is costed to the case without using up a contract service.
    contract_id: str | None
    contract_service_id: str | None
    entitlement_id: str | None
    actor_id: str
    occurred_at: datetime
    recorded_at: datetime
    minutes_spent: int
    outcome: str
    outcome_summary: str
    publication_id: str | None
    report_version_id: str | None
    version: int = 1
    # Minutes measured by the call or meeting record, kept beside the minutes finally counted.
    work_source_id: str | None = None
    source_minutes: int | None = None
    correction_reason: str | None = None
    corrects_id: str | None = None

    def cost_ref(self) -> FulfillmentRef:
        return FulfillmentRef(self.id, self.version, self.contract_service_id, self.actor_id, self.occurred_at)

    def to_api(self, allowed_actions: list[str], superseded_by: str | None = None) -> dict:
        return {
            "id": self.id, "case_id": self.case_id, "contract_id": self.contract_id,
            "contract_service_id": self.contract_service_id, "entitlement_id": self.entitlement_id,
            "performed_by": self.actor_id, "occurred_at": wire_time(self.occurred_at), "recorded_at": wire_time(self.recorded_at),
            "minutes_spent": self.minutes_spent, "outcome": self.outcome, "outcome_summary": self.outcome_summary,
            "publication_id": self.publication_id, "report_version_id": self.report_version_id,
            "work_source_id": self.work_source_id, "source_minutes": self.source_minutes,
            "correction_reason": self.correction_reason, "corrects_id": self.corrects_id, "superseded_by": superseded_by,
            "allowed_actions": allowed_actions,
        }
