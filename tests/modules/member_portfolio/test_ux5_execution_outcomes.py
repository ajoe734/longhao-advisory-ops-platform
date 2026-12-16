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


def test_same_report_four_sources_keep_public_response_and_store_unchanged(case, validator):
    p = case.provider
    row, grant = p.original, p.grant
    before = case.snapshot()
    public = case.s.call(qa.ADVISOR, "GET", case.route)
    qa.validate(validator, "MemberPortfolioWorkspace", public.body)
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
