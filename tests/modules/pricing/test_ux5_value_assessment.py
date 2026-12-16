"""UC-13-B synthetic assumptions. No customer results or live providers."""
from dataclasses import FrozenInstanceError, replace
from datetime import UTC, date, datetime
from decimal import Decimal

import pytest

from modules.pricing.assessment import Cost, Evidence, Scenario, assess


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
