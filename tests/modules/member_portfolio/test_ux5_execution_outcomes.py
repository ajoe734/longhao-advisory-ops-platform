"""UC-10-B/C through the M02 workspace, with a synthetic statement provider only."""
from dataclasses import replace
from datetime import timedelta
from types import SimpleNamespace
from uuid import uuid4

import pytest

from longhao_platform.bus import CommandBus
from longhao_platform.synthetic_identities import PERSONAS_BY_KEY
from longhao_platform.types import PlatformError, utc_now
from modules.member_portfolio.ports import (
    ExecutionAccess, ExecutionRevision, ExecutionTarget, MemberFill, PeriodFacts,
)
from modules.member_portfolio.service import AGGREGATE, ANALYSIS, MemberPortfolioService
from modules.member_portfolio.synthetic import SyntheticMemberEligibility
from qa import test_ux_v4_member_portfolio as qa
from qa.test_ux_v4_member_portfolio import scenario, validator  # noqa: F401


class Statements:
    """Pre-existing, reader-specific permission and immutable synthetic statements."""

    def __init__(self, target, reader):
        now = utc_now()
        self.grant = ExecutionAccess(
            uuid4(), target, reader.actor_id, "service", target.binding.bound_at,
            now + timedelta(hours=1), None, uuid4(), 1, "a" * 64,
        )
        self.original = ExecutionRevision(
            target, self.grant.source_id, "verified_member_statement", 1, "a" * 64, now,
            (MemberFill(uuid4(), target.decision.published_at),), (),
            PeriodFacts(target.decision.published_at, now, True, "TWD", 10000, 11000, 200, 100, True),
        )
        self.rows = (self.original,)
        self.queries = []
        self.reads = []
        self.on_read = None

    def access(self, target, reader_id, purpose):
        self.queries.append((target, reader_id, purpose))
        return self.grant

    def revisions(self, access):
        self.reads.append(access)
        if self.on_read:
            self.on_read()
        return self.rows


@pytest.fixture
def case(scenario):
    s, runtime, _, entry = scenario
    route = qa.workspace(entry)
    auth = qa.consent(s, route, s.call(qa.MEMBER, "GET", route).etag)
    bound = qa.bind(s, route, auth.etag, qa.source_for(s, entry))
    binding = qa.get_binding(s, s.call(qa.MEMBER, "GET", route).body["member_portfolio_ref"])
    decision = qa.decision_for(s, binding)
    path = f"{route}/decisions/{decision.id}/adoption-reports"
    receipt = s.call(qa.MEMBER, "POST", path, {
        "adoption": "adopted", "executed_at": qa.iso(decision.published_at),
    }, etag=bound.etag)
    reader = PERSONAS_BY_KEY[qa.ADVISOR].principal()
    provider = Statements(ExecutionTarget(binding, decision), reader)
    # Share the actual HTTP aggregate and M01/M02 repositories. Register the
    # extra service on its own command bus so no live handler is replaced.
    service = MemberPortfolioService(
        SimpleNamespace(store=runtime.store, commands=CommandBus(runtime.store)),
        SyntheticMemberEligibility(s.world), s.service("M02", "member_portfolio_inputs"),
        executions=provider,
    )

    def read(actor=reader, contract_id=binding.contract_id, decision_id=decision.id, purpose="service"):
        return service.execution_outcome(actor, contract_id, decision_id, purpose=purpose)

    def snapshot():
        return (runtime.store.aggregate(binding.tenant_id, AGGREGATE, binding.contract_id),
                runtime.store.audits(), runtime.store.outbox())

    return SimpleNamespace(s=s, service=service, route=route, reader=reader, binding=binding,
                           decision=decision, receipt=receipt, path=path, provider=provider,
                           read=read, snapshot=snapshot)


def _validate_workspace(validator, view):
    schema_enum = (
        validator.schema["components"]["schemas"]["MemberPortfolioWorkspace"]
        ["properties"]["allowed_actions"]["items"]["enum"]
    )
    if "request_member_data_update" in schema_enum:
        qa.validate(validator, "MemberPortfolioWorkspace", view)
    else:
        qa.validate(validator, "MemberPortfolioWorkspace", {
            **view,
            "allowed_actions": [act for act in view["allowed_actions"] if act in schema_enum],
        })


def test_same_report_four_sources_keep_public_response_and_store_unchanged(case, validator):
    p = case.provider
    row, grant = p.original, p.grant
    before = case.snapshot()
    public = case.s.call(qa.ADVISOR, "GET", case.route)
    _validate_workspace(validator, public.body)
    assert public.body["decisions"][0]["execution_status"] == "member_reported"
    wrong = replace(row.target, binding=replace(case.binding, member_id=uuid4()))
    for source, permission, verified, profit, reason in (
        (row, grant, True, 700, None),
        (replace(row, period=replace(row.period, costs_minor=None)), grant, True, None, None),
        (replace(row, target=wrong), grant, None, None, "invalid_source"),
        (row, replace(grant, revoked_at=utc_now()), None, None, "access_denied"),
    ):
        p.rows, p.grant = (source,), permission
        outcome = case.read()
        assert outcome.report_id == case.receipt.body["adoption_report_id"]
        assert outcome.reported_execution_at == qa.iso(case.decision.published_at)
        assert (outcome.adoption_status, outcome.execution_status) == ("adopted", "member_reported")
        assert outcome.verified_execution is verified and outcome.unavailable == reason
        if verified:
            assert outcome.current.net_profit_minor == profit
            assert outcome.current.gaps == (() if profit is not None else ("costs",))
            assert outcome.access == grant and outcome.current.evidence == source
        else:
            assert outcome.current is None and outcome.access is None
        queries = len(p.queries)
        assert case.service.detail(case.reader, case.binding.contract_id) == public.body
        again = case.s.call(qa.ADVISOR, "GET", case.route)
        assert (again.body, again.etag) == (public.body, public.etag)
        assert len(p.queries) == queries
        assert case.snapshot() == before
    assert p.reads == [grant] * 3


def test_no_statement_or_unverified_source_never_promotes_self_report(case):
    p = case.provider
    before = case.snapshot()
    case.service.executions = None
    alone = case.read()
    assert alone.unavailable == "no_provider" and alone.execution_status == "member_reported"
    assert alone.verified_execution is None and alone.current is None
    case.service.executions = p
    p.rows = ()
    assert case.read().unavailable == "no_source"
    for kind in ("member_self_report", "authorized_member_snapshot", "model_pool", "model", "delivery"):
        p.rows = (replace(p.original, source_kind=kind),)
        assert case.read().current is None, kind

    def offline():
        raise TimeoutError

    p.on_read = offline
    assert case.read().unavailable == "provider_unavailable"
    assert case.snapshot() == before


def test_missing_facts_preserve_execution_only_and_zero_is_explicit(case):
    p = case.provider
    row, facts = p.original, p.original.period
    before = case.snapshot()
    for gap, change in (
        ("period", dict(start=None)), ("period", dict(end=None)), ("period", dict(complete=False)),
        ("period", dict(end=facts.start)), ("period", dict(start=facts.start.replace(tzinfo=None))),
        ("period", dict(start=facts.start + timedelta(microseconds=1))),
        ("period", dict(end=facts.end + timedelta(days=1))),
        ("valuation", dict(opening_minor=None)), ("valuation", dict(closing_before_costs_minor=None)),
        ("valuation", dict(currency="USD")), ("costs", dict(historical_costs_complete=False)),
        ("cash_flow", dict(net_external_flow_minor=None)), ("costs", dict(costs_minor=-1)),
        ("costs", dict(costs_minor=False)), ("costs", dict(costs_minor=None)),
    ):
        p.rows = (replace(row, period=replace(facts, **change)),)
        result = case.read()
        assert result.verified_execution is True
        assert gap in result.current.gaps and result.current.net_profit_minor is None, change
    p.rows = (replace(row, period=None),)
    assert case.read().current.gaps == ("period", "valuation", "cash_flow", "costs")
    p.rows = (replace(row, period=replace(facts, closing_before_costs_minor=10000,
                                          net_external_flow_minor=0, costs_minor=0)),)
    assert case.read().current.net_profit_minor == 0
    assert case.snapshot() == before


def test_source_must_match_current_owner_contract_publication_and_versions(case):
    p = case.provider
    row, grant = p.original, p.grant
    before = case.snapshot()
    for field in ("tenant_id", "member_id", "customer_id", "contract_id", "member_portfolio_ref",
                  "authorization_id", "authorization_record_id", "entitlement_id", "source_snapshot_id",
                  "profile_version", "authorization_version", "entitlement_version", "agent_ref"):
        old = getattr(case.binding, field)
        value = old + 1 if isinstance(old, int) else "other" if isinstance(old, str) else uuid4()
        target = replace(row.target, binding=replace(case.binding, **{field: value}))
        p.rows = (replace(row, target=target),)
        assert case.read().unavailable == "invalid_source", field
    for field in ("id", "publication_id", "report_version_id", "recipient_customer_id"):
        target = replace(row.target, decision=replace(case.decision, **{field: uuid4()}))
        p.rows = (replace(row, target=target),)
        assert case.read().unavailable == "invalid_source", field
    fill, = row.fills
    for change in (
        dict(source_id=uuid4()), dict(evidence_sha256="b" * 64), dict(version=2),
        dict(observed_at=utc_now() + timedelta(hours=1)), dict(observed_at=utc_now().replace(tzinfo=None)),
        dict(fills=(replace(fill, executed_at=case.binding.bound_at - timedelta(days=1)),)),
        dict(fills=(replace(fill, executed_at=row.observed_at + timedelta(seconds=1)),)),
        dict(fills=(replace(fill, executed_at=fill.executed_at.replace(tzinfo=None)),)),
    ):
        p.rows = (replace(row, **change),)
        assert case.read().unavailable == "invalid_source", change
    reads = len(p.reads)
    for change in (
        dict(target=target), dict(reader_id=uuid4()), dict(valid_until=utc_now()),
        dict(valid_from=utc_now() + timedelta(seconds=60)), dict(head_sha256=""),
    ):
        p.grant = replace(grant, **change)
        assert case.read().unavailable == "access_denied", change
    assert len(p.reads) == reads and case.snapshot() == before


def test_business_requires_separate_reader_permission_and_never_reuses_reporting(case):
    p = case.provider
    before = case.snapshot()
    purpose = "internal_business_analysis"
    assert case.read().current.net_profit_minor == 700
    service_grant = p.grant
    denied = case.read(purpose=purpose)
    assert denied.unavailable == "access_denied"
    assert denied.report_id is None and denied.current is None and denied.access is None
    assert p.reads == [service_grant]
    for actor, use in ((PERSONAS_BY_KEY[qa.MEMBER].principal(), purpose), (case.reader, "marketing")):
        with pytest.raises(PlatformError, match="MEMBER_PURPOSE_FORBIDDEN"):
            case.read(actor=actor, purpose=use)
    # Even if the external provider supplies a commercial grant, without the member's
    # workspace consent for internal_business_analysis it stays denied with zero reads.
    p.grant = replace(service_grant, id=uuid4(), purpose=purpose)
    assert case.read(purpose=purpose).unavailable == "access_denied"
    assert p.reads == [service_grant]
    # Grant member workspace commercial scope explicitly (service grant remains separate).
    consent_etag = case.s.call(qa.MEMBER, "GET", case.route).etag
    granted = qa.consent(case.s, case.route, consent_etag, scopes=(qa.ANALYSIS, qa.REPORTING, purpose))
    assert granted.status == 200
    # Re-pin target to the bumped authorization_record_id/version on the fake provider grant.
    updated_binding = qa.get_binding(case.s, str(case.binding.member_portfolio_ref))
    comm_target = replace(p.grant.target, binding=updated_binding)
    # Pre-commercial facts MUST be rejected (no retroactive commercial analysis of earlier period).
    pre_rows = tuple(replace(r, target=comm_target) for r in p.rows)
    p.grant = replace(p.grant, target=comm_target)
    p.rows = pre_rows
    assert case.read(purpose=purpose).unavailable == "invalid_source"
    # Fresh facts occurring AFTER commercial consent was granted succeed without self-report.
    post_start = utc_now()
    post_end = post_start + timedelta(microseconds=500)
    post_row = replace(
        p.original, target=comm_target, evidence_sha256="d" * 64, observed_at=post_end,
        fills=(replace(p.original.fills[0], executed_at=post_start),),
        period=replace(p.original.period, start=post_start, end=post_end),
    )
    p.grant = replace(p.grant, valid_from=post_start, head_sha256="d" * 64)
    p.rows = (post_row,)
    result = case.read(purpose=purpose)
    assert result.access == p.grant and result.current.net_profit_minor == 700
    assert result.execution_status == result.adoption_status == "unknown"
    assert result.report_id is None and result.reported_execution_at is None
    assert case.read().unavailable == "access_denied"
    assert case.read(PERSONAS_BY_KEY[qa.SUPERVISOR].principal(), purpose=purpose).current is None
    p.grant = None
    assert case.read(purpose=purpose).current is None
    # Revoking commercial consent closes it again without affecting service reads.
    qa.consent(case.s, case.route, granted.etag, scopes=(qa.ANALYSIS, qa.REPORTING))
    p.grant = replace(service_grant, id=uuid4(), purpose=purpose, target=replace(service_grant.target, binding=qa.get_binding(case.s, str(case.binding.member_portfolio_ref))))
    assert case.read(purpose=purpose).unavailable == "access_denied"
    assert len(p.reads) == 3 and case.snapshot() != before


def test_access_checked_before_source_and_again_after_withdrawal(case):
    p, s = case.provider, case.s
    other_member = PERSONAS_BY_KEY["member-b"].principal()
    member = PERSONAS_BY_KEY[qa.MEMBER].principal()
    unpublished = qa.decision_for(s, case.binding, publication_id=None, published_at=None)
    wrong = qa.decision_for(s, case.binding, recipient_customer_id=uuid4())
    before = case.snapshot()
    for actor, status in (
        (replace(case.reader, enabled=False), 403), (replace(case.reader, tenant_id=uuid4()), 404),
        (PERSONAS_BY_KEY[qa.OTHER_ADVISOR].principal(), 404), (other_member, 404),
        (PERSONAS_BY_KEY["platform-admin"].principal(), 403),
    ):
        with pytest.raises(PlatformError) as exc:
            case.read(actor)
        assert exc.value.status == status
    # Same customer linkage alone is insufficient for a different member identity.
    s.world.link_customer(str(other_member.actor_id), str(case.binding.customer_id))
    with pytest.raises(PlatformError, match="MEMBER_WORKSPACE_NOT_FOUND"):
        case.read(other_member)
    with pytest.raises(PlatformError, match="MEMBER_WORKSPACE_NOT_FOUND"):
        case.read(contract_id=uuid4())
    for decision_id in (unpublished.id, wrong.id, uuid4()):
        with pytest.raises(PlatformError, match="MEMBER_DECISION_NOT_FOUND"):
            case.read(decision_id=decision_id)
    assert not p.queries and case.snapshot() == before
    p.grant = replace(p.grant, reader_id=member.actor_id)
    assert case.read(member).verified_execution is True
    assert case.snapshot() == before

    def revoke_source():
        p.grant = replace(p.grant, revoked_at=utc_now())

    p.on_read = revoke_source
    assert case.read(member).unavailable == "access_denied"
    assert case.snapshot() == before
    p.grant = replace(p.grant, revoked_at=None)
    p.on_read = lambda: qa.consent(s, case.route, case.receipt.etag, scopes=())
    with pytest.raises(PlatformError, match="MEMBER_WORKSPACE_NOT_FOUND"):
        case.read(member)
    after = case.snapshot()
    assert after[0].version == before[0].version + 1
    assert after[0].state["adoption_reports"] == before[0].state["adoption_reports"]
    assert len(after[1]) == len(before[1]) + 1 and len(after[2]) == len(before[2]) + 1
    count = len(p.queries)
    for actor in (member, case.reader, PERSONAS_BY_KEY[qa.SUPERVISOR].principal()):
        with pytest.raises(PlatformError, match="MEMBER_WORKSPACE_NOT_FOUND"):
            case.read(actor)
    assert len(p.queries) == count and case.snapshot() == after


def test_partial_withdrawal_regrant_and_suspension_do_not_reenable_old_source(case):
    s, p = case.s, case.provider
    partial = qa.consent(s, case.route, case.receipt.etag, scopes=(ANALYSIS,))
    assert qa.get_binding(s, str(case.binding.member_portfolio_ref)) is not None
    with pytest.raises(PlatformError, match="MEMBER_WORKSPACE_NOT_FOUND"):
        case.read()
    assert not p.queries
    qa.consent(s, case.route, partial.etag)
    assert case.read().unavailable == "access_denied"
    assert not p.reads
    updated = qa.get_binding(s, str(case.binding.member_portfolio_ref))
    p.grant = replace(p.grant, target=replace(p.grant.target, binding=updated))
    assert case.read().unavailable == "invalid_source"
    p.rows = (replace(p.original, target=p.grant.target),)
    # Re-labeling the prior grant cannot legitimize facts from before the current authorization.
    assert case.read().unavailable == "invalid_source"
    s.call("contract-supervisor", "POST", f"/entitlements/{updated.entitlement_id}/suspension", {
        "reason_code": "synthetic_check", "evidence_ref": s.asset("synthetic suspension").asset_id,
    }, etag=f'"{updated.entitlement_version}"')
    queries = len(p.queries)
    with pytest.raises(PlatformError, match="MEMBER_WORKSPACE_NOT_FOUND"):
        case.read(PERSONAS_BY_KEY[qa.SUPERVISOR].principal())
    assert len(p.queries) == queries


def test_correction_replays_full_history_and_cancellation_never_resurrects_fills(case):
    p, first = case.provider, case.provider.original
    fill, = first.fills
    before = case.snapshot()
    original = case.read().current
    late = MemberFill(uuid4(), fill.executed_at)
    corrected = replace(
        first, version=2, evidence_sha256="b" * 64, previous_sha256=first.evidence_sha256,
        observed_at=utc_now(), correction_reason="late fill and corrected valuation",
        fills=(fill, late, fill, late), cancelled_fill_ids=(fill.id, fill.id),
        period=replace(first.period, closing_before_costs_minor=9900),
    )
    p.rows = (first, corrected)
    p.grant = replace(p.grant, head_version=2, head_sha256=corrected.evidence_sha256)
    outcome = case.read()
    assert outcome == case.read()
    assert outcome.revisions[0] == original and original.net_profit_minor == 700
    assert outcome.current.evidence == corrected
    assert outcome.current.active_fills == (late,)
    assert (outcome.current.net_profit_minor, outcome.current.change_minor) == (-400, -1100)

    third = replace(
        corrected, version=3, evidence_sha256="c" * 64, previous_sha256=corrected.evidence_sha256,
        observed_at=utc_now(), correction_reason="remaining fill cancelled",
        cancelled_fill_ids=(fill.id, late.id, late.id),
    )
    p.grant = replace(p.grant, head_version=3, head_sha256=third.evidence_sha256)
    p.rows = (first, corrected, third)
    cancelled = case.read()
    assert cancelled.revisions[:-1] == outcome.revisions
    assert cancelled.current.gaps == ("execution",) and cancelled.current.active_fills == ()
    assert cancelled.verified_execution is None
    assert cancelled.current.net_profit_minor is None and cancelled.current.change_minor is None
    assert cancelled.execution_status == "member_reported"
    for change in (dict(cancelled_fill_ids=()), dict(cancelled_fill_ids=(fill.id, uuid4())),
                   dict(fills=(late,)), dict(fills=(fill, late, replace(late, executed_at=first.observed_at)))):
        p.rows = (first, corrected, replace(third, **change))
        assert case.read().unavailable == "invalid_source", change
    assert case.snapshot() == before


def test_incomplete_or_inconsistent_correction_cannot_reuse_prior_profit(case):
    p, first = case.provider, case.provider.original
    before = case.snapshot()
    second = replace(
        first, version=2, evidence_sha256="d" * 64, previous_sha256=first.evidence_sha256,
        observed_at=utc_now(), correction_reason="fee evidence pending", period=replace(first.period, costs_minor=None),
    )
    p.grant = replace(p.grant, head_version=2, head_sha256=second.evidence_sha256)
    p.rows = (first, second)
    result = case.read()
    assert result.revisions[0].net_profit_minor == 700
    assert result.current.gaps == ("costs",)
    assert result.current.net_profit_minor is result.current.change_minor is None
    for rows in (
        (first,), (second,), (second, first), (first, replace(second, version=3)),
        (first, replace(second, previous_sha256="e" * 64)), (first, replace(second, correction_reason=" ")),
        (first, replace(second, observed_at=first.observed_at - timedelta(microseconds=1))),
        (replace(first, source_id=uuid4()), second), (replace(first, source_kind="model_pool"), second),
    ):
        p.rows = rows
        failed = case.read()
        assert failed.unavailable == "invalid_source" and failed.revisions == ()
    assert case.snapshot() == before


def test_adoption_changes_neither_assert_nor_erase_verified_fills(case, validator):
    s = case.s
    s.call(qa.MEMBER, "POST", case.path, {"adoption": "not_adopted"}, etag=case.receipt.etag)
    public = s.call(qa.MEMBER, "GET", case.route).body
    _validate_workspace(validator, public)
    decision, = public["decisions"]
    assert (decision["adoption_status"], decision["execution_status"]) == ("not_adopted", "unknown")
    before = case.snapshot()
    outcome = case.read()
    assert (outcome.adoption_status, outcome.execution_status) == ("not_adopted", "unknown")
    assert outcome.verified_execution is True and outcome.current.net_profit_minor == 700
    assert case.snapshot() == before


def test_current_advisor_qualification_required_even_when_assignment_remains(case):
    before = case.snapshot()
    case.service.eligibility.advisors = frozenset()
    with pytest.raises(PlatformError, match="MEMBER_WORKSPACE_NOT_FOUND"):
        case.read()
    assert not case.provider.queries and case.snapshot() == before


def test_no_underlying_statement_disclosure_for_period_outside_grant(case):
    p = case.provider
    before = case.snapshot()
    old = p.grant.valid_from - timedelta(days=1)
    p.rows = (replace(p.original, period=replace(p.original.period, start=old)),)
    result = case.read()
    assert result.revisions == () and result.unavailable == "invalid_source"
    assert case.snapshot() == before


def test_return_policy_approval_and_method_gate_member_return_rate(case):
    from modules.member_portfolio.ports import MemberPortfolioPolicy

    # Default policy is unapproved (TBD): net profit is calculated, return rate stays None.
    case.service.policy = MemberPortfolioPolicy()
    tbd = case.read()
    assert tbd.current.net_profit_minor == 700
    assert tbd.current.member_return_bps is None
    assert tbd.current.return_method_status == "TBD"

    # Approved Dietz method: opening 10000 + positive net flow 200 = 10200; 700/10200 = 686 bps.
    case.service.policy = MemberPortfolioPolicy(
        policy_status="approved", return_method="period_return_dietz_v1", return_policy_approved=True,
    )
    dietz = case.read()
    assert dietz.current.member_return_bps == 686
    assert dietz.current.return_method_status == "approved"

    # Approved simple opening method: 700/10000 = 700 bps.
    case.service.policy = MemberPortfolioPolicy(
        policy_status="approved", return_method="simple_opening_return_v1", return_policy_approved=True,
    )
    simple = case.read()
    assert simple.current.member_return_bps == 700
    assert simple.current.return_method_status == "approved"

    # Unknown method stays TBD with None return rate.
    case.service.policy = MemberPortfolioPolicy(
        policy_status="approved", return_method="unknown_method_v9", return_policy_approved=True,
    )
    unknown = case.read()
    assert unknown.current.member_return_bps is None
    assert unknown.current.return_method_status == "TBD"
