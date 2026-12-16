"""UC-13-B synthetic assumptions. No customer results or live providers."""
from dataclasses import FrozenInstanceError, replace
from datetime import UTC, date, datetime
from decimal import Decimal, localcontext

import pytest

from modules.pricing.assessment import Cost, Evidence, Scenario, assess
from qa.test_ux_v4_subscriptions import APPLICATIONS, platform as subscription_platform


ORIGINAL = Scenario(
    start=date(2027, 1, 1),
    end=date(2028, 1, 1),
    currency="TWD",
    fixed_fee=Decimal("1000"),
    retention_probability=Decimal("0.9"),
    costs=(
        Cost("service", "on_renewal", Decimal("200")),
        Cost("outreach", "contact", Decimal("30")),
        Cost("research", "shared_fixed", Decimal("15")),
        Cost("admin", "other_unconditional", Decimal("5")),
    ),
    allocation_basis="research per planned service-year",
    assumptions_version="synthetic-baseline-v1",
)
PROPOSAL = replace(
    ORIGINAL, fixed_fee=Decimal("1200"), retention_probability=Decimal("0.5"),
    assumptions_version="synthetic-proposal-v2",
)
EVIDENCE = Evidence(
    as_of=datetime(2026, 12, 1, tzinfo=UTC),
    source="verified_customer",
    purpose="commercial_assessment",
)


def compare(proposal=PROPOSAL, *, evidence=EVIDENCE, policy_version="draft-v3"):
    return assess(original=ORIGINAL, proposal=proposal, evidence=evidence, policy_version=policy_version)


def test_higher_fixed_fee_can_reduce_expected_contribution():
    result = compare()
    assert result.original.expected_contribution == Decimal("670")
    assert result.proposal.expected_contribution == Decimal("450")
    assert result.delta == Decimal("-220")
    assert result.original.scenario == ORIGINAL
    assert result.proposal.scenario == PROPOSAL
    assert result.evidence == EVIDENCE
    assert result.policy_version == "draft-v3"
    assert result.mode == "internal_simulation"
    with pytest.raises(FrozenInstanceError):
        result.proposal.scenario.costs[0].amount = Decimal("0")
    with pytest.raises(FrozenInstanceError):
        result.delta = Decimal("0")


@pytest.mark.parametrize(("q", "expected"), [("0", "-50"), ("1", "950")])
def test_contact_and_fixed_costs_survive_nonrenewal(q, expected):
    result = compare(replace(PROPOSAL, retention_probability=Decimal(q)))
    assert result.proposal.expected_contribution == Decimal(expected)


def test_preweighted_cost_is_deducted_once_even_alongside_conditional_cost():
    weighted = Cost("service", "already_weighted", Decimal("100"))
    fixed = PROPOSAL.costs[1:]
    equivalent = compare(replace(PROPOSAL, costs=(weighted, *fixed)))
    assert equivalent.proposal.expected_contribution == Decimal("450")
    mixed = compare(replace(PROPOSAL, costs=(*PROPOSAL.costs, replace(weighted, ref="follow-up"))))
    assert mixed.proposal.expected_contribution == Decimal("350")
    with pytest.raises(ValueError, match="duplicate"):
        compare(replace(PROPOSAL, costs=(*PROPOSAL.costs, weighted)))


@pytest.mark.parametrize("field", ["fixed_fee", "retention_probability", "allocation_basis"])
def test_missing_assumption_keeps_only_the_other_forecast(field):
    result = compare(replace(PROPOSAL, **{field: None}))
    assert result.original.expected_contribution == Decimal("670")
    assert result.proposal.expected_contribution is None
    assert field in result.proposal.missing_inputs
    assert result.delta is None


@pytest.mark.parametrize("cost", PROPOSAL.costs, ids=lambda cost: cost.kind)
def test_missing_category_or_unknown_amount_is_not_zero(cost):
    others = tuple(row for row in PROPOSAL.costs if row != cost)
    for costs in (others, (*others, replace(cost, amount=None))):
        result = compare(replace(PROPOSAL, costs=costs))
        assert result.proposal.missing_inputs
        assert result.proposal.expected_contribution is result.delta is None
    known = compare(replace(PROPOSAL, costs=(*others, replace(cost, amount=Decimal("0")))))
    assert known.delta is not None


@pytest.mark.parametrize("change", [
    {"currency": "USD"}, {"start": date(2027, 1, 2)}, {"end": date(2027, 12, 31)},
])
def test_reject_mixed_currency_or_different_period(change):
    with pytest.raises(ValueError, match="currency|period"):
        compare(replace(PROPOSAL, **change))


@pytest.mark.parametrize(("source", "purpose", "status"), [
    ("verified_customer", "commercial_assessment", "eligible_source"),
    ("verified_customer", "other", "restricted"),
    ("verified_customer", "unknown", "restricted"),
    ("self_reported", "commercial_assessment", "unknown"),
    ("unknown", "commercial_assessment", "unknown"),
    ("pool", "commercial_assessment", "unknown"),
    ("model", "commercial_assessment", "unknown"),
])
def test_customer_evidence_never_sets_price_or_becomes_a_score(source, purpose, status):
    evidence = replace(EVIDENCE, source=source, purpose=purpose)
    result = compare(evidence=evidence, policy_version="TBD")
    assert result.evidence == evidence
    assert result.customer_evidence_status == status
    assert result.proposal.expected_contribution == Decimal("450")
    assert result.mode == "internal_simulation"
    assert not hasattr(result, "customer_score")


def test_renewal_unknowns_are_not_erased_by_zero_probability_or_pool_results():
    unknown = replace(ORIGINAL, retention_probability=Decimal("0"), costs=(
        replace(ORIGINAL.costs[0], amount=None), *ORIGINAL.costs[1:],
    ))
    result = assess(original=unknown, proposal=replace(PROPOSAL, retention_probability=None),
                    evidence=replace(EVIDENCE, source="pool"), policy_version="TBD")
    assert result.original.missing_inputs == ("cost:service",)
    assert result.proposal.missing_inputs == ("retention_probability",)
    assert result.original.expected_contribution is result.proposal.expected_contribution is result.delta is None
    with pytest.raises(TypeError):
        replace(result.evidence, pool_return=Decimal("0.4"), customer_assets=Decimal("10000"))


def test_small_change_survives_low_caller_precision_and_replays_from_the_snapshot():
    revised = replace(ORIGINAL, fixed_fee=Decimal("1000.000001"), assumptions_version="new-price-v2")
    with localcontext() as context:
        context.prec = 4
        result = compare(revised)
    assert result.delta == Decimal("0.0000009")
    assert assess(original=result.original.scenario, proposal=result.proposal.scenario,
                  evidence=result.evidence, policy_version=result.policy_version) == result


@pytest.mark.parametrize("q", [Decimal("-0.01"), Decimal("1.01"), Decimal("NaN"), Decimal("Infinity"), 0.5, True])
def test_invalid_probability_is_not_clamped_or_coerced(q):
    with pytest.raises(ValueError, match="probability"):
        replace(PROPOSAL, retention_probability=q)


@pytest.mark.parametrize("amount", [
    Decimal("-1"), Decimal("NaN"), Decimal("Infinity"), Decimal("1E14"), Decimal("0.0000001"), 2.5,
])
def test_invalid_money_is_rejected_for_fees_and_costs(amount):
    with pytest.raises(ValueError, match="amount"):
        replace(PROPOSAL, fixed_fee=amount)
    with pytest.raises(ValueError, match="amount"):
        replace(PROPOSAL.costs[0], amount=amount)


def test_invalid_scope_metadata_or_mutable_lines_cannot_enter_a_snapshot():
    for change in ({"currency": "twd"}, {"end": ORIGINAL.start}, {"assumptions_version": " "},
                   {"allocation_basis": ""}, {"costs": list(ORIGINAL.costs)}):
        with pytest.raises(ValueError):
            replace(ORIGINAL, **change)
    with pytest.raises(ValueError, match="cost kind"):
        replace(ORIGINAL.costs[0], kind="unclassified")
    with pytest.raises(ValueError, match="time zone"):
        replace(EVIDENCE, as_of=datetime(2026, 12, 1))
    with pytest.raises(ValueError, match="purpose"):
        replace(EVIDENCE, purpose="unspecified")
    with pytest.raises(ValueError, match="policy version"):
        compare(policy_version="")


def test_trial_and_checkout_rejection_leave_business_records_unchanged(subscription_platform):
    demo, _, _, active = subscription_platform
    world = demo.world
    subscriptions = world.service("M02", "subscriptions")

    def snapshot():
        return (
            tuple(world.modules[key].repository.snapshot() for key in ("M01", "M02", "M10", "M12", "M14")),
            dict(subscriptions.records), dict(subscriptions.requests), tuple(world.events),
        )

    before = snapshot()
    result = compare(policy_version="TBD")
    assert result.mode == "internal_simulation"
    assert snapshot() == before
    # The existing member application endpoint cannot consume the forecast as a quote.
    demo.call("member-a", "POST", APPLICATIONS, {
        "plan_id": "standard_member", "preceding_contract_id": active["contract_id"],
        "assessment": {"mode": result.mode, "expected_contribution": str(result.proposal.expected_contribution)},
    }, expect=(422,))
    assert snapshot() == before
