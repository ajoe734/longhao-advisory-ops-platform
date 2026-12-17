"""UC-13-C/E. All policy, review and receipt evidence here is synthetic."""
from dataclasses import FrozenInstanceError, replace
from datetime import UTC, date, datetime, timedelta, timezone

import pytest

from modules.pricing.quotes import FixedTerms, QuoteVersion, VerifiedPolicy


START = datetime(2026, 12, 18, tzinfo=UTC)
END = START + timedelta(days=3)
TICK = timedelta(microseconds=1)
TERMS = FixedTerms(
    service_code="synthetic-advisory", service_scope="每月一次服務檢視",
    offer_version="offer-2", package_version_id="package-4", tax_mapping_version="tax-3",
    amount="1200.00", currency="TWD", billing_interval="year",
    service_start=date(2027, 1, 1), service_end=date(2028, 1, 1),
    relationship="next_term", start_condition="次期契約生效後開始", withdrawal_condition="成立前可撤回",
    valid_from=START, valid_until=END,
)
POLICY = VerifiedPolicy(
    tenant_id="tenant-a", service_code=TERMS.service_code, offer_version=TERMS.offer_version,
    version=3, evidence_id="company-approval-3", effective_from=START - timedelta(days=1),
    valid_until=END + timedelta(days=1),
)
V1 = QuoteVersion(
    tenant_id="tenant-a", customer_id="customer-a", opportunity_id="opportunity-a",
    preceding_contract_id="contract-a", quote_id="quote-a", number=1,
    terms=TERMS, policy=POLICY, created_at=START - TICK,
)


@pytest.mark.parametrize("change", [
    {"amount": "-1"}, {"amount": "5%"}, {"amount": "1e3"}, {"amount": "1.0000001"},
    {"amount": "100000000000000"}, {"amount": 12.5}, {"amount": True}, {"currency": "twd"},
    {"service_scope": []}, {"start_condition": " "}, {"relationship": "auto"},
    {"billing_interval": "profit_share"}, {"service_end": TERMS.service_start},
    {"valid_until": START}, {"valid_from": START.replace(tzinfo=None)},
])
def test_only_fixed_complete_terms_can_enter_snapshot(change):
    with pytest.raises(ValueError):
        replace(TERMS, **change)


def test_digest_is_immutable_scoped_and_independent_of_local_time_zone():
    with pytest.raises(FrozenInstanceError):
        V1.terms.amount = "1"
    with pytest.raises(FrozenInstanceError):
        V1.policy.version = 4
    taipei = timezone(timedelta(hours=8))
    assert replace(V1, terms=replace(TERMS, valid_from=START.astimezone(taipei))).digest == V1.digest
    for change in ({"customer_id": "b"}, {"opportunity_id": "b"}, {"preceding_contract_id": "b"},
                   {"quote_id": "b"}, {"number": 2}, {"policy": replace(POLICY, version=4)}):
        assert replace(V1, **change).digest != V1.digest
    for change in ({"amount": "1200.01"}, {"valid_until": END + TICK}, {"relationship": "replace"},
                   {"start_condition": "新條件"}, {"service_scope": "其他服務"}, {"package_version_id": "b"}):
        assert replace(V1, terms=replace(TERMS, **change)).digest != V1.digest


@pytest.mark.parametrize("policy", [
    True, "supervisor", {"approved": True}, replace(POLICY, tenant_id="other"),
    replace(POLICY, service_code="other"), replace(POLICY, offer_version="old"),
    replace(POLICY, effective_from=START), replace(POLICY, valid_until=V1.created_at),
])
def test_policy_is_a_current_scoped_record(policy):
    with pytest.raises(ValueError, match="policy"):
        replace(V1, policy=policy)
