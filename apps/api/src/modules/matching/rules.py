"""Deterministic synthetic UC03 rules. Production policy values require approval."""
from collections import Counter
from dataclasses import asdict, dataclass, field, replace
from hashlib import sha256
import json
from datetime import datetime, timedelta, timezone

from .domain import Inputs, Listing, Offer, Profile

RULE_VERSION = "synthetic-match-v1"
RISK_ORDER = {"low": 0, "moderate": 1, "high": 2, "very_high": 3}
RISK_MAX_AGE = timedelta(days=30)


@dataclass(frozen=True)
class Candidate:
    listing: Listing
    state: str
    reason: str
    offer: Offer | None = None

    def to_api(self, *, staff=False):
        listing = self.listing
        # Kept with the listing as evaluated, so a historical run shows what the model required then.
        requirements = {
            "min_horizon_months": listing.min_horizon_months,
            "liquidity_needs": None if listing.liquidity_needs is None else sorted(listing.liquidity_needs),
        } if staff else {}
        return requirements | {
            "portfolio_ref": listing.portfolio_ref, "listing_version": listing.listing_version,
            "name": listing.name, "market": listing.market, "risk_level": listing.risk_level,
            "risk_as_of": listing.risk_as_of.isoformat().replace("+00:00", "Z"),
            "description_version": listing.description_version, "description": listing.description,
            "state": self.state, "reason": self.reason,
            "offer": None if self.offer is None else {
                "offer_version": self.offer.offer_version, "billing_interval": self.offer.billing_interval,
                "service_name": self.offer.service_name, "term_months": self.offer.term_months,
                "amount": self.offer.amount, "currency": self.offer.currency,
            },
        }


@dataclass(frozen=True)
class Decision:
    state: str
    reason: str
    assessment_ref: str | None
    profile_version: str | None
    candidates: tuple[Candidate, ...]
    rule_version: str = RULE_VERSION
    valid_evaluation: bool = False
    source_digest: str = ""
    profile_valid_until: datetime | None = None
    # The answers and approved limits this run used. The Profile version already tells two assessments apart.
    profile: Profile | None = field(default=None, compare=False)

    @property
    def eligible(self):
        return {row.listing.portfolio_ref: row for row in self.candidates if row.state == "eligible"}

    def denies(self, services) -> bool:
        """Whether a denied suitability covers any of these services. Unknown services count as covered."""
        denied = self.profile.denied_services if self.profile is not None else None
        if denied is None or not services:
            return True
        return not {code.strip().lower() for code in denied}.isdisjoint(code.strip().lower() for code in services)


def _canonical_input(value):
    if isinstance(value, frozenset):
        return sorted(value)
    if isinstance(value, datetime):
        if value.utcoffset() is None:
            raise TypeError("Matching timestamps must be timezone-aware")
        return value.astimezone(timezone.utc).isoformat()
    raise TypeError(f"Unsupported matching input type {type(value).__name__}")


# Added after the first saved evaluations. Left out while empty so their digests stay comparable.
_OPTIONAL_INPUTS = (
    "horizon_months", "liquidity_need", "preferred_risk", "risk_tolerance", "denied_services", "min_horizon_months",
    "liquidity_needs",
)


def _stated(row):
    return {name: value for name, value in row.items() if value is not None or name not in _OPTIONAL_INPUTS}


def evaluate(inputs: Inputs, now: datetime) -> Decision:
    payload = asdict(inputs)
    if payload["profile"] is not None:
        payload["profile"].pop("updated_at")
        payload["profile"].pop("assessed_at")
        payload["profile"] = _stated(payload["profile"])
    for source in ("listings", "offers"):
        if payload[source] is not None:
            payload[source] = sorted(
                json.dumps(_stated(row), default=_canonical_input, sort_keys=True) for row in payload[source]
            )
    canonical = json.dumps(payload, default=_canonical_input, sort_keys=True)
    stamp = sha256(canonical.encode()).hexdigest()
    return replace(
        _evaluate(inputs, now), source_digest=stamp,
        profile_valid_until=inputs.profile.valid_until if inputs.profile is not None else None,
        profile=inputs.profile,
    )


def _customer_limit(profile, listing):
    """Compare the customer's own statements with the requirements the catalog owner published."""
    if listing.min_horizon_months is not None:
        if profile.horizon_months is None:
            return "needs_review", "horizon_not_provided"
        if profile.horizon_months < listing.min_horizon_months:
            return "excluded", "horizon_too_short"
    if listing.liquidity_needs is not None:
        if profile.liquidity_need is None:
            return "needs_review", "liquidity_not_provided"
        if profile.liquidity_need not in listing.liquidity_needs:
            return "excluded", "liquidity_mismatch"
    return None


def _evaluate(inputs: Inputs, now: datetime) -> Decision:
    profile = inputs.profile
    assessment_ref = profile.reference if profile else None
    version = profile.version if profile else None
    if profile and profile.state == "kyc_denied":
        return Decision("no_match", "suitability_denied", assessment_ref, version, ())
    if profile is None or profile.state not in {"suitable", "not_suitable"}:
        return Decision("needs_review", "profile_incomplete", assessment_ref, version, ())
    if profile.valid_until is None or profile.valid_until <= now or (
        profile.state == "suitable" and not profile.allowed_risks
    ):
        return Decision("needs_review", "profile_expired_or_incomplete", assessment_ref, version, ())
    if profile.state == "not_suitable":
        return Decision("no_match", "suitability_denied", assessment_ref, version, (), valid_evaluation=True)
    if inputs.listings is None or inputs.offers is None:
        return Decision("needs_review", "source_unavailable", assessment_ref, version, ())
    if any(count != 1 for count in Counter(row.portfolio_ref for row in inputs.listings).values()):
        return Decision("needs_review", "ambiguous_listing", assessment_ref, version, ())

    offers = {}
    for row in inputs.offers:
        offers.setdefault((row.portfolio_ref, row.listing_version), []).append(row)

    candidates = []
    for listing in inputs.listings:
        if listing.state != "approved":
            candidates.append(Candidate(listing, "excluded", "listing_unavailable"))
        elif listing.risk_level not in RISK_ORDER or not now - RISK_MAX_AGE <= listing.risk_as_of <= now:
            candidates.append(Candidate(listing, "needs_review", "risk_snapshot_unavailable"))
        elif listing.market in profile.restricted_markets:
            candidates.append(Candidate(listing, "excluded", "market_restricted"))
        elif listing.risk_level not in profile.allowed_risks:
            candidates.append(Candidate(listing, "excluded", "risk_outside_profile"))
        elif limit := _customer_limit(profile, listing):
            candidates.append(Candidate(listing, *limit))
        else:
            active = [
                offer for offer in offers.get((listing.portfolio_ref, listing.listing_version), ())
                if offer.valid_from <= now < offer.valid_until
            ]
            if len(active) != 1:
                candidates.append(Candidate(listing, "needs_review", "fixed_offer_unavailable"))
            elif active[0].service_code not in profile.assessed_services:
                candidates.append(Candidate(listing, "needs_review", "service_not_assessed"))
            elif not active[0].qualifications <= profile.qualifications:
                candidates.append(Candidate(listing, "excluded", "qualification_required"))
            else:
                candidates.append(Candidate(listing, "eligible", "meets_versioned_rules", active[0]))

    order = {"eligible": 0, "needs_review": 1, "excluded": 2}
    # The stated preference only orders models that already passed every requirement.
    candidates.sort(key=lambda row: (
        order[row.state], row.state == "eligible" and profile.preferred_risk is not None
        and row.listing.risk_level != profile.preferred_risk,
        RISK_ORDER.get(row.listing.risk_level, len(RISK_ORDER)), row.listing.portfolio_ref,
    ))
    states = {row.state for row in candidates}
    if "eligible" in states:
        return Decision("eligible", "eligible_listings", assessment_ref, version, tuple(candidates), valid_evaluation=True)
    if "needs_review" in states:
        return Decision("needs_review", "clarification_required", assessment_ref, version, tuple(candidates))
    return Decision("no_match", "no_eligible_listing", assessment_ref, version, tuple(candidates), valid_evaluation=True)
