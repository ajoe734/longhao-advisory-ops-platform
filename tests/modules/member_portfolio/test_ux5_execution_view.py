"""UX5-MEMBER-DEV-7: purpose-bound JSON projection of the existing execution_outcome.

execution_view.project adds no authorization, source lookup or computation of
its own. These tests reuse the DEV-2 `case` fixture (same M02 workspace,
authorization and synthetic statement provider) and only exercise the new
projection path: MemberPortfolioService.execution_outcome_view.
"""
import json
from dataclasses import asdict, replace
from datetime import datetime, timedelta, timezone
from time import sleep
from uuid import uuid4

import pytest

from longhao_platform.synthetic_identities import PERSONAS_BY_KEY
from longhao_platform.types import PlatformError, utc_now
from modules.member_portfolio import execution_view
from modules.member_portfolio.ports import MemberFill
from qa import test_ux_v4_member_portfolio as qa
from qa.test_ux_v4_member_portfolio import scenario  # noqa: F401
from test_ux5_execution_outcomes import Statements, case  # noqa: F401

ALLOWED_KEYS = {
    "decision_id", "purpose", "unavailable", "adoption_status", "execution_status",
    "report_id", "reported_at", "reported_execution_at", "verified_execution",
    "source_kind", "observed_at", "period_start", "period_end", "currency", "method",
    "gaps", "net_profit_minor", "change_minor", "version", "previous_version",
    "correction_reason", "evidence_ref",
    "member_return_bps", "return_method_status", "model_reference", "pool_reference",
    "original_version", "original_net_profit_minor", "original_currency", "original_period_start", "original_period_end",
    "previous_net_profit_minor", "previous_currency", "previous_period_start", "previous_period_end",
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
    # Even with a provider commercial grant, missing member consent stays access_denied.
    p.grant = replace(service_grant, id=uuid4(), purpose="internal_business_analysis")
    assert view_of(case, purpose="internal_business_analysis")["unavailable"] == "access_denied"
    # Grant member workspace commercial consent explicitly.
    consent_etag = case.s.call(qa.MEMBER, "GET", case.route).etag
    granted = qa.consent(case.s, case.route, consent_etag, scopes=(qa.ANALYSIS, qa.REPORTING, "internal_business_analysis"))
    assert granted.status == 200
    # Bound the statement by actual post-consent reads, even on fast runners.
    post_start = utc_now()
    updated_binding = qa.get_binding(case.s, str(case.binding.member_portfolio_ref))
    target = replace(p.grant.target, binding=updated_binding)
    p.grant = replace(p.grant, target=target)
    p.rows = tuple(replace(r, target=target) for r in p.rows)
    # Pre-commercial facts cannot be pulled retroactively into commercial analysis.
    assert view_of(case, purpose="internal_business_analysis")["unavailable"] == "invalid_source"
    post_end = utc_now()
    assert post_start < post_end <= utc_now()
    post_row = replace(
        p.original, target=target, evidence_sha256="d" * 64, observed_at=post_end,
        fills=(replace(p.original.fills[0], executed_at=post_start),),
        period=replace(p.original.period, start=post_start, end=post_end),
    )
    p.grant = replace(p.grant, valid_from=post_start, head_sha256="d" * 64)
    p.rows = (post_row,)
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
    # Reason is a closed-set classification derived from the structural diff
    # against the prior revision, never the source's raw free text (F1).
    assert v2["correction_reason"] == "valuation_adjusted"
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
    assert v3["correction_reason"] == "fill_cancelled"
    assert "remaining fill cancelled" not in json.dumps(v3)
    assert v3["verified_execution"] is None


def _enable_commercial(case):
    consent_etag = case.s.call(qa.MEMBER, "GET", case.route).etag
    granted = qa.consent(case.s, case.route, consent_etag, scopes=(qa.ANALYSIS, qa.REPORTING, "internal_business_analysis"))
    assert granted.status == 200
    updated_binding = qa.get_binding(case.s, str(case.binding.member_portfolio_ref))
    target = replace(case.provider.grant.target, binding=updated_binding)
    case.provider.grant = replace(case.provider.grant, target=target)
    case.provider.rows = tuple(replace(r, target=target) for r in case.provider.rows)
    # Return the commercial grant timestamp so callers construct NEW post-commercial facts explicitly.
    return utc_now()


def _post_commercial_chain(rows, target, start):
    """Build fresh post-commercial revisions preserving revision count, fills, and period semantics."""
    out = []
    prior_sha = None
    common_end = start + timedelta(microseconds=200)
    for idx, row in enumerate(rows):
        obs = start + timedelta(microseconds=(idx + 1) * 200)
        sha = f"{(idx + 10):x}" * 64
        sha = sha[:64]
        fills = tuple(replace(f, executed_at=start + timedelta(microseconds=100)) for f in row.fills)
        period = row.period
        if period is not None:
            p_start = start if (period.start is None or period.start.tzinfo is not None) else period.start
            p_end = period.end
            if p_end is not None and p_end.tzinfo is not None and p_end.year < 9999:
                p_end = common_end
            period = replace(period, start=p_start, end=p_end)
        out.append(replace(
            row, target=target, evidence_sha256=sha, previous_sha256=prior_sha,
            observed_at=obs, fills=fills, period=period,
        ))
        prior_sha = sha
    sleep(0.005)
    return tuple(out)


def test_correction_reason_never_echoes_a_source_controlled_fill_identifier(case):
    """Codex retest F1 (high): a correction row whose free-text
    `correction_reason` embeds the cancelled fill's own UUID must not leak
    that UUID through the projection, for either purpose's own grant."""
    p, r = case.provider, case.provider.original
    fid, = (fill.id for fill in r.fills)
    v2 = replace(
        r, version=2, previous_sha256=r.evidence_sha256, evidence_sha256="b" * 64,
        observed_at=utc_now(), cancelled_fill_ids=(fid,), correction_reason=f"Reversal of fill {fid}",
    )
    p.rows = (r, v2)
    service_grant = replace(p.grant, head_version=2, head_sha256=v2.evidence_sha256)
    p.grant = service_grant
    service_view = view_of(case)
    assert str(fid) not in json.dumps(service_view)
    assert service_view["correction_reason"] == "fill_cancelled"
    assert service_view["net_profit_minor"] is None and "execution" in service_view["gaps"]
    # Commercial purpose requires separate member workspace consent as well as a provider grant.
    p.grant = replace(service_grant, id=uuid4(), purpose="internal_business_analysis")
    assert view_of(case, purpose="internal_business_analysis")["unavailable"] == "access_denied"
    comm_start = _enable_commercial(case)
    assert view_of(case, purpose="internal_business_analysis")["unavailable"] == "invalid_source"
    comm_rows = _post_commercial_chain((r, v2), p.grant.target, comm_start)
    p.rows = comm_rows
    p.grant = replace(p.grant, valid_from=comm_start, head_version=2, head_sha256=comm_rows[-1].evidence_sha256)
    business_view = view_of(case, purpose="internal_business_analysis")
    assert str(fid) not in json.dumps(business_view)
    assert business_view["correction_reason"] == "fill_cancelled"
    assert business_view["net_profit_minor"] is None and "execution" in business_view["gaps"]
    # The service grant cannot be reused by the business read either way.
    p.rows = tuple(replace(row, target=p.grant.target) for row in (r, v2))
    p.grant = replace(service_grant, target=p.grant.target)
    assert view_of(case)["correction_reason"] == "fill_cancelled"


def test_currency_only_passes_a_legal_code_never_the_tainted_source_string(case):
    """Codex retest F1 (high): a source that writes an internal identifier
    into `period.currency` must not have that string echoed back; it must
    read as an unavailable (null) currency, same as any other invalid code."""
    p, r = case.provider, case.provider.original
    tainted = f"TWD ({case.binding.customer_id})"
    p.rows = (replace(r, period=replace(r.period, currency=tainted)),)
    service_view = view_of(case)
    assert str(case.binding.customer_id) not in json.dumps(service_view)
    assert service_view["currency"] is None
    assert "valuation" in service_view["gaps"] and service_view["net_profit_minor"] is None
    service_grant = p.grant
    p.grant = replace(service_grant, id=uuid4(), purpose="internal_business_analysis")
    comm_start = _enable_commercial(case)
    comm_rows = _post_commercial_chain(p.rows, p.grant.target, comm_start)
    p.rows = comm_rows
    p.grant = replace(p.grant, valid_from=comm_start, head_sha256=comm_rows[-1].evidence_sha256)
    business_view = view_of(case, purpose="internal_business_analysis")
    assert str(case.binding.customer_id) not in json.dumps(business_view)
    assert business_view["currency"] is None
    assert "valuation" in business_view["gaps"] and business_view["net_profit_minor"] is None


def test_period_endpoints_without_timezone_withhold_as_null_not_host_local_time(case):
    """Codex retest F2 (medium): a naive `period.start`/`period.end` must
    project as null and keep the existing period gap, instead of silently
    reinterpreting the naive value in the host's local timezone."""
    p, r = case.provider, case.provider.original
    old = p.grant.valid_from - timedelta(days=1)
    naive_start = old.replace(tzinfo=None)
    p.rows = (replace(r, period=replace(r.period, start=naive_start)),)
    start_view = view_of(case)
    assert start_view["period_start"] is None
    assert "period" in start_view["gaps"] and start_view["net_profit_minor"] is None
    naive_end = r.period.end.replace(tzinfo=None)
    p.rows = (replace(r, period=replace(r.period, end=naive_end)),)
    end_view = view_of(case)
    assert end_view["period_end"] is None
    assert "period" in end_view["gaps"] and end_view["net_profit_minor"] is None


def test_period_endpoints_convert_a_valid_non_utc_offset_to_utc(case):
    """Codex retest F2 (medium) positive case: a source that reports in a
    valid +08:00 offset still converts correctly to a UTC `Z` instant."""
    p, r = case.provider, case.provider.original
    plus_eight = timezone(timedelta(hours=8))
    shifted = replace(r.period, start=r.period.start.astimezone(plus_eight),
                      end=r.period.end.astimezone(plus_eight))
    p.rows = (replace(r, period=shifted),)
    view = view_of(case)
    assert view["period_start"] == execution_view._iso(r.period.start)
    assert view["period_end"] == execution_view._iso(r.period.end)
    assert view["net_profit_minor"] == 700


@pytest.mark.parametrize("purpose", ["service", "internal_business_analysis"])
def test_mixed_fill_and_valuation_change_is_other_not_valuation_adjusted(case, purpose):
    """Codex retest F3 (medium): a correction that both adds a dealing fill
    and updates a period fact must not be classified as a pure valuation
    correction for either purpose — a change in active fills takes priority
    over diffing the period, and the free-text reason embedding the new
    fill's id must not leak either way."""
    p, r = case.provider, case.provider.original
    f = r.fills[0]
    late = MemberFill(uuid4(), f.executed_at)
    v2 = replace(
        r, version=2, previous_sha256=r.evidence_sha256, evidence_sha256="b" * 64,
        observed_at=utc_now(), correction_reason=f"late fees {late.id}",
        fills=(f, late), period=replace(r.period, costs_minor=200),
    )
    p.rows = (r, v2)
    p.grant = replace(p.grant, id=uuid4(), purpose=purpose, head_version=2, head_sha256=v2.evidence_sha256)
    if purpose == "internal_business_analysis":
        comm_start = _enable_commercial(case)
        comm_rows = _post_commercial_chain(p.rows, p.grant.target, comm_start)
        p.rows = comm_rows
        p.grant = replace(p.grant, valid_from=comm_start, head_version=2, head_sha256=comm_rows[-1].evidence_sha256)
    view = view_of(case, purpose=purpose)
    assert (view["net_profit_minor"], view["change_minor"]) == (600, -100)
    assert view["correction_reason"] == "other"
    assert str(late.id) not in json.dumps(view)


@pytest.mark.parametrize("purpose", ["service", "internal_business_analysis"])
def test_adding_the_first_dealing_fill_is_other_not_valuation_adjusted(case, purpose):
    """Second F3 regression, for either purpose: moving from no dealing
    evidence to a first fill (verified_execution unknown -> True) is a
    dealing change, not a valuation-only correction, even though the period
    facts also change in the same revision."""
    p, r = case.provider, case.provider.original
    v1 = replace(r, fills=(), period=replace(r.period, costs_minor=0))
    v2 = replace(
        v1, version=2, previous_sha256=v1.evidence_sha256, evidence_sha256="b" * 64,
        observed_at=utc_now(), correction_reason="first statement received",
        fills=r.fills, period=replace(v1.period, costs_minor=100),
    )
    p.rows = (v1, v2)
    p.grant = replace(p.grant, id=uuid4(), purpose=purpose, head_version=2, head_sha256=v2.evidence_sha256)
    if purpose == "internal_business_analysis":
        comm_start = _enable_commercial(case)
        comm_rows = _post_commercial_chain(p.rows, p.grant.target, comm_start)
        p.rows = comm_rows
        p.grant = replace(p.grant, valid_from=comm_start, head_version=2, head_sha256=comm_rows[-1].evidence_sha256)
    view = view_of(case, purpose=purpose)
    assert view["verified_execution"] is True
    assert view["correction_reason"] == "other"


def test_only_adding_a_fill_without_a_valuation_change_is_other(case):
    """F3 fill-only regression: a dealing change with no period diff at all
    is still a dealing change, not left to default toward
    valuation_adjusted just because the period happens to be unchanged."""
    p, r = case.provider, case.provider.original
    f = r.fills[0]
    late = MemberFill(uuid4(), f.executed_at)
    v2 = replace(
        r, version=2, previous_sha256=r.evidence_sha256, evidence_sha256="b" * 64,
        observed_at=utc_now(), correction_reason="late fill, no valuation change",
        fills=(f, late),
    )
    p.rows = (r, v2)
    p.grant = replace(p.grant, head_version=2, head_sha256=v2.evidence_sha256)
    assert view_of(case)["correction_reason"] == "other"


def test_duplicate_fill_entries_still_match_prior_version_for_classification(case):
    """F3 duplicate regression: restating the same fill twice in one version
    must not look like a dealing change once outcomes.py's own dedup
    collapses it back to the same single active fill as the prior version."""
    p, r = case.provider, case.provider.original
    f = r.fills[0]
    v2 = replace(
        r, version=2, previous_sha256=r.evidence_sha256, evidence_sha256="b" * 64,
        observed_at=utc_now(), correction_reason="late fees, same fill restated twice",
        fills=(f, f), period=replace(r.period, closing_before_costs_minor=9900),
    )
    p.rows = (r, v2)
    p.grant = replace(p.grant, head_version=2, head_sha256=v2.evidence_sha256)
    assert view_of(case)["correction_reason"] == "valuation_adjusted"


def test_cancellation_takes_priority_over_a_concurrent_fill_addition(case):
    """F3 priority regression: a version that both adds a fill and cancels
    an existing one is classified fill_cancelled, not other — cancellation
    keeps priority over any other concurrent dealing change."""
    p, r = case.provider, case.provider.original
    f = r.fills[0]
    late = MemberFill(uuid4(), f.executed_at)
    v2 = replace(
        r, version=2, previous_sha256=r.evidence_sha256, evidence_sha256="b" * 64,
        observed_at=utc_now(), correction_reason="late fill plus a cancellation",
        fills=(f, late), cancelled_fill_ids=(f.id,),
    )
    p.rows = (r, v2)
    p.grant = replace(p.grant, head_version=2, head_sha256=v2.evidence_sha256)
    assert view_of(case)["correction_reason"] == "fill_cancelled"


@pytest.mark.parametrize("purpose", ["service", "internal_business_analysis"])
def test_period_end_overflowing_utc_conversion_withholds_as_null_not_raising(case, purpose):
    """Codex retest F4 (low): a timezone-aware period end whose UTC-equivalent
    instant overflows datetime's representable range must not crash the
    read for either purpose; it stays null like any other unavailable
    timestamp while the existing gap and empty profit are unaffected."""
    p, r = case.provider, case.provider.original
    end = datetime.fromisoformat("9999-12-31T23:59:59-05:00")
    p.rows = (replace(r, period=replace(r.period, complete=False, end=end)),)
    p.grant = replace(p.grant, id=uuid4(), purpose=purpose)
    if purpose == "internal_business_analysis":
        comm_start = _enable_commercial(case)
        comm_rows = _post_commercial_chain(p.rows, p.grant.target, comm_start)
        p.rows = comm_rows
        p.grant = replace(p.grant, valid_from=comm_start, head_sha256=comm_rows[-1].evidence_sha256)
    outcome = case.read(purpose=purpose)
    assert outcome.current.gaps == ("period",) and outcome.current.net_profit_minor is None
    view = view_of(case, purpose=purpose)
    assert view["period_end"] is None
    assert "period" in view["gaps"] and view["net_profit_minor"] is None


def test_period_end_in_range_offset_still_converts_to_utc(case):
    """F4 regression: an equally extreme calendar date in an offset whose
    UTC equivalent stays in range must still convert, confirming the fix
    withholds only the specific instant that overflows."""
    p, r = case.provider, case.provider.original
    end = datetime.fromisoformat("9999-12-31T23:59:59+08:00")
    p.rows = (replace(r, period=replace(r.period, complete=False, end=end)),)
    view = view_of(case)
    assert view["period_end"] == "9999-12-31T15:59:59Z"
