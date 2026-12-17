"""UC-13-C/E. All policy, review and receipt evidence here is synthetic."""
from dataclasses import FrozenInstanceError, replace
from datetime import UTC, date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest

from modules.pricing.quotes import (
    AcceptedQuote, FixedTerms, Quote, QuoteVersion, VerifiedPolicy, VerifiedReceipt, VerifiedReview,
)
from qa.test_ux_v4_subscriptions import APPLICATIONS, platform as subscription_platform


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


def test_exact_validity_window_at_observation_ingestion_and_application():
    early = DRAFT.decide(replace(APPROVAL, decided_at=V1.created_at),
                         expected_version=1, now=V1.created_at, policy=POLICY)
    assert early.status(now=START - TICK, policy=POLICY) == "scheduled"
    with pytest.raises(ValueError, match="presentation"):
        early.customer_preview(now=START - TICK, policy=POLICY)
    with pytest.raises(ValueError, match="receipt"):
        early.receive(replace(CONSENT, occurred_at=START - TICK), expected_version=2, now=START, policy=POLICY)
    assert early.customer_preview(now=START, policy=POLICY)["version"] == 1
    for when in (START, END - TICK):
        event = replace(CONSENT, occurred_at=when.astimezone(timezone(timedelta(hours=8))))
        accepted = early.receive(event, expected_version=2, now=when, policy=POLICY)
        assert apply(accepted, when).consent == event
        assert apply(accepted, END) is None
        assert accepted.status(now=END, policy=POLICY) == "expired"
        # A delayed callback does not reopen an expired quote, even when dated inside its window.
        with pytest.raises(ValueError, match="cannot receive"):
            early.receive(event, expected_version=2, now=END, policy=POLICY)
    with pytest.raises(ValueError, match="cannot receive"):
        early.receive(replace(CONSENT, occurred_at=END), expected_version=2, now=END, policy=POLICY)
    with pytest.raises(ValueError, match="pending approval"):
        DRAFT.decide(APPROVAL, expected_version=1, now=END, policy=POLICY)
    with pytest.raises(ValueError, match="time zone"):
        early.customer_preview(now=START.replace(tzinfo=None), policy=POLICY)


def test_current_policy_must_still_cover_approval_preview_receipt_and_handoff():
    policy = replace(POLICY, valid_until=START + TICK)
    snapshot = replace(V1, policy=policy)
    draft = replace(DRAFT, snapshot=snapshot)
    approval = replace(APPROVAL, quote_digest=snapshot.digest)
    consent = replace(CONSENT, quote_digest=snapshot.digest)
    offer = draft.decide(approval, expected_version=1, policy=policy, now=START)
    accepted = offer.receive(consent, expected_version=2, policy=policy, now=START)
    assert apply(accepted, policy=policy).snapshot == snapshot
    for now, current in ((START, None), (START, POLICY), (START, replace(policy, version=4)),
                         (policy.valid_until, policy)):
        with pytest.raises(ValueError, match="pending approval"):
            draft.decide(approval, expected_version=1, policy=current, now=now)
        with pytest.raises(ValueError, match="presentation"):
            offer.customer_preview(now=now, policy=current)
        with pytest.raises(ValueError, match="cannot receive"):
            offer.receive(consent, expected_version=2, policy=current, now=now)
        assert apply(accepted, now, current) is None


@pytest.mark.parametrize("change", [
    {"tenant_id": "other"}, {"customer_id": "other"}, {"approval_id": "other"},
    {"quote_digest": replace(V1, terms=replace(TERMS, amount="1250")).digest},
    {"occurred_at": START - TICK}, {"occurred_at": START + TICK},
])
def test_receipt_is_bound_to_customer_approval_terms_and_time(change):
    quote = approved()
    with pytest.raises(ValueError, match="receipt"):
        quote.receive(replace(CONSENT, **change), expected_version=2, policy=POLICY, now=START)
    assert apply(quote) is None


def test_cannot_transplant_approval_or_backdate_consent():
    with pytest.raises(ValueError, match="review"):
        replace(approved(), snapshot=replace(V1, terms=replace(TERMS, service_scope="其他服務")))
    with pytest.raises(ValueError, match="cannot receive"):
        DRAFT.receive(CONSENT, expected_version=1, policy=POLICY, now=START)
    for at in (V1.created_at - TICK, START + TICK):
        with pytest.raises(ValueError, match="review"):
            DRAFT.decide(replace(APPROVAL, decided_at=at), expected_version=1, policy=POLICY, now=START)
    later = DRAFT.decide(replace(APPROVAL, decided_at=START + TICK),
                         expected_version=1, policy=POLICY, now=START + TICK)
    with pytest.raises(ValueError, match="receipt"):
        later.receive(CONSENT, expected_version=2, policy=POLICY, now=START + TICK)
    with pytest.raises(ValueError, match="clock"):
        apply(later, START)


def test_unknown_requires_new_verified_observation_and_duplicate_is_a_noop():
    quote = approved()
    for outcome in ("sent", "delivered", "read", "unknown"):
        event = replace(CONSENT, outcome=outcome, evidence_id=f"synthetic-{outcome}")
        quote = quote.receive(event, expected_version=quote.version, policy=POLICY, now=START)
        assert apply(quote) is None
        assert quote.receive(event, expected_version=quote.version, policy=POLICY, now=START) is quote
    assert quote.status(now=START, policy=POLICY) == "unknown"
    with pytest.raises(ValueError, match="stale"):
        quote.receive(CONSENT, expected_version=2, policy=POLICY, now=START)
    found = quote.receive(CONSENT, expected_version=quote.version, policy=POLICY, now=START)
    assert apply(found) == AcceptedQuote(V1, APPROVAL, CONSENT)
    assert found.receive(CONSENT, expected_version=found.version, policy=POLICY, now=START) is found
    uncertain = found.receive(replace(event, evidence_id="new-unknown"),
                              expected_version=found.version, policy=POLICY, now=START)
    assert apply(uncertain) is None
    assert uncertain.receive(CONSENT, expected_version=uncertain.version, policy=POLICY, now=START) is uncertain


@pytest.mark.parametrize(("first", "second", "other_id"), [
    ("accepted", "rejected", "refusal"), ("rejected", "accepted", "different"),
    ("accepted", "rejected", CONSENT.evidence_id), ("delivered", "accepted", CONSENT.evidence_id),
])
def test_contradictory_evidence_blocks_application_in_both_orders(first, second, other_id):
    initial = replace(CONSENT, outcome=first)
    other = replace(CONSENT, outcome=second, evidence_id=other_id)
    quote = approved().receive(initial, expected_version=2, policy=POLICY, now=START)
    conflict = quote.receive(other, expected_version=3, policy=POLICY, now=START)
    assert conflict.status(now=START, policy=POLICY) == "conflict"
    assert conflict.receipts == (initial, other) and apply(conflict) is None
    assert conflict.receive(initial, expected_version=4, policy=POLICY, now=START) is conflict
    with pytest.raises(ValueError, match="cannot receive"):
        conflict.receive(replace(CONSENT, evidence_id="again"), expected_version=4, policy=POLICY, now=START)


def test_quote_outcomes_leave_active_contract_entitlements_and_original_checkout_intact(subscription_platform):
    demo, _, _, active = subscription_platform
    world = demo.world
    subscriptions = world.service("M02", "subscriptions")

    def records():
        return (
            tuple(world.modules[key].repository.snapshot() for key in ("M01", "M02", "M10", "M12", "M14")),
            dict(subscriptions.records), dict(subscriptions.requests), tuple(world.events),
        )

    before = records()
    original = before[0][1]
    contract_id = active["contract_id"]
    assert original.contracts[(world.tenant_id, contract_id)].status == "effective"
    assert any(row.contract_id == contract_id and row.status == "active" for row in original.entitlements.values())
    policy = replace(POLICY, tenant_id=world.tenant_id)
    q = replace(V1, tenant_id=world.tenant_id, policy=policy, customer_id=active["customer_id"],
                preceding_contract_id=contract_id)
    approval = replace(APPROVAL, quote_digest=q.digest)
    offer = replace(DRAFT, snapshot=q).decide(approval, expected_version=1, policy=policy, now=START)
    event = replace(CONSENT, tenant_id=q.tenant_id, customer_id=q.customer_id, quote_digest=q.digest)
    refused = offer.receive(replace(event, outcome="rejected"), expected_version=2, policy=policy, now=START)
    withdrawal = replace(approval, action="withdraw", evidence_id="withdraw-1", reason="容量不足")
    withdrawn = offer.decide(withdrawal, expected_version=2, policy=policy, now=START)
    for quote, now, state in ((refused, START, "rejected"), (withdrawn, START, "withdrawn"), (offer, END, "expired")):
        assert quote.status(now=now, policy=policy) == state
        assert apply(quote, now, policy) is None
        with pytest.raises(ValueError, match="presentation"):
            quote.customer_preview(now=now, policy=policy)
        assert records() == before
    with pytest.raises(ValueError, match="cannot receive"):
        withdrawn.receive(event, expected_version=3, policy=policy, now=START)
    accepted = offer.receive(event, expected_version=2, policy=policy, now=START)
    assert apply(accepted, policy=policy).snapshot.preceding_contract_id == contract_id
    demo.call("member-a", "POST", APPLICATIONS, {
        "plan_id": "standard_member", "preceding_contract_id": contract_id,
        "accepted_quote": {"id": q.quote_id, "version": q.number, "evidence_id": event.evidence_id},
    }, expect=(422,))
    assert records() == before


def test_repeated_wall_time_cannot_extend_the_approved_policy():
    # Same clock label and zone, two different instants at the end of daylight saving time.
    first = datetime(2026, 11, 1, 1, 30, tzinfo=ZoneInfo("America/New_York"), fold=0)
    later = first.replace(fold=1)
    start = first.astimezone(UTC) - timedelta(hours=1)
    policy = replace(POLICY, effective_from=start, valid_until=first)
    q = replace(V1, created_at=start, policy=policy, terms=replace(TERMS, valid_from=start))
    draft = replace(DRAFT, snapshot=q, updated_at=start)
    offer = draft.decide(replace(APPROVAL, decided_at=start, quote_digest=q.digest),
                         expected_version=1, policy=policy, now=start)
    accepted = offer.receive(replace(CONSENT, occurred_at=start, quote_digest=q.digest),
                             expected_version=2, now=start, policy=policy)
    after = first.astimezone(UTC) + TICK
    assert apply(accepted, start, policy) is not None
    assert apply(accepted, after, policy) is None
    assert apply(accepted, after, replace(policy, valid_until=later)) is None
