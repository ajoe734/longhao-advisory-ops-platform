"""UC03 matching inputs are versioned projections owned by upstream modules."""
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol


@dataclass(frozen=True)
class Profile:
    reference: str
    version: str
    state: str
    valid_until: datetime | None
    allowed_risks: frozenset[str]
    qualifications: frozenset[str]
    restricted_markets: frozenset[str]
    assessed_services: frozenset[str]
    # Customer statements kept by M03. None means the customer has not answered.
    horizon_months: int | None = None
    liquidity_need: str | None = None
    preferred_risk: str | None = None
    risk_tolerance: str | None = None
    updated_at: datetime | None = None
    assessed_at: datetime | None = None
    # Services a denial covers. None means it cannot be tied to single services, so it covers all of them.
    denied_services: frozenset[str] | None = None


@dataclass(frozen=True)
class Listing:
    portfolio_ref: str
    listing_version: int
    name: str
    market: str
    risk_level: str
    risk_as_of: datetime
    description_version: str
    description: str
    state: str = "approved"
    # Product requirements stated by the catalog owner. None means the listing states none.
    min_horizon_months: int | None = None
    liquidity_needs: frozenset[str] | None = None


@dataclass(frozen=True)
class Offer:
    portfolio_ref: str
    listing_version: int
    offer_version: str
    package_version_id: str
    service_code: str
    billing_interval: str
    amount: str
    currency: str
    tax_mapping_version: str
    valid_from: datetime
    valid_until: datetime
    service_name: str
    term_months: int
    qualifications: frozenset[str]


@dataclass(frozen=True)
class Inputs:
    exists: bool
    profile: Profile | None
    listings: tuple[Listing, ...] | None
    offers: tuple[Offer, ...] | None


# What a website correction must ask for to change this evaluation. ``answers_version`` is the whole
# questionnaire, the only answer field the M01 receipt screen offers today.
ANSWER_FIELDS = frozenset({
    "answers_version", "risk_tolerance", "investment_experience_years", "investment_horizon_months", "liquidity_need",
    "preferred_risk",
})


@dataclass(frozen=True)
class WebsiteCorrection:
    """One request asking the customer to correct something on the website."""

    reference: str
    status: str
    requested_fields: tuple[str, ...]
    requested_at: datetime
    last_reply_at: datetime | None

    @property
    def related(self) -> bool:
        return not ANSWER_FIELDS.isdisjoint(self.requested_fields)


class MatchingInputs(Protocol):
    """Optional: ``website_corrections(tenant_id, customer_id)`` returns the correction requests,
    newest first. Without it the correction status is reported as unknown.
    """

    def read(self, tenant_id: str, customer_id: str) -> Inputs: ...

    def subscribed_portfolios(self, tenant_id: str, handoff_id: str) -> frozenset[str]: ...
