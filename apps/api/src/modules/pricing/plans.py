"""UC-13-A service plan versions. Pure rules for a trusted command handler.

Verified* inputs are projections of evidence already checked by the server.
Never construct them from request bodies. A digest binds content, not authority.
Unset terms stay None and are reported as gaps. Nothing here supplies a price,
an authorization band or a capacity threshold.
"""
from __future__ import annotations

from calendar import monthrange
from dataclasses import asdict, dataclass, replace
from datetime import MAXYEAR, date, datetime
from decimal import Decimal
from hashlib import sha256
import json
import re
from typing import Literal, get_args

from .quotes import FixedTerms, _instant, _labels, _normalize_times


BasisKind = Literal["fee", "cost", "capacity", "contract"]
CostCategory = Literal["labor", "shared_research", "data", "platform"]
_AMOUNT = r"(?:0|[1-9][0-9]{0,13})(?:\.[0-9]{1,6})?"

# Every term belongs to one part, except the version's own labels and dates.
_PARTS = {
    "service": ("service_scope", "frequency", "service_hours", "response_scope", "response_time"),
    "suitability": ("suitability_requirement", "required_data"),
    "fee": ("amount", "currency", "billing_interval", "tax_mapping_version"),
    "cost": ("costs",),
    "capacity": ("capacity_unit", "capacity_limit", "capacity_source_ref", "waitlist_rule", "suspension_condition"),
    "contract": ("package_version_id", "contract_template_ref", "term_months", "contract_start_condition",
                 "payment_condition", "activation_condition", "relationship", "relationship_terms",
                 "consent_method"),
}
# Fee, cost and capacity were assessed for one service content. Changing that
# content voids them. A price change voids only the fee evidence.
_BASIS_PARTS = {"fee": ("service", "fee"), "cost": ("service", "cost"),
                "capacity": ("service", "capacity"), "contract": ("contract",)}
_TEXT = {name for names in _PARTS.values() for name in names} - {"costs", "capacity_limit", "term_months"}


class PlanBlocked(ValueError):
    """A stable code and its exact items, for the handler to show without guessing."""

    def __init__(self, code: str, *items: str) -> None:
        super().__init__(f"{code}: {', '.join(items)}" if items else code)
        self.code, self.items = code, items


def _digest(value: object) -> str:
    payload = json.dumps(value, sort_keys=True, separators=(",", ":"), default=lambda d: d.isoformat())
    return sha256(payload.encode()).hexdigest()


def _count(value: object, minimum: int) -> None:
    if type(value) is not int or value < minimum:
        raise ValueError("expected a whole number in range")


def _tuple_of(values: object, kind: type) -> None:
    if type(values) is not tuple or any(type(v) is not kind for v in values):
        raise ValueError(f"expected a tuple of {kind.__name__}")


def _months_after(start: date, months: int) -> date | None:
    year, month = divmod(start.year * 12 + start.month - 1 + months, 12)
    return None if year > MAXYEAR else date(year, month + 1, min(start.day, monthrange(year, month + 1)[1]))


@dataclass(frozen=True, slots=True, kw_only=True)
class CostItem:
    """One source line. Shared research states the allocated share, never the full amount."""

    category: CostCategory
    amount: str
    currency: str
    source_ref: str
    allocation_ref: str | None = None

    def __post_init__(self) -> None:
        _labels(self.category, self.amount, self.currency, self.source_ref)
        if self.allocation_ref is not None:
            _labels(self.allocation_ref)
        if (self.category not in get_args(CostCategory) or not re.fullmatch(_AMOUNT, self.amount)
                or not re.fullmatch("[A-Z]{3}", self.currency)):
            raise ValueError("invalid cost item")


@dataclass(frozen=True, slots=True, kw_only=True)
class PlanTerms:
    """Service content and conditions. None means not decided, never a default."""

    name: str
    service_code: str
    offer_version: str
    service_scope: str | None = None
    frequency: str | None = None
    service_hours: str | None = None
    response_scope: str | None = None
    response_time: str | None = None
    suitability_requirement: str | None = None
    required_data: str | None = None
    amount: str | None = None
    currency: str | None = None
    billing_interval: Literal["month", "year", "one_time"] | None = None
    tax_mapping_version: str | None = None
    costs: tuple[CostItem, ...] = ()
    capacity_unit: str | None = None
    capacity_limit: int | None = None
    capacity_source_ref: str | None = None
    waitlist_rule: str | None = None
    suspension_condition: str | None = None
    package_version_id: str | None = None
    contract_template_ref: str | None = None
    term_months: int | None = None
    contract_start_condition: str | None = None
    payment_condition: str | None = None
    activation_condition: str | None = None
    relationship: Literal["parallel", "replace", "next_term"] | None = None
    relationship_terms: str | None = None
    consent_method: str | None = None
    effective_from: datetime | None = None
    valid_until: datetime | None = None

    def __post_init__(self) -> None:
        _labels(self.name, self.service_code, self.offer_version,
                *(v for v in (getattr(self, name) for name in sorted(_TEXT)) if v is not None))
        # Same limits as FixedTerms, so an approved plan can always be quoted.
        if len(self.service_code) > 80 or max(len(self.offer_version), len(self.tax_mapping_version or "")) > 40:
            raise ValueError("invalid service or version")
        if self.amount is not None and not re.fullmatch(_AMOUNT, self.amount):
            raise ValueError("invalid fixed amount")
        if self.currency is not None and not re.fullmatch("[A-Z]{3}", self.currency):
            raise ValueError("invalid currency")
        if self.billing_interval not in (None, "month", "year", "one_time"):
            raise ValueError("invalid billing interval")
        if self.relationship not in (None, "parallel", "replace", "next_term"):
            raise ValueError("invalid contract relationship")
        for value in (self.capacity_limit, self.term_months):
            if value is not None:
                _count(value, 1)
        _tuple_of(self.costs, CostItem)
        # A source counted under two categories would charge its full amount twice.
        for key in ("category", "source_ref"):
            if len({getattr(c, key) for c in self.costs}) != len(self.costs):
                raise ValueError("cost counted twice")
        object.__setattr__(self, "costs", tuple(sorted(self.costs, key=lambda c: c.category)))
        _normalize_times(self, *(n for n in ("effective_from", "valid_until") if getattr(self, n) is not None))
        if self.effective_from and self.valid_until and self.effective_from >= self.valid_until:
            raise ValueError("invalid plan validity")

    def part(self, name: str) -> dict:
        values = asdict(self)
        return {field: values[field] for field in _PARTS[name]}

    def basis_digest(self, kind: BasisKind) -> str:
        """What a fee, cost, capacity or contract approval was given for."""
        return _digest({"service_code": self.service_code, "kind": kind,
                        **{name: self.part(name) for name in _BASIS_PARTS[kind]}})

    def missing(self) -> tuple[str, ...]:
        names = [n for part in _PARTS.values() for n in part if n != "costs"] + ["effective_from", "valid_until"]
        gaps = [name for name in names if getattr(self, name) is None]
        found = {c.category: c for c in self.costs}
        gaps += [f"cost.{category}" for category in get_args(CostCategory) if category not in found]
        shared = found.get("shared_research")
        if shared and shared.allocation_ref is None:
            gaps.append("cost.shared_research.allocation")
        return tuple(gaps)


@dataclass(frozen=True, slots=True, kw_only=True)
class VerifiedBasis:
    """Server-verified approval of one basis, bound to the content it was given for."""

    tenant_id: str
    plan_id: str
    kind: BasisKind
    content_digest: str
    evidence_id: str
    authority_ref: str
    effective_from: datetime
    valid_until: datetime

    def __post_init__(self) -> None:
        _labels(self.tenant_id, self.plan_id, self.kind, self.content_digest, self.evidence_id, self.authority_ref)
        if self.kind not in get_args(BasisKind):
            raise ValueError("invalid basis kind")
        _normalize_times(self, "effective_from", "valid_until")
        if self.effective_from >= self.valid_until:
            raise ValueError("invalid basis validity")


@dataclass(frozen=True, slots=True, kw_only=True)
class PlanVersion:
    tenant_id: str
    plan_id: str
    number: int
    terms: PlanTerms
    bases: tuple[VerifiedBasis, ...]
    makers: tuple[str, ...]
    created_at: datetime

    def __post_init__(self) -> None:
        _labels(self.tenant_id, self.plan_id)
        _count(self.number, 1)
        if type(self.terms) is not PlanTerms:
            raise ValueError("invalid plan version")
        _tuple_of(self.bases, VerifiedBasis)
        _tuple_of(self.makers, str)
        _labels(*self.makers)
        if not self.makers or len({b.kind for b in self.bases}) != len(self.bases):
            raise ValueError("invalid makers or duplicate basis")
        if any((b.tenant_id, b.plan_id) != (self.tenant_id, self.plan_id) for b in self.bases):
            raise ValueError("basis belongs to another plan")
        # Input order must not change the identity of the same content.
        object.__setattr__(self, "bases", tuple(sorted(self.bases, key=lambda b: b.kind)))
        object.__setattr__(self, "makers", tuple(sorted(set(self.makers))))
        _normalize_times(self, "created_at")

    @property
    def digest(self) -> str:
        """Internal identity includes the makers, every term and the evidence behind it."""
        return _digest(asdict(self))

    def gaps(self, at: datetime) -> tuple[str, ...]:
        """Exact items keeping this content in draft: missing terms, then unapproved bases."""
        # Evidence that lapses before the effective date could never support a sale.
        first, last = _instant(at), max(_instant(at), self.terms.effective_from or _instant(at))
        approved = {b.kind for b in self.bases if b.content_digest == self.terms.basis_digest(b.kind)
                    and b.effective_from <= first and last < b.valid_until}
        return (*self.terms.missing(), *(f"approval.{k}" for k in get_args(BasisKind) if k not in approved))


@dataclass(frozen=True, slots=True, kw_only=True)
class VerifiedDecision:
    """Server-verified human decision and authorization for one exact version digest."""

    version_digest: str
    evidence_id: str
    actor_id: str
    authority_ref: str
    action: Literal["approve", "return", "suspend", "resume"]
    decided_at: datetime
    reason: str | None = None
    suspension_id: str | None = None

    def __post_init__(self) -> None:
        _labels(self.version_digest, self.evidence_id, self.actor_id, self.authority_ref, self.action)
        _normalize_times(self, "decided_at")
        if self.action not in ("approve", "return", "suspend", "resume"):
            raise ValueError("invalid plan decision")
        if self.action != "approve" or self.reason is not None:
            _labels(self.reason)
        if self.action == "resume":
            _labels(self.suspension_id)
        elif self.suspension_id is not None:
            raise ValueError("only a resumption names a suspension")


@dataclass(frozen=True, slots=True, kw_only=True)
class VerifiedAvailability:
    """Current server reading for one version. It never outlives its own validity.

    basis_ids lists the approvals the server confirmed as still in force.
    overloaded is a verified service-quality finding, independent of the count.
    """

    tenant_id: str
    plan_id: str
    version_digest: str
    evidence_id: str
    basis_ids: tuple[str, ...]
    committed: int
    overloaded: bool
    observed_at: datetime
    valid_until: datetime
    next_available_on: date | None = None

    def __post_init__(self) -> None:
        _labels(self.tenant_id, self.plan_id, self.version_digest, self.evidence_id)
        _tuple_of(self.basis_ids, str)
        _labels(*self.basis_ids)
        _count(self.committed, 0)
        if type(self.overloaded) is not bool or type(self.next_available_on) not in (date, type(None)):
            raise ValueError("invalid availability")
        _normalize_times(self, "observed_at", "valid_until")
        if self.observed_at >= self.valid_until:
            raise ValueError("invalid availability window")


@dataclass(frozen=True, slots=True, kw_only=True)
class PlanRelease:
    """One version with its submission and decision. An approved release never changes."""

    snapshot: PlanVersion
    submitted_by: str | None = None
    submitted_at: datetime | None = None
    review: VerifiedDecision | None = None

    def __post_init__(self) -> None:
        v, r = self.snapshot, self.review
        if type(v) is not PlanVersion or (self.submitted_by is None) != (self.submitted_at is None):
            raise ValueError("invalid plan release")
        if self.submitted_at is None:
            if r is not None:
                raise ValueError("submission required")
            return
        _labels(self.submitted_by)
        _normalize_times(self, "submitted_at")
        if (self.submitted_at < v.created_at or v.gaps(self.submitted_at)
                or v.terms.effective_from < self.submitted_at):
            raise ValueError("invalid submission")
        if r is None:
            return
        if (type(r) is not VerifiedDecision or r.action not in ("approve", "return")
                or r.version_digest != v.digest or r.decided_at < self.submitted_at):
            raise ValueError("invalid review for this version")
        if r.actor_id in (*v.makers, self.submitted_by):
            raise ValueError("maker cannot review this version")
        if r.action == "approve":
            if v.terms.effective_from < r.decided_at:
                raise ValueError("effective date precedes approval")
            if gaps := v.gaps(r.decided_at):
                raise PlanBlocked("plan_incomplete", *gaps)

    @property
    def approved(self) -> bool:
        return self.review is not None and self.review.action == "approve"


@dataclass(frozen=True, slots=True)
class PlanOffer:
    """Evidence that one version may take new business now. It reserves no capacity."""

    release: PlanRelease
    availability: VerifiedAvailability
    plan_version: int
    fee_matches: bool


@dataclass(frozen=True, slots=True, kw_only=True)
class Plan:
    """All versions of one plan. The handler CASes version on every write.

    Earlier releases stay here because they remain sellable until a successor
    takes effect, and existing contracts keep referring to them afterwards.
    """

    releases: tuple[PlanRelease, ...]
    version: int
    updated_at: datetime
    controls: tuple[VerifiedDecision, ...] = ()

    def __post_init__(self) -> None:
        _tuple_of(self.releases, PlanRelease)
        _tuple_of(self.controls, VerifiedDecision)
        _normalize_times(self, "updated_at")
        if not self.releases:
            raise ValueError("invalid plan history")
        versions = [r.snapshot for r in self.releases]
        if (len({(v.tenant_id, v.plan_id, v.terms.service_code) for v in versions}) != 1
                or [v.number for v in versions] != list(range(1, len(versions) + 1))):
            raise ValueError("invalid plan history")
        if len({v.terms.offer_version for v in versions}) != len(versions):
            raise ValueError("offer version already used")
        for earlier, later in zip(self.releases, self.releases[1:]):
            if earlier.review is None or later.snapshot.created_at < earlier.review.decided_at:
                raise ValueError("earlier version still open")
        decisions = self._decisions()
        if len({d.evidence_id for d in decisions}) != len(decisions):
            raise ValueError("decision evidence already used")
        writes = len(versions) + sum(r.submitted_at is not None for r in self.releases) + len(decisions)
        _count(self.version, writes)
        times = [v.created_at for v in versions] + [d.decided_at for d in decisions]
        times += [r.submitted_at for r in self.releases if r.submitted_at]
        if max(times) > self.updated_at:
            raise ValueError("plan state precedes its evidence")
        self._check_controls()

    def _check_controls(self) -> None:
        approved = {r.snapshot.digest: r.review for r in self.releases if r.approved}
        suspensions: dict[str, VerifiedDecision] = {}
        resumed = set()
        for c in self.controls:
            review = approved.get(c.version_digest)
            if c.action not in ("suspend", "resume") or review is None or c.decided_at < review.decided_at:
                raise ValueError("invalid control for an approved version")
            if c.action == "suspend":
                suspensions[c.evidence_id] = c
                continue
            s, key = suspensions.get(c.suspension_id), (c.suspension_id, c.version_digest)
            if s is None or c.decided_at < s.decided_at or review.decided_at > s.decided_at or key in resumed:
                raise ValueError("no open suspension for this version")
            resumed.add(key)

    def _decisions(self) -> tuple[VerifiedDecision, ...]:
        return (*(r.review for r in self.releases if r.review), *self.controls)

    def _check(self, expected_version: int, now: datetime) -> None:
        if type(expected_version) is not int or expected_version != self.version:
            raise ValueError("stale plan version")
        if _instant(now) < self.updated_at:
            raise ValueError("clock precedes plan state")

    def _write(self, now: datetime, **changes: object) -> Plan:
        return replace(self, version=self.version + 1, updated_at=now, **changes)

    @classmethod
    def draft(cls, *, tenant_id: str, plan_id: str, terms: PlanTerms, bases: tuple[VerifiedBasis, ...],
              maker_id: str, now: datetime) -> Plan:
        v = PlanVersion(tenant_id=tenant_id, plan_id=plan_id, number=1, terms=terms, bases=bases,
                        makers=(maker_id,), created_at=now)
        return cls(releases=(PlanRelease(snapshot=v),), version=1, updated_at=now)

    def edit(self, *, expected_version: int, terms: PlanTerms, bases: tuple[VerifiedBasis, ...],
             maker_id: str, now: datetime) -> Plan:
        """Complete the same draft. Everyone who changed it counts as its maker."""
        self._check(expected_version, now)
        last = self.releases[-1]
        if last.submitted_at is not None:
            raise ValueError("only a draft can be edited")
        v = replace(last.snapshot, terms=terms, bases=bases, makers=(*last.snapshot.makers, maker_id), created_at=now)
        return self._write(now, releases=(*self.releases[:-1], PlanRelease(snapshot=v)))

    def revise(self, *, expected_version: int, terms: PlanTerms, bases: tuple[VerifiedBasis, ...],
               maker_id: str, now: datetime) -> Plan:
        """Open the next draft. Approved and returned versions stay as they were."""
        self._check(expected_version, now)
        last = self.releases[-1]
        if last.review is None:
            raise ValueError("earlier version still open")
        # Returned content carries its makers forward. None of them may approve it later.
        makers = (maker_id,) if last.approved else (*last.snapshot.makers, last.submitted_by, maker_id)
        v = replace(last.snapshot, number=last.snapshot.number + 1, terms=terms, bases=bases,
                    makers=makers, created_at=now)
        return self._write(now, releases=(*self.releases, PlanRelease(snapshot=v)))

    def submit(self, *, expected_version: int, actor_id: str, now: datetime) -> Plan:
        self._check(expected_version, now)
        last = self.releases[-1]
        if last.submitted_at is not None:
            raise ValueError("only a draft can be submitted")
        if gaps := last.snapshot.gaps(now):
            raise PlanBlocked("plan_incomplete", *gaps)
        if last.snapshot.terms.effective_from < _instant(now):
            raise PlanBlocked("effective_date_passed", "effective_from")
        return self._write(now, releases=(*self.releases[:-1], replace(last, submitted_by=actor_id, submitted_at=now)))

    def decide(self, evidence: VerifiedDecision, *, expected_version: int, now: datetime) -> Plan:
        self._check(expected_version, now)
        if type(evidence) is not VerifiedDecision:
            raise ValueError("verified decision required")
        if evidence in self._decisions():
            return self
        # Signed before the latest write, it cannot have considered that write. A late
        # suspension would miss a newer version. A late approval would lift a suspension.
        if evidence.decided_at < self.updated_at:
            raise ValueError("decision precedes current state")
        # Stopping new business must not depend on a live capacity or price reading.
        if evidence.action in ("suspend", "resume"):
            return self._write(now, controls=(*self.controls, evidence))
        last = self.releases[-1]
        if last.submitted_at is None or last.review is not None:
            raise ValueError("plan is not pending approval")
        if evidence.action == "approve" and (gaps := last.snapshot.gaps(now)):
            raise PlanBlocked("plan_incomplete", *gaps)
        return self._write(now, releases=(*self.releases[:-1], replace(last, review=evidence)))

    def release(self, number: int) -> PlanRelease:
        _count(number, 1)
        if number > len(self.releases):
            raise ValueError("unknown plan version")
        return self.releases[number - 1]

    def contracted(self, version_digest: str) -> PlanRelease:
        """The approved original behind an existing contract, whatever new business may do now."""
        found = next((r for r in self.releases if r.approved and r.snapshot.digest == version_digest), None)
        if found is None:
            raise ValueError("unknown approved version")
        return found

    def current(self, now: datetime) -> PlanRelease | None:
        """Latest approved version already in effect. An expired one never revives its predecessor."""
        self._check(self.version, now)
        return next((r for r in reversed(self.releases)
                     if r.approved and r.snapshot.terms.effective_from <= _instant(now)), None)

    def changed_parts(self, number: int) -> tuple[str, ...]:
        """Parts that differ from the last approved predecessor. ("fee",) is a price-only revision."""
        terms = self.release(number).snapshot.terms
        before = next((r.snapshot.terms for r in reversed(self.releases[:number - 1]) if r.approved), None)
        return tuple(p for p in _PARTS if before is None or before.part(p) != terms.part(p))

    def _suspended(self, release: PlanRelease) -> bool:
        # Only an approval given after the suspension, or a resumption for this
        # exact version, reopens it. A version already scheduled stays closed.
        lifted = {(c.suspension_id, c.version_digest) for c in self.controls if c.action == "resume"}
        return any(c.action == "suspend" and release.review.decided_at <= c.decided_at
                   and (c.evidence_id, release.snapshot.digest) not in lifted for c in self.controls)

    def reads(self, number: int, availability: VerifiedAvailability | None, now: datetime) -> bool:
        """Whether this reading is current and about this exact version. Otherwise show none of its numbers."""
        v, a, at = self.release(number).snapshot, availability, _instant(now)
        return (type(a) is VerifiedAvailability and not v.gaps(at)
                and (a.tenant_id, a.plan_id, a.version_digest) == (v.tenant_id, v.plan_id, v.digest)
                and sorted(a.basis_ids) == sorted(b.evidence_id for b in v.bases)
                and a.observed_at <= at < a.valid_until)

    def status(self, number: int, *, now: datetime, availability: VerifiedAvailability | None) -> str:
        self._check(self.version, now)
        release, at = self.release(number), _instant(now)
        if release.submitted_at is None:
            return "draft"
        if release.review is None:
            return "pending_approval"
        if not release.approved:
            return "returned"
        v, current = release.snapshot, self.current(now)
        if current and current.snapshot.number > number:
            return "superseded"
        if at >= v.terms.valid_until:
            return "expired"
        if self._suspended(release):
            return "suspended"
        if at < v.terms.effective_from:
            return "scheduled"
        if not self.reads(number, availability, now):
            return "source_unavailable"
        if availability.overloaded or availability.committed >= v.terms.capacity_limit:
            return "capacity_insufficient"
        return "effective"

    def offer(self, terms: FixedTerms, *, now: datetime, availability: VerifiedAvailability | None) -> PlanOffer:
        """Gate for a new quote or a new application. Raises PlanBlocked with the exact reason."""
        if type(terms) is not FixedTerms:
            raise ValueError("fixed terms required")
        release = self.current(now)
        if release is None:
            raise PlanBlocked("not_effective")
        state = self.status(release.snapshot.number, now=now, availability=availability)
        if state != "effective":
            raise PlanBlocked(state)
        plan = release.snapshot.terms
        differs = [name for name in ("service_code", "offer_version", "package_version_id", "service_scope",
                                     "tax_mapping_version", "currency", "billing_interval", "relationship")
                   if getattr(plan, name) != getattr(terms, name)]
        if _months_after(terms.service_start, plan.term_months) != terms.service_end:
            differs.append("term_months")
        if differs:
            raise PlanBlocked("terms_mismatch", *differs)
        # An individual amount needs VerifiedPolicy. Report it, do not decide it here.
        return PlanOffer(release, availability, self.version, Decimal(terms.amount) == Decimal(plan.amount))
