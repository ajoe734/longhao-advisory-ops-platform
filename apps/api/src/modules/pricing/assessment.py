"""UC-13-B internal fixed-fee forecasts. No customer data or command ports."""
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import MAX_EMAX, MIN_EMIN, Context, Decimal, Inexact, localcontext
import re
from typing import Literal, get_args


CostKind = Literal["on_renewal", "already_weighted", "contact", "shared_fixed", "other_unconditional"]
Source = Literal["verified_customer", "self_reported", "pool", "model", "unknown"]
Purpose = Literal["commercial_assessment", "other", "unknown"]

# Bound extra zero padding from compact exponents such as 1E-1000000000.
# The coefficient is already present in memory and gets its full precision.
_MAX_IMPLICIT_ZEROS = 1_000_000


def _require_label(name: str, value: str) -> None:
    if not isinstance(value, str) or not value.strip() or value != value.strip():
        raise ValueError(f"invalid {name}")


def _check_amount(amount: Decimal | None) -> None:
    # Known inputs follow Money's 14 integral and 6 fractional digits.
    if amount is not None and (
        not isinstance(amount, Decimal) or not amount.is_finite()
        or not 0 <= amount < 10**14 or amount.as_tuple().exponent < -6
    ):
        raise ValueError("expected a nonnegative Decimal amount or None")


@dataclass(frozen=True, slots=True)
class Cost:
    """One source line, classified once. Shared costs are the allocated share."""

    ref: str
    kind: CostKind
    amount: Decimal | None

    def __post_init__(self) -> None:
        _require_label("cost ref", self.ref)
        if self.kind not in get_args(CostKind):
            raise ValueError("invalid cost kind")
        _check_amount(self.amount)


@dataclass(frozen=True, slots=True, kw_only=True)
class Scenario:
    """One currency and one [start, end) service period cover every input."""

    start: date
    end: date
    currency: str
    fixed_fee: Decimal | None
    retention_probability: Decimal | None
    costs: tuple[Cost, ...]
    allocation_basis: str | None
    assumptions_version: str

    def __post_init__(self) -> None:
        if type(self.start) is not date or type(self.end) is not date or self.start >= self.end:
            raise ValueError("invalid service period")
        if not isinstance(self.currency, str) or not re.fullmatch("[A-Z]{3}", self.currency):
            raise ValueError("invalid currency")
        _check_amount(self.fixed_fee)
        q = self.retention_probability
        if q is not None and (not isinstance(q, Decimal) or not q.is_finite() or not 0 <= q <= 1):
            raise ValueError("retention probability must be a Decimal in [0, 1] or None")
        if not isinstance(self.costs, tuple) or not all(isinstance(row, Cost) for row in self.costs):
            raise ValueError("costs must be a tuple of Cost lines")
        if len({row.ref for row in self.costs}) != len(self.costs):
            raise ValueError("duplicate cost reference within a scenario")
        if self.allocation_basis is not None:
            _require_label("allocation basis", self.allocation_basis)
        _require_label("assumptions version", self.assumptions_version)


@dataclass(frozen=True, slots=True, kw_only=True)
class Evidence:
    """Source quality and permitted use only, never a performance amount."""

    as_of: datetime
    source: Source
    purpose: Purpose

    def __post_init__(self) -> None:
        if not isinstance(self.as_of, datetime) or self.as_of.utcoffset() is None:
            raise ValueError("as_of must include a time zone")
        if self.source not in get_args(Source) or self.purpose not in get_args(Purpose):
            raise ValueError("invalid evidence source or purpose")


@dataclass(frozen=True, slots=True)
class Forecast:
    scenario: Scenario
    expected_contribution: Decimal | None
    missing_inputs: tuple[str, ...]


@dataclass(frozen=True, slots=True, kw_only=True)
class Assessment:
    original: Forecast
    proposal: Forecast
    delta: Decimal | None
    evidence: Evidence
    policy_version: str
    mode: Literal["internal_simulation"] = field(default="internal_simulation", init=False)

    @property
    def customer_evidence_status(self) -> Literal["restricted", "unknown", "eligible_source"]:
        if self.evidence.purpose != "commercial_assessment":
            return "restricted"
        return "eligible_source" if self.evidence.source == "verified_customer" else "unknown"


def _forecast(scenario: Scenario) -> Forecast:
    fee, q = scenario.fixed_fee, scenario.retention_probability
    missing = []
    if fee is None:
        missing.append("fixed_fee")
    if q is None:
        missing.append("retention_probability")
    if scenario.allocation_basis is None:
        missing.append("allocation_basis")

    # A known zero needs an explicit line. An absent class is a gap.
    kinds = {row.kind for row in scenario.costs}
    if not kinds.intersection({"on_renewal", "already_weighted"}):
        missing.append("fulfilment")
    for kind in ("contact", "shared_fixed", "other_unconditional"):
        if kind not in kinds:
            missing.append(kind)

    conditional = outside_q = Decimal(0)
    for row in scenario.costs:
        if row.amount is None:
            missing.append(f"cost:{row.ref}")
        elif row.kind == "on_renewal":
            conditional += row.amount
        else:
            # Preweighted fulfilment, outreach and unconditional costs count once.
            outside_q += row.amount
    if missing:
        return Forecast(scenario, None, tuple(missing))
    return Forecast(scenario, q * (fee - conditional) - outside_q, ())


def _probability_places(q: Decimal | None) -> int:
    if q is None or q.is_zero():
        return 0
    # For 0 < q < 1, fractional places are leading zeros plus coefficient
    # digits. For q == 1 this conservatively includes the units digit.
    leading_zeros = max(0, -q.adjusted() - 1)
    return min(leading_zeros, _MAX_IMPLICIT_ZEROS) + len(q.as_tuple().digits)


def assess(*, original: Scenario, proposal: Scenario, evidence: Evidence, policy_version: str) -> Assessment:
    """Compare fixed service terms only. Versions convey no approval authority."""
    if not isinstance(original, Scenario) or not isinstance(proposal, Scenario) or not isinstance(evidence, Evidence):
        raise ValueError("expected two scenarios and evidence")
    if (original.start, original.end) != (proposal.start, proposal.end):
        raise ValueError("service period mismatch")
    if original.currency != proposal.currency:
        raise ValueError("currency mismatch")
    _require_label("policy version", policy_version)

    # Each fee or cost is Money(14+6 digits), with weight at most one.
    # Allow carries from every term on both sides and align the finer scale.
    terms = 2 + len(original.costs) + len(proposal.costs)
    places = max(_probability_places(original.retention_probability),
                 _probability_places(proposal.retention_probability))
    precision = 14 + 6 + len(str(terms)) + places
    with localcontext(Context(prec=precision, Emin=MIN_EMIN, Emax=MAX_EMAX)) as context:
        context.traps[Inexact] = True
        try:
            baseline, offer = _forecast(original), _forecast(proposal)
            delta = None
            if baseline.expected_contribution is not None and offer.expected_contribution is not None:
                delta = offer.expected_contribution - baseline.expected_contribution
        except Inexact as exc:
            raise ValueError("exact assessment exceeds decimal expansion budget") from exc
    return Assessment(original=baseline, proposal=offer, delta=delta,
                      evidence=evidence, policy_version=policy_version)
