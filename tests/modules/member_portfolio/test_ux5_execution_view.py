"""UX5-MEMBER-DEV-7: purpose-bound JSON projection of the existing execution_outcome.

execution_view.project adds no authorization, source lookup or computation of
its own. These tests reuse the DEV-2 `case` fixture (same M02 workspace,
authorization and synthetic statement provider) and only exercise the new
projection path: MemberPortfolioService.execution_outcome_view.
"""
from dataclasses import asdict, replace
from uuid import uuid4

import pytest

from longhao_platform.synthetic_identities import PERSONAS_BY_KEY
from longhao_platform.types import PlatformError, utc_now
from modules.member_portfolio import execution_view
from qa import test_ux_v4_member_portfolio as qa
from qa.test_ux_v4_member_portfolio import scenario  # noqa: F401
from test_ux5_execution_outcomes import Statements, case  # noqa: F401

ALLOWED_KEYS = {
    "decision_id", "purpose", "unavailable", "adoption_status", "execution_status",
    "report_id", "reported_at", "reported_execution_at", "verified_execution",
    "source_kind", "observed_at", "period_start", "period_end", "currency", "method",
    "gaps", "net_profit_minor", "change_minor", "version", "previous_version",
    "correction_reason", "evidence_ref",
}


def view_of(case, **kwargs):
    return case.service.execution_outcome_view(
        kwargs.pop("actor", case.reader), kwargs.pop("contract_id", case.binding.contract_id),
        kwargs.pop("decision_id", case.decision.id), **kwargs,
    )


def test_naive_serialization_leaks_identifiers_that_the_projection_must_not(case):
    """Reproduces the gap this card closes: without an explicit allow-list,
    a straightforward dataclasses.asdict of the existing outcome leaks the
    member/customer identifiers and the raw statement fills."""
    outcome = case.read()
    naive = str(asdict(outcome))
    assert str(case.binding.member_id) in naive
    assert str(case.binding.customer_id) in naive
    fill_id, = (fill.id for fill in case.provider.original.fills)
    assert str(fill_id) in naive


def test_projection_matches_existing_execution_outcome_authorization_and_recheck(case):
    before = case.snapshot()
    baseline = len(case.provider.queries)
    outcome = case.read()
    bare_call_cost = len(case.provider.queries) - baseline
    view = view_of(case)
    view_call_cost = len(case.provider.queries) - baseline - bare_call_cost
    assert view == execution_view.project(case.decision.id, outcome)
    assert view["net_profit_minor"] == 700 and view["version"] == 1 and view["unavailable"] is None
    # The view costs exactly one more execution_outcome call: no extra query path.
    assert view_call_cost == bare_call_cost
    assert case.snapshot() == before


def test_projection_never_includes_raw_identifiers_or_statement_fields(case):
    view = view_of(case)
    assert set(view.keys()) == ALLOWED_KEYS
    blob = str(view)
    fill_id, = (fill.id for fill in case.provider.original.fills)
    for needle in (str(case.binding.member_id), str(case.binding.customer_id),
                   str(case.binding.member_portfolio_ref), str(fill_id), str(case.provider.grant.id)):
        assert needle not in blob


def test_self_report_and_verified_dealing_are_disjoint_and_gaps_withhold_profit(case):
    p = case.provider
    view = view_of(case)
    assert (view["adoption_status"], view["execution_status"]) == ("adopted", "member_reported")
    assert view["verified_execution"] is True and view["net_profit_minor"] == 700
    # Member later marks not_adopted: self-report side flips, verified dealing is untouched.
    case.s.call(qa.MEMBER, "POST", case.path, {"adoption": "not_adopted"}, etag=case.receipt.etag)
    after = view_of(case)
    assert (after["adoption_status"], after["execution_status"]) == ("not_adopted", "unknown")
    assert after["verified_execution"] is True and after["net_profit_minor"] == 700
    # Missing a required period fact withholds the profit value but keeps dealing verified.
    p.rows = (replace(p.original, period=replace(p.original.period, costs_minor=None)),)
    gapped = view_of(case)
    assert gapped["verified_execution"] is True
    assert gapped["net_profit_minor"] is None and "costs" in gapped["gaps"]


def test_business_purpose_never_carries_self_report_and_cannot_reuse_service_grant(case):
    p = case.provider
    service_grant = p.grant
    denied = view_of(case, purpose="internal_business_analysis")
    assert denied["unavailable"] == "access_denied" and denied["net_profit_minor"] is None
    assert denied["adoption_status"] == "unknown" and denied["report_id"] is None
    for actor, purpose in (
        (PERSONAS_BY_KEY[qa.MEMBER].principal(), "internal_business_analysis"), (case.reader, "marketing"),
    ):
        with pytest.raises(PlatformError, match="MEMBER_PURPOSE_FORBIDDEN"):
            view_of(case, actor=actor, purpose=purpose)
    p.grant = replace(service_grant, id=uuid4(), purpose="internal_business_analysis")
    business = view_of(case, purpose="internal_business_analysis")
    assert business["net_profit_minor"] == 700
    assert business["adoption_status"] == "unknown" and business["report_id"] is None
    assert business["reported_at"] is None and business["reported_execution_at"] is None
    # The service purpose cannot borrow the business grant either.
    assert view_of(case)["unavailable"] == "access_denied"


def test_wrong_member_wrong_tenant_and_revocation_are_covered(case):
    other_member = PERSONAS_BY_KEY["member-b"].principal()
    for actor, status in (
        (replace(case.reader, tenant_id=uuid4()), 404), (PERSONAS_BY_KEY[qa.OTHER_ADVISOR].principal(), 404),
        (other_member, 404), (replace(case.reader, enabled=False), 403),
    ):
        with pytest.raises(PlatformError) as exc:
            view_of(case, actor=actor)
        assert exc.value.status == status
    case.provider.grant = replace(case.provider.grant, revoked_at=utc_now())
    assert view_of(case)["unavailable"] == "access_denied"


def test_source_unavailable_surfaces_as_provider_unavailable_not_an_error(case):
    def offline():
        raise TimeoutError

    case.provider.on_read = offline
    view = view_of(case)
    assert view["unavailable"] == "provider_unavailable" and view["net_profit_minor"] is None
    assert view["verified_execution"] is None


def test_version_change_during_read_is_rejected_not_silently_projected(case):
    case.provider.on_read = lambda: qa.consent(case.s, case.route, case.receipt.etag, scopes=())
    with pytest.raises(PlatformError, match="MEMBER_WORKSPACE_CHANGED|MEMBER_WORKSPACE_NOT_FOUND"):
        view_of(case)


def test_correction_chain_is_traceable_and_cancellation_withholds_profit(case):
    p, first = case.provider, case.provider.original
    fill, = first.fills
    v1 = view_of(case)
    assert (v1["version"], v1["previous_version"], v1["net_profit_minor"]) == (1, None, 700)
    assert v1["correction_reason"] is None and v1["evidence_ref"] == first.evidence_sha256
    corrected = replace(
        first, version=2, evidence_sha256="b" * 64, previous_sha256=first.evidence_sha256,
        observed_at=utc_now(), correction_reason="late fill and corrected valuation",
        period=replace(first.period, closing_before_costs_minor=9900),
    )
    p.rows = (first, corrected)
    p.grant = replace(p.grant, head_version=2, head_sha256=corrected.evidence_sha256)
    v2 = view_of(case)
    assert (v2["version"], v2["previous_version"]) == (2, 1)
    assert v2["correction_reason"] == "late fill and corrected valuation"
    assert (v2["net_profit_minor"], v2["change_minor"]) == (-400, -1100)
    assert v2["evidence_ref"] == "b" * 64
    cancelled = replace(
        corrected, version=3, evidence_sha256="c" * 64, previous_sha256=corrected.evidence_sha256,
        observed_at=utc_now(), correction_reason="remaining fill cancelled", cancelled_fill_ids=(fill.id,),
    )
    p.rows = (first, corrected, cancelled)
    p.grant = replace(p.grant, head_version=3, head_sha256=cancelled.evidence_sha256)
    v3 = view_of(case)
    assert v3["version"] == 3 and v3["net_profit_minor"] is None and "execution" in v3["gaps"]
    assert v3["verified_execution"] is None
