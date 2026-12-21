"""Versioned CRM source policy and trusted inputs for prototype frames 06/07."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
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


@dataclass(frozen=True)
class RuleSettings:
    maturity_days: int
    minimum_sample: int
    minimum_signals: int
    renewal_window_days: int | None = None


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

    def wire(self) -> dict:
        condition, _, purpose = SOURCE_CONDITIONS[self.source]
        return {
            "number": self.number, "revision": self.revision, "status": self.status,
            "effective_from": wire_time(self.effective_from),
            "maker_id": self.maker_id, "checker_id": self.checker_id,
            "condition": condition, "consent_purpose": purpose,
            "denominator": "mature_valid_assigned",
            "settings": vars(self.settings).copy(), "simulation": self.simulation,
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

    @property
    def retry_annual(self) -> bool:
        return self.signal.source == "S06" and self.reason in {"annual_review_pending", "annual_review_unclassified"}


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

    @property
    def mature_at(self) -> datetime:
        return self.assigned_at + timedelta(days=self.maturity_days)

    @property
    def cohort(self) -> tuple[str, str, int, str, str, str]:
        return cohort_key(self.source, self.offer, self.rule_number, self.assigned_at, self.signal)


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
    def assignees(self, tenant_id: str, at: datetime) -> tuple[str, ...]: ...
    def current_service_active(self, tenant_id: str, signal: SourceSignal, at: datetime) -> bool: ...
    def conversion_matches(self, tenant_id: str, assignment: SourceAssignment, conversion: Conversion, at: datetime) -> bool: ...
    def conversion_progress(self, tenant_id: str, assignment: SourceAssignment, conversion: Conversion | None, at: datetime) -> dict[str, bool]: ...
    def commission_recipient(self, tenant_id: str, conversion_id: str) -> str | None: ...
