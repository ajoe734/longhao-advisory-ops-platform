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


class MatchingInputs(Protocol):
    def read(self, tenant_id: str, customer_id: str) -> Inputs: ...

    def subscribed_portfolios(self, tenant_id: str, handoff_id: str) -> frozenset[str]: ...
