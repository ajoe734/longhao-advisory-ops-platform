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
        if _instant(self.valid_from) >= _instant(self.valid_until):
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
        if _instant(self.effective_from) >= _instant(self.valid_until):
            raise ValueError("invalid policy validity")

    def active(self, now: datetime) -> bool:
        return _instant(self.effective_from) <= _instant(now) < _instant(self.valid_until)


def _iso(value: date) -> str:
    return (_instant(value) if isinstance(value, datetime) else value).isoformat()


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
        if _instant(self.created_at) >= _instant(self.terms.valid_until):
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
        payload = json.dumps(asdict(self), sort_keys=True, separators=(",", ":"), default=_iso)
        return sha256(payload.encode()).hexdigest()
