"""UC-13-C/E fixed quotes. Pure rules for a trusted command handler.

Verified* inputs are projections of evidence already checked by the server.
Never construct them from request bodies. A digest binds content, not authority.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, replace
from datetime import UTC, date, datetime
from hashlib import sha256
import json
import re
from typing import Literal


def _labels(*values: str) -> None:
    if any(type(v) is not str or not v or v.strip() != v for v in values):
        raise ValueError("expected non-empty text")


def _instant(value: datetime) -> datetime:
    if type(value) is not datetime or value.utcoffset() is None:
        raise ValueError("expected a time zone")
    return value.astimezone(UTC)


def _normalize_times(record: object, *names: str) -> None:
    # Datetime equality can ignore fold when both values use the same zone.
    # Freeze UTC instants before comparing policies or deduplicating evidence.
    for name in names:
        object.__setattr__(record, name, _instant(getattr(record, name)))


@dataclass(frozen=True, slots=True, kw_only=True)
class FixedTerms:
    """One service, with a fixed Money amount per billing interval."""

    service_code: str
    service_scope: str
    offer_version: str
    package_version_id: str
    tax_mapping_version: str
    amount: str
    currency: str
    billing_interval: Literal["month", "year", "one_time"]
    service_start: date
    service_end: date
    relationship: Literal["parallel", "replace", "next_term"]
    start_condition: str
    withdrawal_condition: str
    valid_from: datetime
    valid_until: datetime

    def __post_init__(self) -> None:
        _labels(self.service_code, self.service_scope, self.offer_version, self.package_version_id,
                self.tax_mapping_version, self.start_condition, self.withdrawal_condition,
                self.billing_interval, self.relationship, self.amount, self.currency)
        if len(self.service_code) > 80 or max(len(self.offer_version), len(self.tax_mapping_version)) > 40:
            raise ValueError("invalid service or version")
        if not re.fullmatch(r"(?:0|[1-9][0-9]{0,13})(?:\.[0-9]{1,6})?", self.amount):
            raise ValueError("invalid fixed amount")
        if not re.fullmatch("[A-Z]{3}", self.currency):
            raise ValueError("invalid currency")
        if self.billing_interval not in ("month", "year", "one_time"):
            raise ValueError("invalid billing interval")
        if self.relationship not in ("parallel", "replace", "next_term"):
            raise ValueError("invalid contract relationship")
        if (type(self.service_start) is not date or type(self.service_end) is not date
                or self.service_start >= self.service_end):
            raise ValueError("invalid service period")
        _normalize_times(self, "valid_from", "valid_until")
        if self.valid_from >= self.valid_until:
            raise ValueError("invalid quote validity")


@dataclass(frozen=True, slots=True, kw_only=True)
class VerifiedPolicy:
    """Current company authorization for individual quotes on this offer. None means trial only."""

    tenant_id: str
    service_code: str
    offer_version: str
    version: int
    evidence_id: str
    effective_from: datetime
    valid_until: datetime

    def __post_init__(self) -> None:
        _labels(self.tenant_id, self.service_code, self.offer_version, self.evidence_id)
        if type(self.version) is not int or self.version < 1:
            raise ValueError("invalid policy version")
        _normalize_times(self, "effective_from", "valid_until")
        if self.effective_from >= self.valid_until:
            raise ValueError("invalid policy validity")

    def active(self, now: datetime) -> bool:
        return self.effective_from <= _instant(now) < self.valid_until


@dataclass(frozen=True, slots=True, kw_only=True)
class QuoteVersion:
    tenant_id: str
    customer_id: str
    opportunity_id: str
    preceding_contract_id: str
    quote_id: str
    number: int
    terms: FixedTerms
    policy: VerifiedPolicy | None
    created_at: datetime

    def __post_init__(self) -> None:
        _labels(self.tenant_id, self.customer_id, self.opportunity_id, self.preceding_contract_id, self.quote_id)
        if type(self.number) is not int or self.number < 1 or type(self.terms) is not FixedTerms:
            raise ValueError("invalid quote version")
        _normalize_times(self, "created_at")
        if self.created_at >= self.terms.valid_until:
            raise ValueError("quote already expired")
        p = self.policy
        if p is not None and (
            type(p) is not VerifiedPolicy or not p.active(self.created_at)
            or (p.tenant_id, p.service_code, p.offer_version)
            != (self.tenant_id, self.terms.service_code, self.terms.offer_version)
        ):
            raise ValueError("invalid policy for this offer")

    @property
    def digest(self) -> str:
        """Internal identity includes the recipient, source opportunity, policy and every condition."""
        payload = json.dumps(asdict(self), sort_keys=True, separators=(",", ":"), default=lambda d: d.isoformat())
        return sha256(payload.encode()).hexdigest()


@dataclass(frozen=True, slots=True, kw_only=True)
class VerifiedReview:
    """Server-verified human decision and authorization for this exact snapshot."""

    quote_digest: str
    evidence_id: str
    actor_id: str
    authority_ref: str
    action: Literal["approve", "return", "withdraw"]
    decided_at: datetime
    reason: str | None = None

    def __post_init__(self) -> None:
        _labels(self.quote_digest, self.evidence_id, self.actor_id, self.authority_ref, self.action)
        _normalize_times(self, "decided_at")
        if self.action not in ("approve", "return", "withdraw"):
            raise ValueError("invalid review decision")
        if self.action != "approve" or self.reason is not None:
            _labels(self.reason)


@dataclass(frozen=True, slots=True, kw_only=True)
class VerifiedReceipt:
    """One verified observation. A lookup supplies its own immutable evidence ID."""

    tenant_id: str
    customer_id: str
    quote_digest: str
    approval_id: str
    evidence_id: str
    outcome: Literal["sent", "delivered", "read", "unknown", "accepted", "rejected"]
    occurred_at: datetime

    def __post_init__(self) -> None:
        _labels(self.tenant_id, self.customer_id, self.quote_digest, self.approval_id,
                self.evidence_id, self.outcome)
        _normalize_times(self, "occurred_at")
        if self.outcome not in ("sent", "delivered", "read", "unknown", "accepted", "rejected"):
            raise ValueError("invalid receipt outcome")


@dataclass(frozen=True, slots=True, kw_only=True)
class PlanEvidence:
    """The approved plan version and capacity reading that allowed the latest sale step."""

    plan_digest: str
    plan_version: int
    reading_id: str

    def __post_init__(self) -> None:
        _labels(self.plan_digest, self.reading_id)
        if type(self.plan_version) is not int or self.plan_version < 1:
            raise ValueError("invalid plan evidence")


@dataclass(frozen=True, slots=True)
class AcceptedQuote:
    """Evidence for UC-04 to recheck against the current quote, never a contract."""

    snapshot: QuoteVersion
    approval: VerifiedReview
    consent: VerifiedReceipt


@dataclass(frozen=True, slots=True, kw_only=True)
class Quote:
    """Current version only. The handler archives earlier snapshots and CASes version on every write."""

    snapshot: QuoteVersion
    version: int
    updated_at: datetime
    review: VerifiedReview | None = None
    withdrawal: VerifiedReview | None = None
    receipts: tuple[VerifiedReceipt, ...] = ()
    plan: PlanEvidence | None = None  # None only for rows stored before the plan was checked

    def __post_init__(self) -> None:
        q = self.snapshot
        if type(q) is not QuoteVersion or type(self.version) is not int or self.version < q.number:
            raise ValueError("invalid quote state")
        _normalize_times(self, "updated_at")
        created, updated = q.created_at, self.updated_at
        if updated < created or type(self.receipts) is not tuple or type(self.plan) not in (PlanEvidence, type(None)):
            raise ValueError("invalid quote history")
        if self.review is not None:
            r = self.review
            if (type(r) is not VerifiedReview or r.action == "withdraw" or r.quote_digest != q.digest
                    or not created <= r.decided_at <= updated
                    or q.policy is None or not q.policy.active(r.decided_at)
                    or r.decided_at >= q.terms.valid_until):
                raise ValueError("invalid review for this version")
        if self.withdrawal is not None:
            w = self.withdrawal
            if (type(w) is not VerifiedReview or w.action != "withdraw" or w.quote_digest != q.digest
                    or not created <= w.decided_at <= updated
                    or (self.review and (self.review.action != "approve"
                                         or self.review.evidence_id == w.evidence_id))):
                raise ValueError("invalid withdrawal for this version")
        if self.receipts:
            if self.review is None or self.review.action != "approve":
                raise ValueError("approval required")
            digest = q.digest
            earliest = max(self.review.decided_at, q.terms.valid_from)
            for receipt in self.receipts:
                if (type(receipt) is not VerifiedReceipt or receipt.quote_digest != digest
                        or receipt.tenant_id != q.tenant_id or receipt.customer_id != q.customer_id
                        or receipt.approval_id != self.review.evidence_id
                        or not earliest <= receipt.occurred_at <= updated
                        or receipt.occurred_at >= q.terms.valid_until
                        or not q.policy.active(receipt.occurred_at)):
                    raise ValueError("invalid receipt for this approval")

    def _check(self, expected_version: int, now: datetime) -> None:
        if type(expected_version) is not int or expected_version != self.version:
            raise ValueError("stale quote version")
        if _instant(now) < self.updated_at:
            raise ValueError("clock precedes quote state")

    def revise(self, *, expected_version: int, terms: FixedTerms,
               policy: VerifiedPolicy | None, now: datetime) -> Quote:
        self._check(expected_version, now)
        q = replace(self.snapshot, number=self.snapshot.number + 1, terms=terms, policy=policy, created_at=now)
        return Quote(snapshot=q, version=self.version + 1, updated_at=now)

    def _decision(self) -> VerifiedReceipt | None:
        # Do not count a read or delivery as consent. An unresolved lookup blocks
        # handoff until a new verified observation resolves it on this version.
        return next((r for r in reversed(self.receipts)
                     if r.outcome in ("accepted", "rejected", "unknown")), None)

    def status(self, *, now: datetime, policy: VerifiedPolicy | None) -> str:
        self._check(self.version, now)
        q = self.snapshot
        if self.withdrawal:
            return "withdrawn"
        if self.review and self.review.action == "return":
            return "returned"
        if q.policy is None:
            return "internal_simulation"
        outcomes = {r.outcome for r in self.receipts}
        if ({"accepted", "rejected"} <= outcomes
                or len({r.evidence_id for r in self.receipts}) != len(self.receipts)):
            return "conflict"
        if "rejected" in outcomes:
            return "rejected"
        if _instant(now) >= q.terms.valid_until:
            return "expired"
        if type(policy) is not VerifiedPolicy or policy != q.policy or not policy.active(now):
            return "policy_unavailable"
        if self.review is None:
            return "pending_approval"
        if _instant(now) < q.terms.valid_from:
            return "scheduled"
        decision = self._decision()
        return decision.outcome if decision else "awaiting_customer"

    def decide(self, evidence: VerifiedReview, *, expected_version: int, now: datetime,
               policy: VerifiedPolicy | None) -> Quote:
        self._check(expected_version, now)
        if type(evidence) is not VerifiedReview:
            raise ValueError("verified review required")
        if evidence in (self.review, self.withdrawal):
            return self
        state = self.status(now=now, policy=policy)
        if evidence.action == "withdraw":
            if state in ("withdrawn", "returned", "rejected", "expired", "conflict"):
                raise ValueError("closed quote")
            if evidence.decided_at < self.updated_at:
                raise ValueError("withdrawal precedes current state")
            return replace(self, withdrawal=evidence, version=self.version + 1, updated_at=now)
        if state != "pending_approval":
            raise ValueError("quote is not pending approval")
        return replace(self, review=evidence, version=self.version + 1, updated_at=now)

    def customer_preview(self, *, now: datetime, policy: VerifiedPolicy | None) -> dict:
        if self.status(now=now, policy=policy) != "awaiting_customer":
            raise ValueError("quote is not available for presentation")
        q, t = self.snapshot, self.snapshot.terms
        return {
            "quote_id": q.quote_id, "version": q.number,
            "service_code": t.service_code, "service_scope": t.service_scope,
            "fixed_price": {"amount": t.amount, "currency": t.currency},
            "billing_interval": t.billing_interval, "relationship": t.relationship,
            "service_start": t.service_start.isoformat(), "service_end": t.service_end.isoformat(),
            "start_condition": t.start_condition, "withdrawal_condition": t.withdrawal_condition,
            "valid_from": t.valid_from.isoformat(), "valid_until": t.valid_until.isoformat(),
        }

    def receive(self, receipt: VerifiedReceipt, *, expected_version: int, now: datetime,
                policy: VerifiedPolicy | None) -> Quote:
        self._check(expected_version, now)
        if type(receipt) is not VerifiedReceipt:
            raise ValueError("verified receipt required")
        if receipt in self.receipts:
            return self
        # Keep contradictory decisions as evidence. First/last writer must not win.
        if self.status(now=now, policy=policy) not in ("awaiting_customer", "unknown", "accepted", "rejected"):
            raise ValueError("quote cannot receive decisions")
        return replace(self, receipts=(*self.receipts, receipt), version=self.version + 1, updated_at=now)

    def accepted_for_application(self, *, expected_version: int, now: datetime,
                                 policy: VerifiedPolicy | None) -> AcceptedQuote | None:
        self._check(expected_version, now)
        if self.status(now=now, policy=policy) != "accepted":
            return None
        return AcceptedQuote(self.snapshot, self.review, self._decision())
