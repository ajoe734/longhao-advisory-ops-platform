"""Exact UC-13-B comparisons against rational expectations for synthetic terms."""
from dataclasses import replace
from decimal import MAX_EMAX, MIN_ETINY, ROUND_DOWN, Decimal, Inexact, localcontext
from fractions import Fraction

import pytest

from modules.pricing.assessment import Cost, assess
from test_ux5_value_assessment import EVIDENCE, ORIGINAL, PROPOSAL, compare


THIRDS = Decimal("0." + "3" * 60)


@pytest.mark.parametrize("precision", [2, 28, 120])
@pytest.mark.parametrize("q", [THIRDS, Decimal("0.9"), Decimal("1E-2500")])
def test_exact_proposal_and_delta_across_caller_contexts(q, precision):
    proposal = replace(PROPOSAL, retention_probability=q)
    expected = Fraction(q) * 1000 - 50
    with localcontext() as caller:
        caller.prec = precision
        caller.rounding = ROUND_DOWN
        caller.Emin, caller.Emax = -2, 2
        caller.traps[Inexact] = True
        caller.clear_flags()
        result = compare(proposal)
        assert not any(caller.flags.values())
        assert caller.prec == precision
    assert result.original.expected_contribution == 670
    assert Fraction(result.proposal.expected_contribution) == expected
    assert Fraction(result.delta) == expected - 670
    assert result.proposal.scenario is proposal


@pytest.mark.parametrize("direction", [1, -1])
def test_last_probability_digit_survives_cancellation_and_six_place_money(direction):
    # Only one millionth remains after the renewal cost, against 50 in fixed costs.
    low = replace(PROPOSAL, fixed_fee=Decimal("200.000001"), retention_probability=Decimal("0.5"))
    high = replace(low, retention_probability=Decimal("0.5" + "0" * 118 + "1"))
    original, proposal = (low, high) if direction == 1 else (high, low)
    result = assess(original=original, proposal=proposal, evidence=EVIDENCE, policy_version="draft-v3")
    assert Fraction(result.delta) == Fraction(direction, 10**126)


@pytest.mark.parametrize("q", [Decimal("0"), Decimal("1"), THIRDS])
def test_large_cost_totals_and_preweighted_lines_count_once(q):
    amount = Decimal("99999999999999.999999")
    costs = tuple(Cost(f"service-{i}", "on_renewal", amount) for i in range(101))
    weighted = Cost("weighted", "already_weighted", Decimal("0.000001"))
    proposal = replace(PROPOSAL, fixed_fee=amount, retention_probability=q,
                       costs=(*costs, weighted, *PROPOSAL.costs[1:]))
    result = compare(proposal)
    expected = -100 * Fraction(amount) * Fraction(q) - Fraction(1, 10**6) - 50
    assert Fraction(result.proposal.expected_contribution) == expected
    assert Fraction(result.delta) == expected - 670


def test_missing_cost_leaves_the_precise_side_intact_and_explicit_zero_is_known():
    original = replace(ORIGINAL, retention_probability=THIRDS)
    contact = PROPOSAL.costs[1]
    for value in (None, Decimal("0")):
        costs = (PROPOSAL.costs[0], replace(contact, amount=value), *PROPOSAL.costs[2:])
        proposal = replace(PROPOSAL, costs=costs)
        result = assess(original=original, proposal=proposal, evidence=EVIDENCE, policy_version="draft-v3")
        baseline = Fraction(THIRDS) * 800 - 50
        assert Fraction(result.original.expected_contribution) == baseline
        if value is None:
            assert result.proposal.missing_inputs == ("cost:outreach",)
            assert result.proposal.expected_contribution is result.delta is None
        else:
            assert result.proposal.missing_inputs == ()
            assert result.proposal.expected_contribution == 480
            assert Fraction(result.delta) == 480 - baseline


@pytest.mark.parametrize("q", [Decimal(f"0E{MIN_ETINY}"), Decimal(f"-0E+{MAX_EMAX}")])
def test_extreme_zero_exponents_do_not_expand_or_hide_fixed_costs(q):
    result = compare(replace(PROPOSAL, retention_probability=q))
    assert result.proposal.expected_contribution == -50
    assert result.delta == -720


def test_compact_exponent_cannot_force_unbounded_expansion_or_return_a_rounded_forecast():
    proposal = replace(PROPOSAL, retention_probability=Decimal("1E-2000000"))
    with pytest.raises(ValueError, match="decimal expansion"):
        compare(proposal)
    # The same exponent needs no padding for an unknown or a zero margin.
    assert compare(replace(proposal, fixed_fee=None)).proposal.missing_inputs == ("fixed_fee",)
    assert compare(replace(proposal, fixed_fee=Decimal("200"))).proposal.expected_contribution == -50


def test_long_coefficient_keeps_its_last_digit():
    q = Decimal("0." + "7" * 5000 + "1")
    result = compare(replace(PROPOSAL, retention_probability=q))
    assert Fraction(result.delta) == Fraction(q) * 1000 - 720
