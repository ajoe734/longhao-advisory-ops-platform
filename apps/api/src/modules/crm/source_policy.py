"""Versioned CRM source policy and trusted inputs for prototype frames 06/07."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Protocol
from zoneinfo import ZoneInfo

from .domain import Conversion, wire_time


CRM_TIMEZONE = ZoneInfo("Asia/Taipei")

# Source requirements come from UC-11. Numerical thresholds are supplied separately.
SOURCE_CONDITIONS = {
    "S01": ("valid_lead", "new", "marketing"),
    "S02": ("event_contact_opt_in", "new", "event_followup"),
    "S03": ("online_upgrade_signal", "upgrade", "marketing"),
    "S04": ("standard_upgrade_signal", "upgrade", "marketing"),
    "S05": ("renewable_contract", "renewal", "renewal_contact"),
    "S06": ("annual_review_due", None, "service_review"),
    "S07": ("customer_service_request", "new", "requested_contact"),
}


# Sources whose candidates must show a concrete question or request, usable customer
# data and capacity. Reading counts and asset size never stand in for these.
UPGRADE_SOURCES = frozenset({"S03", "S04"})
# Only a member moves up to this service. The customer's own request needs usable data too.
GUIDED_SERVICE = "GUIDED_ADVISORY"
# A member's assessment for the offered service. It may follow the assignment, never the quote.
TARGET_ASSESSMENT = "target_service_assessment"
# The event is the customer's own identified request for this service. A lead (S01) is not: it leaves
# contact details, so its need still has to be in the customer's words or recorded by sales.
REQUEST_SOURCES = frozenset({"S07"})
DEMAND_KINDS = frozenset({"question", "request"})
RETENTION_KINDS = frozenset({"dissatisfaction", "cancellation"})

# Registered data fields a rule of each source has to read.
SOURCE_FIELDS = {
    "S01": ("contact_basis", "lead_request"),
    "S02": ("contact_basis", "event_attendance"),
    "S03": ("contact_basis", "service_entitlement", "service_demand"),
    "S04": ("contact_basis", "service_entitlement", "service_demand", "suitability_result"),
    "S05": ("contact_basis", "service_entitlement", "contract_term"),
    "S06": ("contract_term", "annual_obligation"),
    "S07": ("contact_basis", "customer_request"),
}

# These outcomes wait for a fact owned elsewhere. The same event is evaluated again.
WAITING_REASONS = frozenset({
    "data_required", "contract_dates_conflict", "payment_result_unknown", "payment_obstacle", "paid_pending_activation",
    "capacity_insufficient", "capacity_unknown", "contact_cooldown", "data_use_not_approved",
})
# The event belongs to a case already on file, open or finished. It opens nothing and is listed there.
JOINING_REASONS = frozenset({
    "duplicate_open_opportunity", "need_already_answered", "renewal_period_closed", "already_renewed",
    "renewal_closed_service_issue", "paid_pending_activation",
})

# Who has to act before the candidate can move. Roles, not people.
REASON_HANDLERS = {
    "source_condition_missing": "service", "service_restricted": "service", "already_entitled": "service",
    "renewal_closed_service_issue": "service", "non_renewal_registered": "contract_operations",
    "contact_consent_required": "marketing", "contact_consent_revoked": "marketing", "outreach_suppressed": "marketing",
    "demand_confirmation_required": "marketing", "threshold_not_met": "marketing",
    "need_reconfirmation_required": "sales", "duplicate_open_opportunity": "sales",
    "data_required": "customer", "not_suitable": "suitability",
    "contract_dates_conflict": "contract_operations", "prior_service_mismatch": "contract_operations",
    "prior_service_inactive": "contract_operations", "paid_pending_activation": "contract_operations",
    "payment_result_unknown": "finance", "payment_obstacle": "finance",
    "capacity_insufficient": "service_supervisor", "capacity_unknown": "service_supervisor",
    "offer_unavailable": "sales_supervisor",
    "data_use_not_approved": "sales_supervisor",
}


@dataclass(frozen=True)
class FixedOffer:
    code: str
    version: str
    title: str
    amount: str
    currency: str
    billing_interval: str
    terms: str
    service_code: str
    status: str = "approved"

    def wire(self) -> dict:
        return vars(self).copy()


@dataclass(frozen=True)
class AnnualObligation:
    """Trusted M02 event snapshot. The source signal ID is the original event ID."""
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


@dataclass(frozen=True)
class DemandEvidence:
    """What the customer said, with the original record. Never an internal estimate."""
    id: str
    kind: str
    summary: str
    recorded_at: datetime

    def wire(self) -> dict:
        return {"evidence_id": self.id, "kind": self.kind, "summary": self.summary, "recorded_at": wire_time(self.recorded_at)}


@dataclass(frozen=True)
class DataItem:
    """One piece of customer data and what it is used for. Only the customer supplies it."""
    item: str
    purpose: str
    status: str  # valid, missing, expired or unsuitable
    required: bool = True
    version: str | None = None

    def wire(self) -> dict:
        return vars(self).copy()


@dataclass(frozen=True)
class Capacity:
    """A current reading for one service. An unreadable source is ``unknown``, never available."""
    status: str  # available, full or unknown
    next_available_on: date | None = None

    def wire(self) -> dict:
        return {"status": self.status, "next_available_on": self.next_available_on.isoformat() if self.next_available_on else None}


@dataclass(frozen=True)
class RenewalFacts:
    """The contract's own end date, its renewal setting and the original renewal payment."""
    ends_at: datetime
    mode: str  # manual or automatic
    payment: str = "none"  # none, unknown, failed or settled
    payment_id: str | None = None
    # The accepted contract that already continues this service.
    successor_contract_id: str | None = None
    # Internal M02 fact. A registered future termination stops sales immediately,
    # without changing the effective end of the paid service.
    termination_registered: bool = False
    # A receipt exists but the new M02 entitlement is not active at term start.
    activation_missing: bool = False
    # M02's instruction concerns only this period. It never changes paid rights.
    renewal_instruction: str | None = None

    @property
    def notice_blocker(self) -> str | None:
        if self.termination_registered:
            return "non_renewal_registered"
        if self.renewal_instruction == "declined":
            if self.successor_contract_id or self.payment == "settled":
                return "already_renewed"
            return "non_renewal_registered"
        if self.renewal_instruction not in (None, "authorized"):
            return "source_condition_missing"
        return None

    @property
    def payment_blocker(self) -> str | None:
        return {"unknown": "payment_result_unknown", "failed": "payment_obstacle"}.get(self.payment)

    def settled_route(self, now: datetime, *, retention: bool) -> str | None:
        if self.payment != "settled":
            return None
        if retention:
            return "renewal_closed_service_issue"
        if self.activation_missing:
            return "paid_pending_activation"
        if self.successor_contract_id:
            return "already_renewed"
        if self.mode == "automatic" and now < self.ends_at:
            return "automatic_renewal"
        return "paid_pending_activation"

    def offer_blocker(self, now: datetime, *, retention: bool = False) -> str | None:
        if self.payment_blocker:
            return self.payment_blocker
        if not self.termination_registered and (route := self.settled_route(now, retention=retention)):
            return route
        if notice := self.notice_blocker:
            return notice
        if self.successor_contract_id:
            return "already_renewed"
        if self.mode == "automatic" and not retention:
            return "automatic_renewal"
        return None

    def wire(self) -> dict:
        return {"ends_at": wire_time(self.ends_at), "mode": self.mode, "payment": self.payment, "payment_id": self.payment_id,
                "successor_contract_id": self.successor_contract_id}


@dataclass(frozen=True)
class DataUse:
    """Registered permission to use one field for one source."""
    field: str
    purpose: str
    approved: bool
    version: str
    reason: str | None = None

    def wire(self) -> dict:
        return vars(self).copy()


@dataclass(frozen=True)
class SourceSignal:
    id: str
    source: str
    customer_id: str
    occurred_at: datetime
    condition: str
    segment: str
    campaign: str
    offer_code: str
    consent_purpose: str
    consent_evidence_id: str | None
    consent_granted: bool
    signals: int
    current_service: str | None = None
    current_contract_id: str | None = None
    current_entitlement_id: str | None = None
    service_ends_at: datetime | None = None
    eligible: bool = True
    service_restricted: bool = False
    obligation: AnnualObligation | None = None
    # Optional trusted lineage for a separate, independently qualified demand.
    annual_event_id: str | None = None
    demand: DemandEvidence | None = None

    @property
    def said_at(self) -> datetime:
        """When the customer expressed this, not when the event reached us."""
        return self.demand.recorded_at if self.demand else self.occurred_at


@dataclass(frozen=True)
class RuleSettings:
    """Policy parameters of one version. ``None`` means the company has not decided the value."""
    maturity_days: int
    minimum_sample: int
    minimum_signals: int
    renewal_window_days: int | None = None
    observation_window_days: int | None = None
    contact_cooldown_days: int | None = None

    @property
    def undecided(self) -> list[str]:
        return [name for name in ("observation_window_days", "contact_cooldown_days") if getattr(self, name) is None]


@dataclass
class SourceRule:
    source: str
    number: int
    settings: RuleSettings
    effective_from: datetime
    maker_id: str | None = None
    checker_id: str | None = None
    status: str = "approved"
    revision: int = 1
    simulation: dict | None = None
    data_fields: tuple[str, ...] = ()
    sample_review: dict | None = None
    return_reason: str | None = None
    hypothesis: str | None = None
    stop: dict | None = None

    @property
    def fields(self) -> tuple[str, ...]:
        return self.data_fields or SOURCE_FIELDS[self.source]

    def wire(self) -> dict:
        condition, _, purpose = SOURCE_CONDITIONS[self.source]
        return {
            "number": self.number, "revision": self.revision, "status": self.status,
            "effective_from": wire_time(self.effective_from),
            "maker_id": self.maker_id, "checker_id": self.checker_id,
            "condition": condition, "consent_purpose": purpose,
            "denominator": "mature_valid_assigned",
            "settings": vars(self.settings).copy(), "simulation": self.simulation,
            "undecided_parameters": self.settings.undecided, "data_fields": list(self.fields),
            "hypothesis": self.hypothesis, "stop": self.stop,
            "sample_review": self.sample_review, "return_reason": self.return_reason,
        }


@dataclass(frozen=True)
class SourceDecision:
    signal: SourceSignal
    rule_number: int
    evaluated_at: datetime
    reason: str
    offer: FixedOffer | None = None
    opportunity_id: str | None = None
    # ``source_signal_receipts`` is the uniqueness authority.  Retaining the
    # generation reference on the immutable decision ties a cohort fact back
    # to the exact durable source run without requiring a current provider
    # feed to reconstruct it after recovery.
    generation_id: str | None = None
    annual_receipt: dict | None = None
    # Every condition of the rule with its own result, and the facts read for it.
    checks: tuple[tuple[str, str | None], ...] = ()
    facts: dict | None = None
    # The case on file this event belongs to instead of opening another.
    linked_opportunity_id: str | None = None
    # The latest finished case for the same customer and service. A new cycle continues from it.
    prior_opportunity_id: str | None = None
    # Earlier results of the same event, oldest first.
    history: tuple[tuple[datetime, int, str], ...] = ()

    @property
    def retry_annual(self) -> bool:
        return self.signal.source == "S06" and self.reason in {"annual_review_pending", "annual_review_unclassified"}

    @property
    def renewal_snapshot(self) -> dict | None:
        return (self.facts or {}).get("renewal")

    @property
    def renewal_routes(self) -> tuple[str | None, str | None]:
        checks = dict(self.checks)
        return checks.get("renewal_payment"), checks.get("renewal_notice")

    @property
    def waiting(self) -> bool:
        return self.retry_annual or self.reason in WAITING_REASONS


@dataclass(frozen=True)
class SourceGeneration:
    """Immutable receipt for one source-rule run.

    The detailed candidate snapshots live in ``SourceDecision``.  This
    aggregate provides the audit/outbox boundary for the run itself, so a
    later retry can prove it is looking at a prior run instead of recreating
    opportunities from an upstream feed replay.
    """

    id: str
    tenant_id: str
    source: str
    rule_number: int
    rule_revision: int
    generated_at: datetime
    source_event_ids: tuple[str, ...]
    assigned_count: int
    excluded_count: int


@dataclass(frozen=True)
class ContactRecord:
    """One contact result. Opening the page is not a contact."""
    recorded_at: datetime
    actor_id: str
    outcome: str
    next_step: str
    contacted_at: datetime | None = None
    channel: str | None = None
    need_summary: str | None = None
    next_step_due_at: datetime | None = None

    def wire(self) -> dict:
        return {
            "recorded_at": wire_time(self.recorded_at), "actor_id": self.actor_id, "outcome": self.outcome,
            "next_step": self.next_step, "contacted_at": wire_time(self.contacted_at) if self.contacted_at else None,
            "channel": self.channel, "need_summary": self.need_summary,
            "next_step_due_at": wire_time(self.next_step_due_at) if self.next_step_due_at else None,
        }


@dataclass(frozen=True)
class DateCorrection:
    """A later event corrected the end date this case was opened with."""
    signal_id: str
    before: datetime
    after: datetime
    reason: str
    recorded_at: datetime

    def wire(self) -> dict:
        return {"signal_id": self.signal_id, "before": wire_time(self.before), "after": wire_time(self.after),
                "reason": self.reason, "recorded_at": wire_time(self.recorded_at)}


@dataclass(frozen=True)
class Reclassification:
    """The case was not a sales opportunity. It stays on file, outside the valid denominator."""
    classification: str
    reason: str
    actor_id: str
    recorded_at: datetime
    service_case_id: str | None = None

    def wire(self) -> dict:
        return {"classification": self.classification, "reason": self.reason, "actor_id": self.actor_id,
                "recorded_at": wire_time(self.recorded_at), "service_case_id": self.service_case_id}


@dataclass
class SourceAssignment:
    source: str
    rule_number: int
    offer: FixedOffer
    signal: SourceSignal
    owner_id: str
    assigned_at: datetime
    maturity_days: int
    maintenance_owner_id: str | None
    recommended_at: datetime | None = None
    failed_at: datetime | None = None
    failure_reason: str | None = None
    next_step: str | None = None
    outcome: str = "assigned"
    contacts: tuple[ContactRecord, ...] = ()
    next_step_due_at: datetime | None = None
    need_summary: str | None = None
    need_confirmed_at: datetime | None = None
    assessment_requested_at: datetime | None = None
    corrections: tuple[DateCorrection, ...] = ()
    withdrawn_at: datetime | None = None
    reclassified: Reclassification | None = None
    transfers: tuple[dict, ...] = ()
    #: A requested change of the valid denominator. It changes nothing until someone else approves it.
    correction: dict | None = None

    @property
    def service_ends_at(self) -> datetime | None:
        return self.corrections[-1].after if self.corrections else self.signal.service_ends_at

    @property
    def mature_at(self) -> datetime:
        return self.assigned_at + timedelta(days=self.maturity_days)

    @property
    def cohort(self) -> tuple[str, str, int, str, str, str]:
        return cohort_key(self.source, self.offer, self.rule_number, self.assigned_at, self.signal)


def same_day(first: datetime | None, second: datetime | None) -> bool:
    return bool(first and second) and first.astimezone(CRM_TIMEZONE).date() == second.astimezone(CRM_TIMEZONE).date()


def cohort_month(at: datetime) -> str:
    return at.astimezone(CRM_TIMEZONE).strftime("%Y-%m")


def cohort_key(source: str, offer: FixedOffer, number: int, at: datetime, signal: SourceSignal) -> tuple[str, str, int, str, str, str]:
    return source, f"{offer.code}@{offer.version}", number, cohort_month(at), signal.segment, signal.campaign


class SourceInputs(Protocol):
    def receive_annual_review_due(
        self, tenant_id: str, signal: SourceSignal, at: datetime, correlation_id: str,
    ) -> dict: ...
    def initial_rule(self, tenant_id: str, source: str) -> SourceRule | None: ...
    def signals(self, tenant_id: str, source: str) -> tuple[SourceSignal, ...]: ...
    def offer(self, tenant_id: str, code: str, at: datetime) -> FixedOffer | None: ...
    def departed(self, tenant_id: str, actor_id: str, at: datetime) -> bool: ...
    def assignees(self, tenant_id: str, at: datetime) -> tuple[str, ...]: ...
    def current_service_active(self, tenant_id: str, signal: SourceSignal, at: datetime) -> bool: ...
    def renewal(self, tenant_id: str, contract_id: str | None, entitlement_id: str | None, at: datetime) -> RenewalFacts | None: ...
    def held_entitlement(self, tenant_id: str, customer_id: str, service_code: str, at: datetime) -> str | None: ...
    def data_items(self, tenant_id: str, signal: SourceSignal, offer: FixedOffer, at: datetime) -> tuple[DataItem, ...]: ...
    def capacity(self, tenant_id: str, offer: FixedOffer, at: datetime) -> Capacity: ...
    def data_uses(self, tenant_id: str, source: str, at: datetime) -> tuple[DataUse, ...]: ...
    def open_service_case(
        self, tenant_id: str, opportunity_id: str, signal: SourceSignal, reason: str, at: datetime, correlation_id: str,
    ) -> str: ...
    def transaction_at(self, tenant_id: str, conversion: Conversion, service_code: str, at: datetime) -> datetime | None: ...
    def current_claim(self, tenant_id: str, customer_id: str, at: datetime) -> tuple[str, str, str] | None: ...
    def conversion_matches(self, tenant_id: str, assignment: SourceAssignment, conversion: Conversion, at: datetime) -> bool: ...
    def conversion_progress(self, tenant_id: str, assignment: SourceAssignment, conversion: Conversion | None, at: datetime) -> dict[str, bool]: ...
    def commission_recipient(self, tenant_id: str, conversion_id: str) -> str | None: ...
    def customer_transactions(self, tenant_id: str, customer_id: str, service_code: str, at: datetime) -> tuple[dict, ...]: ...
    def refunds(self, tenant_id: str, payment_id: str) -> tuple[dict, ...]: ...
    def commission_state(self, tenant_id: str, conversion_id: str) -> dict: ...
    def realized(self, tenant_id: str, conversions: tuple[Conversion, ...]) -> dict | None: ...
