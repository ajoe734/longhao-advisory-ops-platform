"""UC-14-A. M02 owns the obligation. M13 owns its case and appointment history."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Protocol

from .domain import ConflictError, DependencyUnavailableError, ServiceCase, require_uuid, wire_time
from .fulfillment import ServiceEvidencePort


@dataclass(frozen=True)
class AnnualReviewObligation:
    tenant_id: str
    contract_id: str
    obligation_id: str
    cycle_id: str
    version: int
    customer_id: str
    contract_service_id: str
    entitlement_id: str
    valid_from: datetime
    valid_until: datetime
    due_at: datetime
    correction_reason: str | None = None

    @property
    def key(self) -> tuple[str, str, str, str]:
        return self.tenant_id, self.contract_id, self.obligation_id, self.cycle_id


class AnnualReviewSource(Protocol):
    """Only explicit, current annual obligations. Neither an offer nor a sales list."""

    is_fake: bool

    def lookup(
        self, tenant_id: str, contract_id: str, obligation_id: str, cycle_id: str,
    ) -> AnnualReviewObligation | None: ...

    def due(self, tenant_id: str, at: datetime) -> tuple[tuple[str, str, str, str], ...]:
        """The key of every obligation due by now, so a missing case is noticed."""
        ...


class ReviewAvailability(Protocol):
    is_fake: bool

    def available(self, tenant_id: str, case_id: str, assignee_id: str, at: datetime) -> bool: ...

    def open_slots(
        self, tenant_id: str, case_id: str, assignee_id: str, start: datetime, until: datetime,
    ) -> tuple[datetime, ...]: ...


def verified_obligation(
    source: AnnualReviewSource | None, evidence: ServiceEvidencePort | None,
    key: tuple[str, str, str, str], at: datetime,
) -> AnnualReviewObligation:
    if source is None or evidence is None:
        raise DependencyUnavailableError("annual review authority is unavailable")
    try:
        fact = source.lookup(*key)
        if fact is None:
            raise ConflictError("no annual obligation for this contract and cycle", code="annual_obligation_missing")
        if (not isinstance(fact, AnnualReviewObligation) or fact.key != key
                or type(fact.version) is not int or fact.version < 1):
            raise ConflictError("annual obligation reference mismatch", code="annual_obligation_mismatch")
        for name in ("customer_id", "contract_service_id", "entitlement_id"):
            value = getattr(fact, name)
            if not isinstance(value, str) or require_uuid(value, name) != value:
                raise ConflictError("invalid annual obligation identity", code="annual_obligation_mismatch")
        if (any(not isinstance(t, datetime) or t.utcoffset() is None
                for t in (fact.valid_from, fact.due_at, fact.valid_until))
                or not fact.valid_from <= fact.due_at < fact.valid_until):
            raise ConflictError("clarify the contract dates with M02", code="annual_dates_require_clarification")
        if at < fact.due_at:
            raise ConflictError("annual review is not yet due", code="annual_review_not_due")
        if at >= fact.valid_until:
            raise ConflictError("annual review term ended", code="contract_service_unavailable")
        for instant in {fact.due_at, at}:
            service = evidence.contracted_service(
                fact.tenant_id, fact.customer_id, fact.contract_id, instant, fact.contract_service_id,
            )
            if (service is None or service.contract_service_id != fact.contract_service_id
                    or service.entitlement_id != fact.entitlement_id):
                raise ConflictError("active contract service does not match", code="contract_service_unavailable")
        return fact
    except OSError as exc:
        raise DependencyUnavailableError("annual review authority is unavailable") from exc


@dataclass(frozen=True)
class ReviewStep:
    action: str
    actor_id: str
    recorded_at: datetime
    assignee_id: str | None
    appointment_at: datetime | None = None
    reason: str | None = None
    notice_id: str | None = None
    fulfillment_id: str | None = None

    def to_api(self) -> dict:
        return {
            "action": self.action, "actor_id": self.actor_id, "recorded_at": wire_time(self.recorded_at),
            "assignee_id": self.assignee_id, "appointment_at": wire_time(self.appointment_at) if self.appointment_at else None,
            "reason": self.reason, "notice_id": self.notice_id, "fulfillment_id": self.fulfillment_id,
        }


@dataclass
class AnnualReview:
    original: AnnualReviewObligation
    event_id: str
    history: list[ReviewStep] = field(default_factory=list)
    corrections: list[tuple[str, AnnualReviewObligation]] = field(default_factory=list)

    @property
    def current(self) -> AnnualReviewObligation:
        return self.corrections[-1][1] if self.corrections else self.original

    def reconcile(self, event_id: str, fact: AnnualReviewObligation) -> bool:
        previous = self.current
        if previous == fact:
            return False
        if (fact.version <= previous.version or fact.key != previous.key
                or fact.customer_id != previous.customer_id or fact.contract_service_id != previous.contract_service_id
                or fact.entitlement_id != previous.entitlement_id or not isinstance(fact.correction_reason, str)
                or not fact.correction_reason.strip() or len(fact.correction_reason) > 200):
            raise ConflictError("reconcile the original obligation", code="annual_obligation_changed")
        self.corrections.append((event_id, fact))
        return True

    @property
    def status(self) -> str:
        return self.history[-1].action if self.history else "pending"

    def to_api(self, case: ServiceCase) -> dict:
        fact = self.original
        return {
            "case_id": case.id, "version": case.version, "case_state": case.status, "assignee_id": case.assignee_id,
            "contract_id": fact.contract_id, "contract_service_id": fact.contract_service_id,
            "obligation_id": fact.obligation_id, "cycle_id": fact.cycle_id, "source_version": fact.version,
            "event_id": self.event_id, "initial_due_at": wire_time(fact.due_at), "status": self.status,
            "corrections": [
                {"event_id": event_id, "source_version": revision.version, "due_at": wire_time(revision.due_at),
                 "reason": revision.correction_reason}
                for event_id, revision in self.corrections
            ],
            "history": [step.to_api() for step in self.history],
        }
