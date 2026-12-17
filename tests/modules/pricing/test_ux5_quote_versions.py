"""UC-13-C/E. All policy, review and receipt evidence here is synthetic."""
from dataclasses import FrozenInstanceError, replace
from datetime import UTC, date, datetime, timedelta, timezone

import pytest

from modules.pricing.quotes import (
    AcceptedQuote, FixedTerms, Quote, QuoteVersion, VerifiedPolicy, VerifiedReceipt, VerifiedReview,
)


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


DRAFT = Quote(snapshot=V1, version=1, updated_at=V1.created_at)
APPROVAL = VerifiedReview(
    quote_digest=V1.digest, evidence_id="approval-1", actor_id="checker-a",
    authority_ref="synthetic-authorization", action="approve", decided_at=START,
    reason="internal: cost floor 700, willingness 0.81",
)
CONSENT = VerifiedReceipt(
    tenant_id=V1.tenant_id, customer_id=V1.customer_id, quote_digest=V1.digest,
    approval_id=APPROVAL.evidence_id, evidence_id="consent-1", outcome="accepted", occurred_at=START,
)


def approved():
    return DRAFT.decide(APPROVAL, expected_version=1, policy=POLICY, now=START)


def apply(quote, now=START, policy=POLICY):
    return quote.accepted_for_application(expected_version=quote.version, policy=policy, now=now)


def test_trial_cannot_be_promoted_by_supplying_a_policy_on_a_later_call():
    trial = replace(DRAFT, snapshot=replace(V1, policy=None))
    for current in (None, POLICY):
        assert trial.status(now=START, policy=current) == "internal_simulation"
        with pytest.raises(ValueError, match="pending approval"):
            trial.decide(replace(APPROVAL, quote_digest=trial.snapshot.digest),
                         expected_version=1, now=START, policy=current)
        with pytest.raises(ValueError, match="presentation"):
            trial.customer_preview(now=START, policy=current)
        assert apply(trial, policy=current) is None
    revised = trial.revise(expected_version=1, terms=TERMS, policy=POLICY, now=START)
    assert revised.snapshot.number == 2
    assert revised.status(now=START, policy=POLICY) == "pending_approval"


@pytest.mark.parametrize("unverified", [True, "sales_supervisor", {"role": "supervisor", "approved": True}, None])
def test_neither_actor_claim_nor_flag_substitutes_for_decision_evidence(unverified):
    with pytest.raises(ValueError, match="verified review"):
        DRAFT.decide(unverified, expected_version=1, policy=POLICY, now=START)
    with pytest.raises(ValueError, match="verified receipt"):
        approved().receive(unverified, expected_version=2, policy=POLICY, now=START)
    with pytest.raises(ValueError, match="presentation"):
        approved().customer_preview(now=START, policy=unverified)
    with pytest.raises(ValueError):
        replace(APPROVAL, authority_ref=True)


def test_approved_customer_document_is_an_explicit_copy_of_public_terms_only():
    with pytest.raises(ValueError, match="presentation"):
        DRAFT.customer_preview(now=START, policy=POLICY)
    quote = approved()
    preview = quote.customer_preview(now=START, policy=POLICY)
    assert preview == {
        "quote_id": "quote-a", "version": 1, "service_code": "synthetic-advisory",
        "service_scope": "每月一次服務檢視", "fixed_price": {"amount": "1200.00", "currency": "TWD"},
        "billing_interval": "year", "relationship": "next_term", "service_start": "2027-01-01",
        "service_end": "2028-01-01", "start_condition": "次期契約生效後開始",
        "withdrawal_condition": "成立前可撤回", "valid_from": START.isoformat(), "valid_until": END.isoformat(),
    }
    preview["fixed_price"]["amount"] = "1"
    assert quote.customer_preview(now=START, policy=POLICY)["fixed_price"]["amount"] == "1200.00"
    with pytest.raises(TypeError):
        replace(TERMS, cost_floor="700", willingness=0.81, performance_fee="10%")


def test_return_requires_reason_and_fresh_review_of_revision():
    with pytest.raises(ValueError):
        replace(APPROVAL, action="return", reason=" ")
    returned = DRAFT.decide(replace(APPROVAL, action="return", reason="價格需修訂"),
                            expected_version=1, policy=POLICY, now=START)
    assert returned.status(now=START, policy=POLICY) == "returned"
    with pytest.raises(ValueError, match="pending approval"):
        returned.decide(APPROVAL, expected_version=2, policy=POLICY, now=START)
    with pytest.raises(ValueError, match="presentation"):
        returned.customer_preview(now=START, policy=POLICY)
    new = returned.revise(expected_version=2, terms=replace(TERMS, amount="1100"), policy=POLICY, now=START)
    assert new.snapshot.number == 2 and new.review is None and new.version == 3
    assert returned.review.reason == "價格需修訂" and returned.snapshot.terms == TERMS


def test_version_race_and_reapproval_even_if_no_term_changed():
    quote = approved()
    assert quote.decide(APPROVAL, expected_version=2, policy=POLICY, now=START) is quote
    with pytest.raises(ValueError, match="stale"):
        quote.revise(expected_version=1, terms=TERMS, policy=POLICY, now=START)
    with pytest.raises(ValueError, match="stale"):
        DRAFT.decide(APPROVAL, expected_version=True, now=START, policy=POLICY)
    accepted = quote.receive(CONSENT, expected_version=2, now=START, policy=POLICY)
    assert apply(accepted) == AcceptedQuote(V1, APPROVAL, CONSENT)
    with pytest.raises(ValueError, match="stale"):
        accepted.accepted_for_application(expected_version=2, now=START, policy=POLICY)
    for terms in (TERMS, replace(TERMS, amount="1500")):
        draft = accepted.revise(expected_version=3, terms=terms, policy=POLICY, now=START)
        assert draft.snapshot.number == 2 and draft.version == 4
        assert draft.review is None and draft.receipts == () and apply(draft) is None
        with pytest.raises(ValueError, match="review"):
            draft.decide(APPROVAL, expected_version=4, policy=POLICY, now=START)
        review = replace(APPROVAL, evidence_id="approval-2", quote_digest=draft.snapshot.digest)
        current = draft.decide(review, expected_version=4, policy=POLICY, now=START)
        with pytest.raises(ValueError, match="receipt"):
            current.receive(replace(CONSENT, approval_id=review.evidence_id),
                            expected_version=5, now=START, policy=POLICY)
        fresh = replace(CONSENT, approval_id=review.evidence_id, quote_digest=draft.snapshot.digest,
                        evidence_id="consent-2")
        result = current.receive(fresh, expected_version=5, now=START, policy=POLICY)
        assert apply(result) == AcceptedQuote(draft.snapshot, review, fresh)
        assert accepted.snapshot == V1 and accepted.receipts == (CONSENT,)
