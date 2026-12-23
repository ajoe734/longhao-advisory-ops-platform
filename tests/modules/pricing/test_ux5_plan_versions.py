"""UC-13-A. Every amount, capacity, approval and reading here is synthetic."""
from dataclasses import FrozenInstanceError, fields, replace
from datetime import UTC, date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest

from modules.pricing.plans import (
    CostItem, Plan, PlanBlocked, PlanRelease, PlanTerms, PlanVersion, VerifiedAvailability, VerifiedBasis,
    VerifiedDecision,
)
from modules.pricing.quotes import FixedTerms, QuoteVersion


NOW = datetime(2026, 12, 20, tzinfo=UTC)
LIVE = NOW + timedelta(days=5)
END = LIVE + timedelta(days=90)
HOUR, TICK = timedelta(hours=1), timedelta(microseconds=1)
TAIPEI = timezone(timedelta(hours=8))
KINDS = ("fee", "cost", "capacity", "contract")
COSTS = (
    CostItem(category="labor", amount="300", currency="TWD", source_ref="synthetic-roster-1"),
    CostItem(category="shared_research", amount="50", currency="TWD", source_ref="synthetic-research-1",
             allocation_ref="synthetic-allocation-1"),
    CostItem(category="data", amount="20", currency="TWD", source_ref="synthetic-data-1"),
    CostItem(category="platform", amount="0", currency="TWD", source_ref="synthetic-platform-1"),
)
TERMS = PlanTerms(
    name="標準服務", service_code="synthetic-advisory", offer_version="offer-1",
    service_scope="研究說明與風險討論", frequency="每月一次", service_hours="每次一小時",
    response_scope="服務內容提問", response_time="兩個工作日", suitability_requirement="目標服務再評估",
    required_data="有效適合度結果", amount="1200.00", currency="TWD", billing_interval="year",
    tax_mapping_version="tax-3", costs=COSTS, capacity_unit="位客戶", capacity_limit=3,
    capacity_source_ref="synthetic-schedule-1", waitlist_rule="依登記順序候補",
    suspension_condition="合成超負荷條件", package_version_id="package-4", contract_template_ref="template-2",
    term_months=12, contract_start_condition="契約生效", payment_condition="付款條件另列",
    activation_condition="技術開通另列", relationship="parallel", relationship_terms="與線上契約並行",
    consent_method="本人明確同意", effective_from=LIVE, valid_until=END,
)
QUOTE_TERMS = FixedTerms(
    service_code="synthetic-advisory", service_scope="研究說明與風險討論", offer_version="offer-1",
    package_version_id="package-4", tax_mapping_version="tax-3", amount="1200", currency="TWD",
    billing_interval="year", service_start=date(2027, 1, 1), service_end=date(2028, 1, 1),
    relationship="parallel", start_condition="契約生效後開始", withdrawal_condition="成立前可撤回",
    valid_from=LIVE, valid_until=LIVE + timedelta(days=3),
)


def basis(terms, kind, **changes):
    return replace(VerifiedBasis(
        tenant_id="tenant-a", plan_id="plan-a", kind=kind, content_digest=terms.basis_digest(kind),
        evidence_id=f"{kind}-{terms.basis_digest(kind)[:8]}", authority_ref="synthetic-authority",
        effective_from=NOW - HOUR, valid_until=END + timedelta(days=30),
    ), **changes)


def bases(terms, *kinds):
    return tuple(basis(terms, k) for k in kinds or KINDS)


def draft(terms=TERMS, evidence=None, now=NOW):
    return Plan.draft(tenant_id="tenant-a", plan_id="plan-a", terms=terms,
                      bases=bases(terms) if evidence is None else evidence, maker_id="maker-a", now=now)


def submit(plan, now=NOW):
    return plan.submit(expected_version=plan.version, actor_id="maker-a", now=now)


def decision(plan, action="approve", at=NOW + HOUR, number=None, **changes):
    release = plan.releases[-1 if number is None else number - 1]
    return VerifiedDecision(**{
        "version_digest": release.snapshot.digest, "evidence_id": f"{action}-{plan.version}",
        "actor_id": "checker-a", "authority_ref": "synthetic-authority", "action": action, "decided_at": at,
        "reason": None if action == "approve" else "合成原因", **changes,
    })


def decide(plan, action="approve", at=NOW + HOUR, **changes):
    return plan.decide(decision(plan, action, at, **changes), expected_version=plan.version, now=at)


def active(terms=TERMS):
    return decide(submit(draft(terms)))


def reading(plan, at=LIVE, number=None, **changes):
    v = plan.releases[-1 if number is None else number - 1].snapshot
    return replace(VerifiedAvailability(
        tenant_id=v.tenant_id, plan_id=v.plan_id, version_digest=v.digest, evidence_id="reading-1",
        basis_ids=tuple(b.evidence_id for b in v.bases), committed=1, overloaded=False,
        observed_at=at, valid_until=at + HOUR,
    ), **changes)


def status(plan, at=LIVE, number=None, **changes):
    n = number or len(plan.releases)
    return plan.status(n, now=at, availability=reading(plan, at, n, **changes))


def blocked(plan, code, *items, terms=QUOTE_TERMS, at=LIVE, availability="live", number=None):
    if availability == "live":
        availability = reading(plan, at, number)
    with pytest.raises(PlanBlocked) as caught:
        plan.offer(terms, now=at, availability=availability)
    assert (caught.value.code, caught.value.items) == (code, items)


def successor(plan, at, offer="offer-2", live=None, **changes):
    """An approved next version. Bases are renewed for the changed content only."""
    terms = replace(plan.releases[-1].snapshot.terms, offer_version=offer, effective_from=live or at, **changes)
    plan = plan.revise(expected_version=plan.version, terms=terms, bases=bases(terms), maker_id="maker-a", now=at)
    return decide(submit(plan, at), at=at)


def test_version_keeps_every_required_term_and_maps_to_the_quote_terms():
    plan = active()
    kept = plan.release(1).snapshot.terms
    assert kept == TERMS
    assert {c.category: (c.amount, c.source_ref) for c in kept.costs} == {
        "labor": ("300", "synthetic-roster-1"), "shared_research": ("50", "synthetic-research-1"),
        "data": ("20", "synthetic-data-1"), "platform": ("0", "synthetic-platform-1"),
    }
    offer = plan.offer(QUOTE_TERMS, now=LIVE, availability=reading(plan))
    assert offer.release is plan.release(1) and offer.plan_version == plan.version and offer.fee_matches
    # The same terms object is what the existing quote snapshot accepts.
    quote = QuoteVersion(tenant_id="tenant-a", customer_id="c", opportunity_id="o", preceding_contract_id="p",
                         quote_id="q", number=1, terms=QUOTE_TERMS, policy=None, created_at=LIVE)
    ours = offer.release.snapshot.terms
    assert ((quote.terms.service_code, quote.terms.offer_version, quote.terms.package_version_id)
            == (ours.service_code, ours.offer_version, ours.package_version_id))


@pytest.mark.parametrize("change", [
    {"amount": "5%"}, {"amount": "-1"}, {"amount": "1e3"}, {"amount": 1200}, {"currency": "twd"},
    {"billing_interval": "profit_share"}, {"relationship": "auto"}, {"capacity_limit": 0},
    {"capacity_limit": True}, {"capacity_limit": "3"}, {"term_months": 0}, {"frequency": " "}, {"frequency": []},
    {"service_code": None}, {"offer_version": "x" * 41}, {"valid_until": LIVE},
    {"effective_from": LIVE.replace(tzinfo=None)}, {"costs": list(COSTS)}, {"costs": (COSTS[0], COSTS[0])},
    {"costs": (COSTS[0], replace(COSTS[2], source_ref=COSTS[0].source_ref))},
])
def test_invalid_terms_never_become_a_version(change):
    with pytest.raises(ValueError):
        replace(TERMS, **change)


OPTIONAL = [f.name for f in fields(PlanTerms) if f.name not in ("name", "service_code", "offer_version", "costs")]


@pytest.mark.parametrize("name", OPTIONAL)
def test_each_undecided_term_keeps_the_draft_and_is_named(name):
    plan = draft(replace(TERMS, **{name: None}))
    assert plan.release(1).snapshot.gaps(NOW) == (name,)
    with pytest.raises(PlanBlocked) as caught:
        submit(plan)
    assert (caught.value.code, caught.value.items) == ("plan_incomplete", (name,))
    assert status(plan, NOW) == "draft" and getattr(plan.release(1).snapshot.terms, name) is None


def test_e01_missing_basis_returns_to_the_same_draft_then_recalculates():
    bare = replace(TERMS, costs=(COSTS[0], replace(COSTS[1], allocation_ref=None)), capacity_limit=None)
    plan = draft(bare, bases(bare, "fee", "contract"))
    gaps = ("capacity_limit", "cost.data", "cost.platform", "cost.shared_research.allocation",
            "approval.cost", "approval.capacity")
    with pytest.raises(PlanBlocked) as caught:
        submit(plan)
    assert caught.value.items == gaps == plan.release(1).snapshot.gaps(NOW)
    blocked(plan, "not_effective", at=NOW)
    # Old evidence does not cover the recalculated content.
    plan = plan.edit(expected_version=1, terms=TERMS, bases=bases(bare), maker_id="finance-a", now=NOW)
    assert plan.release(1).snapshot.gaps(NOW) == ("approval.cost", "approval.capacity")
    plan = plan.edit(expected_version=2, terms=TERMS, bases=bases(TERMS), maker_id="finance-a", now=NOW)
    assert len(plan.releases) == 1 and plan.release(1).snapshot.makers == ("finance-a", "maker-a")
    assert status(decide(submit(plan))) == "effective"


@pytest.mark.parametrize("kind", KINDS)
def test_unapproved_expired_or_future_basis_is_a_gap(kind):
    others = tuple(b for b in bases(TERMS) if b.kind != kind)
    late = basis(TERMS, kind, effective_from=NOW + TICK)
    lapsed = basis(TERMS, kind, valid_until=NOW)
    # Approved now, but no longer in force on the day sales would start.
    short = basis(TERMS, kind, valid_until=LIVE)
    foreign = basis(TERMS, kind, content_digest="other")
    for extra in ((), (late,), (lapsed,), (short,), (foreign,)):
        with pytest.raises(PlanBlocked) as caught:
            submit(draft(evidence=(*others, *extra)))
        assert caught.value.items == (f"approval.{kind}",)


@pytest.mark.parametrize("evidence", [
    True, [], ({"approved": True},), (basis(TERMS, "fee", tenant_id="tenant-b"),),
    (basis(TERMS, "fee", plan_id="plan-b"),), (basis(TERMS, "fee"), basis(TERMS, "fee", evidence_id="again")),
])
def test_flags_foreign_and_duplicate_bases_are_rejected(evidence):
    with pytest.raises(ValueError):
        draft(evidence=evidence)


def test_approval_binds_the_exact_digest_and_verified_evidence():
    pending = submit(draft())
    assert status(pending, NOW) == "pending_approval"
    blocked(pending, "not_effective")
    for claim in (True, "checker-a", {"action": "approve"}, None):
        with pytest.raises(ValueError, match="verified decision"):
            pending.decide(claim, expected_version=2, now=NOW)
    with pytest.raises(ValueError, match="review"):
        decide(pending, version_digest=draft(replace(TERMS, amount="1")).release(1).snapshot.digest)
    with pytest.raises(ValueError):  # Decided after the recorded time.
        pending.decide(decision(pending), expected_version=2, now=NOW)
    with pytest.raises(ValueError):  # Decided before submission.
        decide(pending, decided_at=NOW - TICK)
    with pytest.raises(ValueError, match="not pending"):
        decide(draft())
    with pytest.raises(ValueError):
        pending.edit(expected_version=2, terms=TERMS, bases=bases(TERMS), maker_id="maker-a", now=NOW)
    with pytest.raises(ValueError, match="still open"):
        pending.revise(expected_version=2, terms=TERMS, bases=bases(TERMS), maker_id="maker-a", now=NOW)


def test_no_contributor_or_submitter_can_decide_their_own_version():
    plan = draft().edit(expected_version=1, terms=TERMS, bases=bases(TERMS), maker_id="maker-b", now=NOW)
    plan = plan.submit(expected_version=2, actor_id="submitter-a", now=NOW)
    for actor in ("maker-a", "maker-b", "submitter-a"):
        for action in ("approve", "return"):
            with pytest.raises(ValueError, match="maker"):
                decide(plan, action, actor_id=actor)
    # A returned version carries them into its replacement.
    plan = decide(plan, "return")
    terms = replace(TERMS, offer_version="offer-2")
    plan = plan.revise(expected_version=plan.version, terms=terms, bases=bases(terms), maker_id="maker-c",
                       now=NOW + HOUR)
    plan = plan.submit(expected_version=plan.version, actor_id="maker-c", now=NOW + HOUR)
    for actor in ("maker-a", "maker-b", "submitter-a", "maker-c"):
        with pytest.raises(ValueError, match="maker"):
            decide(plan, actor_id=actor)
    assert decide(plan).release(2).approved


def test_effective_date_cannot_precede_approval():
    pending = submit(draft())
    assert decide(pending, at=LIVE).release(1).approved
    with pytest.raises(ValueError, match="precedes approval"):
        decide(pending, at=LIVE + TICK)
    with pytest.raises(PlanBlocked, match="effective_date_passed"):
        submit(draft(), now=LIVE + TICK)


def test_evidence_that_lapsed_before_the_decision_blocks_approval():
    lapsing = basis(TERMS, "cost", valid_until=LIVE + TICK)
    pending = submit(draft(evidence=(*bases(TERMS, "fee", "capacity", "contract"), lapsing)))
    assert decide(pending, at=LIVE).release(1).approved
    on_time = decision(pending, at=LIVE)
    with pytest.raises(PlanBlocked) as caught:
        pending.decide(on_time, expected_version=2, now=LIVE + TICK)
    assert caught.value.items == ("approval.cost",)


def test_scheduled_then_effective_then_expired_at_exact_boundaries():
    plan = active()
    assert status(plan, LIVE - TICK) == "scheduled"
    blocked(plan, "not_effective", at=LIVE - TICK)
    assert status(plan, LIVE) == status(plan, END - TICK) == "effective"
    assert status(plan, END) == "expired"
    blocked(plan, "expired", at=END)


def test_return_needs_a_reason_and_stays_on_record():
    pending = submit(draft())
    for reason in (None, " "):
        with pytest.raises(ValueError):
            decision(pending, "return", reason=reason)
    returned = decide(pending, "return")
    assert status(returned) == "returned"
    blocked(returned, "not_effective")
    plan = successor(returned, NOW + 2 * HOUR, live=LIVE)
    assert plan.release(1) == returned.release(1) and plan.release(1).review.reason == "合成原因"
    assert plan.changed_parts(2) == ("service", "suitability", "fee", "cost", "capacity", "contract")


def test_revision_leaves_the_approved_original_for_existing_contracts():
    first = active()
    original = first.release(1)
    with pytest.raises(FrozenInstanceError):
        original.snapshot.terms.amount = "1"
    with pytest.raises(ValueError, match="only a draft"):
        first.edit(expected_version=first.version, terms=TERMS, bases=bases(TERMS), maker_id="maker-a", now=LIVE)
    with pytest.raises(ValueError, match="offer version"):
        first.revise(expected_version=first.version, terms=TERMS, bases=bases(TERMS), maker_id="maker-a", now=LIVE)
    change = LIVE + timedelta(days=10)
    plan = successor(first, LIVE + HOUR, live=change, frequency="每月兩次")
    # The old version sells until the exact instant its successor takes effect.
    assert (status(plan, change - TICK, 1), status(plan, change - TICK, 2)) == ("effective", "scheduled")
    assert plan.offer(QUOTE_TERMS, now=change - TICK, availability=reading(plan, change - TICK, 1))
    assert (status(plan, change, 1), status(plan, change, 2)) == ("superseded", "effective")
    blocked(plan, "terms_mismatch", "offer_version", at=change)
    assert plan.contracted(original.snapshot.digest) == original
    assert plan.changed_parts(2) == ("service",)


def test_an_expired_successor_does_not_revive_the_older_version():
    first = active()
    change = LIVE + timedelta(days=1)
    plan = successor(first, LIVE + HOUR, live=change, valid_until=change + HOUR)
    after = change + HOUR
    assert (status(plan, after, 1), status(plan, after, 2)) == ("superseded", "expired")
    blocked(plan, "expired", at=after)


def test_e02_price_only_revision_does_not_claim_more_service_or_touch_old_fees():
    first = active()
    terms = replace(TERMS, offer_version="offer-2", amount="1500", effective_from=LIVE + timedelta(days=30))
    old = first.release(1).snapshot
    plan = first.revise(expected_version=first.version, terms=terms, bases=old.bases, maker_id="maker-a",
                        now=LIVE)
    # Cost, capacity and contract evidence still fits. Only the new fee needs approval.
    assert plan.release(2).snapshot.gaps(LIVE) == ("approval.fee",)
    assert plan.changed_parts(2) == ("fee",)
    kept = tuple(b for b in old.bases if b.kind != "fee")
    plan = plan.edit(expected_version=plan.version, terms=terms, bases=(*kept, basis(terms, "fee")),
                     maker_id="maker-a", now=LIVE)
    plan = decide(submit(plan, LIVE), at=LIVE)
    next_term = terms.effective_from
    assert plan.contracted(old.digest).snapshot.terms.amount == "1200.00"
    assert plan.offer(QUOTE_TERMS, now=next_term - TICK, availability=reading(plan, next_term - TICK, 1)).fee_matches
    raised = replace(QUOTE_TERMS, offer_version="offer-2", amount="1500.0", valid_until=next_term + HOUR)
    assert plan.offer(raised, now=next_term, availability=reading(plan, next_term)).fee_matches
    # A price change cannot be presented as added service.
    blocked(plan, "terms_mismatch", "service_scope", at=next_term, terms=replace(raised, service_scope="加值服務"))


def test_service_change_voids_fee_cost_and_capacity_evidence():
    first = active()
    terms = replace(TERMS, offer_version="offer-2", frequency="每月兩次")
    plan = first.revise(expected_version=first.version, terms=terms, bases=first.release(1).snapshot.bases,
                        maker_id="maker-a", now=NOW + HOUR)
    assert plan.release(2).snapshot.gaps(LIVE) == ("approval.fee", "approval.cost", "approval.capacity")


def test_e03_overload_stops_new_business_and_a_new_version_resumes_it():
    plan = active()
    assert status(plan, committed=2) == "effective"
    for full in ({"committed": 3}, {"committed": 9}, {"committed": 0, "overloaded": True}):
        a = reading(plan, next_available_on=date(2027, 3, 1), **full)
        assert plan.status(1, now=LIVE, availability=a) == "capacity_insufficient"
        blocked(plan, "capacity_insufficient", availability=a)
        assert plan.release(1).snapshot.terms.waitlist_rule and a.next_available_on == date(2027, 3, 1)
    # Existing obligations keep the approved original while new business is stopped.
    digest = plan.release(1).snapshot.digest
    assert plan.contracted(digest) == plan.release(1)
    grown = successor(plan, LIVE + HOUR, capacity_limit=5, capacity_source_ref="synthetic-schedule-2")
    assert grown.changed_parts(2) == ("capacity",)
    at = LIVE + HOUR
    assert grown.offer(replace(QUOTE_TERMS, offer_version="offer-2"), now=at,
                       availability=reading(grown, at, committed=3))
    assert grown.contracted(digest) == plan.release(1)


@pytest.mark.parametrize("change", [
    {"tenant_id": "tenant-b"}, {"plan_id": "plan-b"}, {"version_digest": "other"}, {"basis_ids": ()},
    {"basis_ids": ("fee-other",)}, {"observed_at": LIVE + TICK},
    {"observed_at": LIVE - HOUR, "valid_until": LIVE},
])
def test_unconfirmed_source_refuses_new_business(change):
    plan = active()
    a = reading(plan, **change)
    assert plan.status(1, now=LIVE, availability=a) == "source_unavailable"
    blocked(plan, "source_unavailable", availability=a)


def test_missing_reading_or_lapsed_basis_is_not_treated_as_capacity():
    plan = active()
    for a in (None, True, {"committed": 0}):
        blocked(plan, "source_unavailable", availability=a)
    short = basis(TERMS, "capacity", valid_until=LIVE + HOUR)
    plan = decide(submit(draft(evidence=(*bases(TERMS, "fee", "cost", "contract"), short))))
    assert status(plan, LIVE + HOUR - TICK) == "effective"
    assert status(plan, LIVE + HOUR) == "source_unavailable"
    assert plan.contracted(plan.release(1).snapshot.digest)


def test_suspension_needs_authority_and_reason_and_works_without_a_reading():
    plan = active()
    for change in ({"reason": None}, {"reason": ""}, {"authority_ref": ""}, {"suspension_id": "x"}):
        with pytest.raises(ValueError):
            decision(plan, "suspend", LIVE, **change)
    with pytest.raises(ValueError, match="verified decision"):
        plan.decide("suspend", expected_version=plan.version, now=LIVE)
    with pytest.raises(ValueError, match="approved version"):
        decide(draft(), "suspend")
    stopped = decide(plan, "suspend", LIVE)
    assert stopped.status(1, now=LIVE, availability=None) == "suspended"
    blocked(stopped, "suspended")
    assert stopped.controls[0].reason == "合成原因" and stopped.releases == plan.releases
    assert stopped.contracted(plan.release(1).snapshot.digest) == plan.release(1)


def test_only_matching_evidence_resumes_the_exact_version():
    stopped = decide(active(), "suspend", LIVE, evidence_id="stop-1")
    stopped = decide(stopped, "suspend", LIVE + TICK, evidence_id="stop-2")
    at = LIVE + HOUR
    for change in ({"suspension_id": None}, {"suspension_id": "stop-9"}, {"version_digest": "other"},
                   {"decided_at": LIVE - TICK}, {"reason": None}):
        with pytest.raises(ValueError):
            decide(stopped, "resume", at, **{"suspension_id": "stop-1", **change})
    half = decide(stopped, "resume", at, suspension_id="stop-1")
    assert status(half, at) == "suspended"
    with pytest.raises(ValueError, match="open suspension"):
        decide(half, "resume", at, suspension_id="stop-1", evidence_id="again")
    open_again = decide(half, "resume", at, suspension_id="stop-2")
    assert status(open_again, at) == "effective"
    # Resumption restores permission, not capacity.
    assert status(open_again, at, committed=3) == "capacity_insufficient"


def test_a_version_approved_before_the_suspension_cannot_lift_it():
    change = LIVE + timedelta(days=2)
    plan = successor(active(), NOW + 2 * HOUR, live=change)
    plan = decide(plan, "suspend", LIVE, number=1, evidence_id="stop-1")
    assert (status(plan, LIVE, 1), status(plan, LIVE, 2), status(plan, change, 2)) == ("suspended",) * 3
    # Resuming the old version does not reopen the scheduled one either.
    old_only = decide(plan, "resume", LIVE, number=1, suspension_id="stop-1")
    assert (status(old_only, LIVE, 1), status(old_only, change, 2)) == ("effective", "suspended")
    both = decide(old_only, "resume", LIVE, number=2, suspension_id="stop-1")
    assert status(both, change, 2) == "effective"


def test_a_version_approved_after_the_suspension_resumes_when_effective():
    stopped = decide(active(), "suspend", LIVE)
    change = LIVE + timedelta(days=2)
    # The same microsecond does not prove the approval considered the suspension.
    assert status(successor(stopped, LIVE), LIVE) == "suspended"
    plan = successor(stopped, LIVE + TICK, live=change)
    assert status(plan, change - TICK, 1) == "suspended"
    assert status(plan, change, 2) == "effective"
    # The suspension never covered it, so there is nothing to resume.
    with pytest.raises(ValueError, match="open suspension"):
        decide(plan, "resume", change, suspension_id=stopped.controls[0].evidence_id)


def test_a_suspension_signed_before_the_successor_was_approved_is_refused():
    plan = successor(active(), LIVE + HOUR)
    at, terms = LIVE + 2 * HOUR, replace(QUOTE_TERMS, offer_version="offer-2")
    late = decision(plan, "suspend", LIVE, number=1)
    # Recording it would report a stop while the version in effect keeps selling.
    with pytest.raises(ValueError, match="precedes current state"):
        plan.decide(late, expected_version=plan.version, now=at)
    assert plan.offer(terms, now=at, availability=reading(plan, at))
    stopped = decide(plan, "suspend", at, number=1)
    assert (status(stopped, at, 1), status(stopped, at, 2)) == ("superseded", "suspended")
    blocked(stopped, "suspended", terms=terms, at=at)


def test_a_suspension_signed_before_a_scheduled_approval_cannot_miss_that_version():
    change = LIVE + timedelta(days=2)
    plan = successor(active(), NOW + 3 * HOUR, live=change)
    late = decision(plan, "suspend", NOW + 2 * HOUR, number=1)
    with pytest.raises(ValueError, match="precedes current state"):
        plan.decide(late, expected_version=plan.version, now=LIVE)
    stopped = decide(plan, "suspend", LIVE, number=1)
    assert (status(stopped, LIVE, 1), status(stopped, change, 2)) == ("suspended", "suspended")


def test_an_approval_signed_before_the_suspension_was_recorded_cannot_lift_it():
    change = LIVE + timedelta(days=2)
    terms = replace(TERMS, offer_version="offer-2", effective_from=change)
    plan = active()
    plan = plan.revise(expected_version=plan.version, terms=terms, bases=bases(terms), maker_id="maker-a",
                       now=NOW + 2 * HOUR)
    plan = submit(plan, NOW + 2 * HOUR)
    recorded = NOW + 4 * HOUR
    stopped = plan.decide(decision(plan, "suspend", NOW + 3 * HOUR, number=1), expected_version=plan.version,
                          now=recorded)
    for signed in (NOW + 3 * HOUR + TICK, recorded - TICK):
        with pytest.raises(ValueError, match="precedes current state"):
            stopped.decide(decision(stopped, at=signed), expected_version=stopped.version, now=recorded + HOUR)
    assert status(stopped, change, 2) == "pending_approval"
    # An approval given once the suspension is on record is still the way back.
    fresh = stopped.decide(decision(stopped, at=recorded), expected_version=stopped.version, now=recorded + HOUR)
    assert (status(fresh, change - TICK, 1), status(fresh, change, 2)) == ("suspended", "effective")


def test_an_earlier_decision_can_be_resent_after_later_writes():
    pending = submit(draft())
    approval = decision(pending)
    plan = pending.decide(approval, expected_version=2, now=NOW + HOUR)
    stop = decision(plan, "suspend", LIVE)
    stopped = plan.decide(stop, expected_version=3, now=LIVE + HOUR)
    later = successor(stopped, LIVE + 2 * HOUR, live=LIVE + timedelta(days=2))
    at = LIVE + 3 * HOUR
    for known in (approval, stop):
        assert later.decide(known, expected_version=later.version, now=at) is later
    with pytest.raises(ValueError, match="precedes current state"):
        later.decide(replace(stop, evidence_id="other"), expected_version=later.version, now=at)


def test_history_recorded_after_signing_reloads_and_keeps_its_answers():
    change = LIVE + timedelta(days=2)
    plan = active()
    plan = plan.decide(decision(plan, "suspend", LIVE), expected_version=plan.version, now=LIVE + HOUR)
    plan = successor(plan, LIVE + 2 * HOUR, live=change)
    # Earlier decisions predate updated_at. That bounds new writes, not stored ones.
    loaded = Plan(releases=plan.releases, version=plan.version, updated_at=plan.updated_at, controls=plan.controls)
    assert loaded == plan
    assert (status(loaded, change - TICK, 1), status(loaded, change, 2)) == ("suspended", "effective")
    stop, release = plan.controls[0], plan.release(1)
    resume = decision(plan, "resume", stop.decided_at - TICK, number=1, suspension_id=stop.evidence_id)
    with pytest.raises(ValueError, match="invalid control"):
        replace(plan, controls=(replace(stop, decided_at=release.review.decided_at - TICK),))
    with pytest.raises(ValueError, match="open suspension"):
        replace(plan, version=plan.version + 1, controls=(stop, resume))
    with pytest.raises(ValueError, match="invalid review"):
        replace(release, review=replace(release.review, decided_at=release.submitted_at - TICK))


def test_stale_versions_and_repeated_decisions_are_predictable():
    pending = submit(draft())
    evidence = decision(pending)
    plan = pending.decide(evidence, expected_version=2, now=NOW + HOUR)
    assert plan.decide(evidence, expected_version=3, now=LIVE) is plan
    local = replace(evidence, decided_at=evidence.decided_at.astimezone(TAIPEI))
    assert plan.decide(local, expected_version=3, now=LIVE) is plan
    with pytest.raises(ValueError, match="stale"):
        plan.decide(evidence, expected_version=2, now=LIVE)
    with pytest.raises(ValueError, match="not pending"):
        plan.decide(replace(evidence, evidence_id="second"), expected_version=3, now=LIVE)
    stop = decision(plan, "suspend", LIVE)
    stopped = plan.decide(stop, expected_version=3, now=LIVE)
    assert stopped.decide(stop, expected_version=4, now=LIVE) is stopped
    with pytest.raises(ValueError, match="already used"):
        stopped.decide(replace(stop, reason="另一原因"), expected_version=4, now=LIVE)
    for write in (
        lambda v: stopped.revise(expected_version=v, terms=replace(TERMS, offer_version="offer-2"),
                                 bases=(), maker_id="maker-a", now=LIVE),
        lambda v: draft().edit(expected_version=v, terms=TERMS, bases=(), maker_id="maker-a", now=NOW),
        lambda v: draft().submit(expected_version=v, actor_id="maker-a", now=NOW),
    ):
        for version in (0, 99, True, "1", None):
            with pytest.raises(ValueError, match="stale"):
                write(version)
    with pytest.raises(ValueError, match="clock"):
        stopped.status(1, now=LIVE - TICK, availability=None)


def test_same_instant_in_another_zone_gives_the_same_identity_and_answer():
    local = replace(TERMS, effective_from=LIVE.astimezone(TAIPEI), valid_until=END.astimezone(TAIPEI))
    evidence = tuple(replace(b, valid_until=b.valid_until.astimezone(TAIPEI)) for b in reversed(bases(TERMS)))
    plan, other = active(), decide(submit(draft(local, evidence, NOW.astimezone(TAIPEI))))
    assert other == plan and other.release(1).snapshot.digest == plan.release(1).snapshot.digest
    for at in (LIVE - TICK, LIVE, END):
        assert status(other, at.astimezone(TAIPEI)) == status(plan, at)
    with pytest.raises(ValueError):
        plan.current(LIVE.replace(tzinfo=None))


def test_repeated_wall_clock_hour_keeps_two_distinct_boundaries():
    zone = ZoneInfo("America/New_York")
    first = datetime(2027, 11, 7, 1, 30, tzinfo=zone)
    second = first.replace(fold=1)
    terms = replace(TERMS, effective_from=second, valid_until=second + timedelta(days=30))
    evidence = tuple(basis(terms, k, valid_until=second.astimezone(UTC) + timedelta(days=60)) for k in KINDS)
    plan = decide(submit(draft(terms, evidence)))
    assert status(plan, first) == "scheduled" and status(plan, second) == "effective"


@pytest.mark.parametrize(("change", "item"), [
    ({"service_code": "other"}, "service_code"), ({"offer_version": "offer-9"}, "offer_version"),
    ({"package_version_id": "package-9"}, "package_version_id"), ({"currency": "USD"}, "currency"),
    ({"tax_mapping_version": "tax-9"}, "tax_mapping_version"), ({"billing_interval": "month"}, "billing_interval"),
    ({"relationship": "replace"}, "relationship"), ({"service_scope": "其他服務"}, "service_scope"),
    ({"service_end": date(2029, 1, 1)}, "term_months"),
])
def test_quote_terms_outside_the_plan_are_refused_by_name(change, item):
    blocked(active(), "terms_mismatch", item, terms=replace(QUOTE_TERMS, **change))


def test_individual_amount_is_reported_for_policy_review_not_accepted_silently():
    plan = active()
    offer = plan.offer(replace(QUOTE_TERMS, amount="1100"), now=LIVE, availability=reading(plan))
    assert offer.fee_matches is False
    with pytest.raises(ValueError, match="fixed terms"):
        plan.offer({"service_code": "synthetic-advisory"}, now=LIVE, availability=reading(plan))


@pytest.mark.parametrize(("start", "months", "end"), [
    (date(2027, 1, 31), 1, date(2027, 2, 28)), (date(2028, 1, 31), 1, date(2028, 2, 29)),
    (date(2027, 12, 1), 1, date(2028, 1, 1)), (date(2027, 1, 1), 10**12, None),
])
def test_service_period_follows_the_approved_term(start, months, end):
    plan = active(replace(TERMS, term_months=months))
    terms = replace(QUOTE_TERMS, service_start=start, service_end=end or date(9999, 12, 31))
    if end:
        assert plan.offer(terms, now=LIVE, availability=reading(plan))
    else:
        blocked(plan, "terms_mismatch", "term_months", terms=terms)


def test_reloaded_state_cannot_skip_the_rules():
    plan = active()
    release, v = plan.release(1), plan.release(1).snapshot
    bare = replace(v, bases=())
    for forged in (
        lambda: PlanRelease(snapshot=v, review=release.review),
        lambda: PlanRelease(snapshot=bare, submitted_by="maker-a", submitted_at=NOW),
        lambda: replace(release, snapshot=replace(v, terms=replace(TERMS, amount="1"))),
        lambda: replace(release, review=replace(release.review, actor_id="maker-a")),
        lambda: replace(plan, releases=()),
        lambda: replace(plan, releases=(release, release)),
        lambda: replace(plan, version=2),
        lambda: replace(plan, updated_at=NOW),
        lambda: replace(plan, controls=(release.review,)),
        lambda: PlanVersion(tenant_id="t", plan_id="p", number=1, terms=TERMS, bases=(), makers=(), created_at=NOW),
    ):
        with pytest.raises(ValueError):
            forged()
    two = successor(plan, LIVE)
    early = PlanRelease(snapshot=replace(two.release(2).snapshot, created_at=NOW))
    with pytest.raises(ValueError, match="still open"):
        replace(two, releases=(release, early))
    for number in (0, 2, True):
        with pytest.raises(ValueError):
            plan.release(number)
    with pytest.raises(ValueError, match="unknown approved"):
        submit(draft()).contracted(v.digest)
