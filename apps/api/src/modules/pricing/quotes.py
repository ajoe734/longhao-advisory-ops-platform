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


def _service_date(value: date | datetime | None) -> date | None:
    """Normalize a trusted service boundary to a UTC calendar date."""
    if value is None:
        return None
    if type(value) is date:
        return value
    if type(value) is datetime:
        return _instant(value).date()
    raise ValueError("invalid preceding service end")


def _parse_date(value: object, *, required: bool) -> date | None:
    if value is None:
        if required:
            raise ValueError("missing date")
        return None
    if type(value) is date:
        return value
    if type(value) is str:
        return date.fromisoformat(value)
    raise ValueError("invalid date")


PeriodStatus = Literal["aligned", "overlap", "break", "unknown"]
FeeImpactStatus = Literal["pending_approval"]
_PERIOD_KEYS = frozenset({
    "status", "relationship", "preceding_service_end", "service_start",
    "affected_start", "affected_end", "affected_days", "fee_impact",
})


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

    def document(self) -> dict:
        """The conditions a customer may see. Policy, opportunity and contract references stay inside."""
        return customer_terms(self.quote_id, self.number, self.terms)


def customer_terms(quote_id: str, number: int, t: FixedTerms) -> dict:
    return {
        "quote_id": quote_id, "version": number,
        "service_code": t.service_code, "service_scope": t.service_scope,
        "fixed_price": {"amount": t.amount, "currency": t.currency},
        "billing_interval": t.billing_interval, "relationship": t.relationship,
        "service_start": t.service_start.isoformat(), "service_end": t.service_end.isoformat(),
        "start_condition": t.start_condition, "withdrawal_condition": t.withdrawal_condition,
        "valid_from": t.valid_from.isoformat(), "valid_until": t.valid_until.isoformat(),
    }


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
    fields: tuple[str, ...] = ()  # The terms a return asks to change. Empty when only the reason says so.

    def __post_init__(self) -> None:
        _labels(self.quote_digest, self.evidence_id, self.actor_id, self.authority_ref, self.action)
        if (type(self.fields) is not tuple or len(set(self.fields)) != len(self.fields)
                or any(name not in FixedTerms.__dataclass_fields__ for name in self.fields)
                or (self.fields and self.action != "return")):
            raise ValueError("invalid returned fields")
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
    customer_reason: str | None = None

    def __post_init__(self) -> None:
        _labels(self.tenant_id, self.customer_id, self.quote_digest, self.approval_id,
                self.evidence_id, self.outcome)
        _normalize_times(self, "occurred_at")
        if self.customer_reason is not None:
            _labels(self.customer_reason)
            if self.outcome != "rejected" or len(self.customer_reason) > 500:
                raise ValueError("unexpected customer reason")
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


@dataclass(frozen=True, slots=True, kw_only=True)
class PeriodConflict:
    """Comparison between a replacement/renewal start date and the trusted preceding contract end."""

    status: PeriodStatus
    relationship: Literal["replace", "next_term"]
    preceding_service_end: date | None
    service_start: date
    affected_start: date | None = None
    affected_end: date | None = None
    affected_days: int | None = None
    fee_impact: FeeImpactStatus | None = None

    def __post_init__(self) -> None:
        if self.status not in ("aligned", "overlap", "break", "unknown"):
            raise ValueError("invalid period conflict status")
        if self.relationship not in ("replace", "next_term"):
            raise ValueError("invalid period conflict relationship")
        if type(self.service_start) is not date:
            raise ValueError("invalid service start")
        if self.preceding_service_end is not None and type(self.preceding_service_end) is not date:
            raise ValueError("invalid preceding service end")
        if self.status == "aligned":
            if (self.preceding_service_end != self.service_start
                    or self.affected_start is not None or self.affected_end is not None
                    or type(self.affected_days) is not int or self.affected_days != 0
                    or self.fee_impact is not None):
                raise ValueError("invalid aligned period record")
        elif self.status == "unknown":
            if (self.preceding_service_end is not None
                    or self.affected_start is not None or self.affected_end is not None
                    or self.affected_days is not None or self.fee_impact != "pending_approval"):
                raise ValueError("invalid unknown period record")
        else:
            if (self.preceding_service_end is None
                    or type(self.affected_start) is not date or type(self.affected_end) is not date
                    or self.affected_start >= self.affected_end
                    or type(self.affected_days) is not int
                    or self.affected_days != (self.affected_end - self.affected_start).days
                    or self.fee_impact != "pending_approval"):
                raise ValueError("invalid period conflict record")
            if self.status == "overlap" and (
                self.service_start >= self.preceding_service_end
                or self.affected_start != self.service_start
                or self.affected_end > self.preceding_service_end
            ):
                raise ValueError("invalid overlap period record")
            if self.status == "break" and (
                self.service_start <= self.preceding_service_end
                or self.affected_start != self.preceding_service_end
                or self.affected_end != self.service_start
            ):
                raise ValueError("invalid break period record")

    @classmethod
    def from_record(cls, raw: dict) -> PeriodConflict:
        if type(raw) is not dict or raw.keys() != _PERIOD_KEYS:
            raise ValueError("invalid period conflict record")
        return cls(
            status=raw["status"],
            relationship=raw["relationship"],
            preceding_service_end=_parse_date(raw["preceding_service_end"], required=False),
            service_start=_parse_date(raw["service_start"], required=True),
            affected_start=_parse_date(raw["affected_start"], required=False),
            affected_end=_parse_date(raw["affected_end"], required=False),
            affected_days=raw["affected_days"],
            fee_impact=raw["fee_impact"],
        )

    def to_api(self) -> dict:
        return {
            "status": self.status,
            "relationship": self.relationship,
            "preceding_service_end": self.preceding_service_end.isoformat() if self.preceding_service_end else None,
            "service_start": self.service_start.isoformat(),
            "affected_start": self.affected_start.isoformat() if self.affected_start else None,
            "affected_end": self.affected_end.isoformat() if self.affected_end else None,
            "affected_days": self.affected_days,
            "fee_impact": self.fee_impact,
        }


def assess_period_conflict(
    terms: FixedTerms, preceding_service_end: date | datetime | None,
) -> PeriodConflict | None:
    """Single source of truth for replacement/renewal overlap, break and unknown assessment."""
    if type(terms) is not FixedTerms:
        raise ValueError("fixed terms required")
    end = _service_date(preceding_service_end)
    if terms.relationship == "parallel":
        return None
    if end is None:
        return PeriodConflict(
            status="unknown", relationship=terms.relationship,
            preceding_service_end=None, service_start=terms.service_start,
            fee_impact="pending_approval",
        )
    if terms.service_start == end:
        return PeriodConflict(
            status="aligned", relationship=terms.relationship,
            preceding_service_end=end, service_start=terms.service_start,
            affected_days=0,
        )
    if terms.service_start < end:
        affected_end = min(terms.service_end, end)
        return PeriodConflict(
            status="overlap", relationship=terms.relationship,
            preceding_service_end=end, service_start=terms.service_start,
            affected_start=terms.service_start, affected_end=affected_end,
            affected_days=(affected_end - terms.service_start).days,
            fee_impact="pending_approval",
        )
    return PeriodConflict(
        status="break", relationship=terms.relationship,
        preceding_service_end=end, service_start=terms.service_start,
        affected_start=end, affected_end=terms.service_start,
        affected_days=(terms.service_start - end).days,
        fee_impact="pending_approval",
    )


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
    delivery_requested: bool = False
    changes: tuple[str, ...] = ()
    plan: PlanEvidence | None = None  # None only for rows stored before the plan was checked
    period_conflict: PeriodConflict | None = None  # None for parallel or rows stored before period check
    # The assessed need and source these terms rest on. None rests on the recorded need and the approved plan alone.
    assessment: str | None = None

    def __post_init__(self) -> None:
        q = self.snapshot
        if type(q) is not QuoteVersion or type(self.version) is not int or self.version < q.number:
            raise ValueError("invalid quote state")
        _normalize_times(self, "updated_at")
        if type(self.period_conflict) is dict:
            object.__setattr__(self, "period_conflict", PeriodConflict.from_record(self.period_conflict))
        if (type(self.delivery_requested) is not bool or type(self.changes) is not tuple
                or any(name not in FixedTerms.__dataclass_fields__ for name in self.changes)):
            raise ValueError("invalid delivery or revision history")
        if self.assessment is not None:
            _labels(self.assessment)
        created, updated = q.created_at, self.updated_at
        if updated < created or type(self.receipts) is not tuple or type(self.plan) not in (PlanEvidence, type(None)):
            raise ValueError("invalid quote history")
        pc = self.period_conflict
        if type(pc) not in (PeriodConflict, type(None)):
            raise ValueError("invalid period conflict")
        if pc is not None:
            if (q.terms.relationship == "parallel" or pc.relationship != q.terms.relationship
                    or pc.service_start != q.terms.service_start
                    or (pc.status == "overlap" and pc.affected_end != min(q.terms.service_end, pc.preceding_service_end))):
                raise ValueError("invalid period conflict for this version")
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
        changes = tuple(k for k, value in asdict(terms).items() if getattr(self.snapshot.terms, k) != value)
        if self.review and self.review.action == "return" and not changes:
            raise ValueError("returned terms require a change")
        if self.review and not set(self.review.fields) <= set(changes):
            raise ValueError("a returned field is unchanged")
        return Quote(snapshot=q, version=self.version + 1, updated_at=now, changes=changes)

    @property
    def consented(self) -> bool:
        return any(r.outcome == "accepted" for r in self.receipts)

    def answerable(self, now: datetime) -> bool:
        """The customer's answer to this version still counts. Withdrawal, refusal and expiry end that."""
        return (self.withdrawal is None and all(r.outcome != "rejected" for r in self.receipts)
                and _instant(now) < self.snapshot.terms.valid_until)

    def reply_unknown(self, now: datetime) -> bool:
        """An open lookup on a version the customer could still have accepted. Expiry closes it."""
        decision = self._decision()
        return decision is not None and decision.outcome == "unknown" and self.answerable(now)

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
        return self.snapshot.document()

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
