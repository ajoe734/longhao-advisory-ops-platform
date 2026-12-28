"""GET .../decisions/{id}/execution-outcome through the real M02 HTTP router.

UX5-MEMBER-DEV-8's only server-side change is this new, read-only route in
`http.py`: it calls the existing `MemberPortfolioService.execution_outcome_view`
(delivered by UX5-MEMBER-DEV-7) with a hardcoded `purpose="service"` and
returns its projection verbatim. No new computation, authorization path or
bypass is added here.

The production composition (`contracts_entitlements/plugin.py`, out of this
card's write_scopes) never injects an `ExecutionEvidencePort`, so the real
app's own router can only prove the "unconfigured source stays unknown, never
produces a profit figure" and access-control paths. A second router -- built
with the exact same `create_router` factory, over a second
`MemberPortfolioService` sharing the real app's aggregate store but
constructed with a synthetic, test-only provider -- proves the
verified-execution, incomplete-period, correction and stale-read paths. This
mirrors the provider-injection technique already used by
`test_ux5_execution_outcomes.py` for DEV-7, now exercised through the actual
HTTP router instead of direct Python calls.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import timedelta
from threading import Event
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient

from longhao_platform.bus import CommandBus
from longhao_platform.http import create_app
from longhao_platform.synthetic_identities import PERSONAS_BY_KEY
from longhao_platform.synthetic_seed import Seeder
from longhao_platform.types import Command, PlatformError, utc_now
from modules.member_portfolio.http import create_router
from modules.member_portfolio.ports import (
    ExecutionAccess, ExecutionRevision, ExecutionTarget, MemberFill, PeriodFacts,
)
from modules.member_portfolio.service import AGGREGATE, REPORT_ADOPTION, MemberPortfolioService
from modules.member_portfolio.synthetic import SyntheticMemberEligibility
from qa import test_ux_v4_member_portfolio as qa
from qa.test_ux_v4_member_portfolio import scenario, validator  # noqa: F401


class Provider:
    """A reader-specific grant and a single immutable statement, standing in
    for an external ExecutionEvidencePort. `on_read`, when set, runs inside
    `revisions()` so a caller can simulate a concurrent change that lands
    between the service's first and second authority check."""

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
        self.on_read = None

    def access(self, target, reader_id, purpose):
        return self.grant

    def revisions(self, access):
        if self.on_read:
            self.on_read()
        return self.rows


def _problem_app(router) -> TestClient:
    app = FastAPI()

    @app.exception_handler(PlatformError)
    async def _platform_error(_request, exc: PlatformError):
        return JSONResponse(status_code=exc.status, content={"code": exc.code, "detail": exc.detail}, media_type="application/problem+json")

    app.include_router(router, prefix="/api/v1")
    return TestClient(app)


@pytest.fixture
def case(scenario):
    s, runtime, _, entry = scenario
    route = qa.workspace(entry)
    authorized = qa.consent(s, route, s.call(qa.MEMBER, "GET", route).etag)
    bound = qa.bind(s, route, authorized.etag, qa.source_for(s, entry))
    binding = qa.get_binding(s, s.call(qa.MEMBER, "GET", route).body["member_portfolio_ref"])
    decision = qa.decision_for(s, binding)
    path = f"{route}/decisions/{decision.id}/adoption-reports"
    receipt = s.call(qa.MEMBER, "POST", path, {
        "adoption": "adopted", "executed_at": qa.iso(decision.published_at),
    }, etag=bound.etag)
    exec_path = f"{route}/decisions/{decision.id}/execution-outcome"

    reader = PERSONAS_BY_KEY[qa.ADVISOR].principal()
    member_principal = PERSONAS_BY_KEY[qa.MEMBER].principal()
    provider = Provider(ExecutionTarget(binding, decision), reader)
    # Share the real HTTP aggregate store and M01/M02 repositories; the
    # provider-backed service gets its own command bus so no live handler on
    # the real app is replaced.
    provider_service = MemberPortfolioService(
        SimpleNamespace(store=runtime.store, commands=CommandBus(runtime.store)),
        SyntheticMemberEligibility(s.world), s.service("M02", "member_portfolio_inputs"),
        executions=provider,
    )
    client = _problem_app(create_router(SimpleNamespace(authenticator=runtime.authenticator), provider_service))

    return SimpleNamespace(
        s=s, runtime=runtime, route=route, exec_path=exec_path, binding=binding, decision=decision,
        receipt=receipt, version=receipt.body["version"], provider=provider, provider_service=provider_service,
        member_principal=member_principal, client=client,
    )


def test_unconfigured_provider_stays_unknown_and_never_mutates_or_produces_profit(scenario):
    s, runtime, _, entry = scenario
    route = qa.workspace(entry)
    authorized = qa.consent(s, route, s.call(qa.MEMBER, "GET", route).etag)
    bound = qa.bind(s, route, authorized.etag, qa.source_for(s, entry))
    binding = qa.get_binding(s, s.call(qa.MEMBER, "GET", route).body["member_portfolio_ref"])
    decision = qa.decision_for(s, binding)
    path = f"{route}/decisions/{decision.id}/adoption-reports"
    receipt = s.call(qa.MEMBER, "POST", path, {
        "adoption": "adopted", "executed_at": qa.iso(decision.published_at),
    }, etag=bound.etag)
    exec_path = f"{route}/decisions/{decision.id}/execution-outcome"
    reported_at = next(
        row["recorded_at"] for row in s.call(qa.MEMBER, "GET", route).body["adoption_reports"]
        if row["id"] == receipt.body["adoption_report_id"]
    )
    before = (runtime.store.aggregate(binding.tenant_id, AGGREGATE, binding.contract_id),
              runtime.store.audits(), runtime.store.outbox())
    expected = {
        "decision_id": str(decision.id), "purpose": "service", "unavailable": "no_provider",
        "adoption_status": "adopted", "execution_status": "member_reported",
        "report_id": receipt.body["adoption_report_id"], "reported_at": reported_at,
        "reported_execution_at": qa.iso(decision.published_at),
        "verified_execution": None, "source_kind": None, "observed_at": None,
        "period_start": None, "period_end": None, "currency": None, "method": None,
        "gaps": [], "net_profit_minor": None, "change_minor": None,
        "version": None, "previous_version": None, "correction_reason": None, "evidence_ref": None,
        "member_return_bps": None, "return_method_status": None,
        "model_reference": None, "pool_reference": None,
        "original_version": None, "original_net_profit_minor": None, "original_currency": None,
        "original_period_start": None, "original_period_end": None,
        "previous_net_profit_minor": None, "previous_currency": None, "previous_period_start": None, "previous_period_end": None,
    }
    has_provider = s.service("M02", "member_portfolio_binding")._lookup.__self__.executions is not None
    if has_provider:
        expected["unavailable"] = "access_denied"
    for persona in (qa.MEMBER, qa.ADVISOR, qa.SUPERVISOR):
        assert s.call(persona, "GET", exec_path).body == expected
    # A read is never allowed to leave any trace -- no new aggregate version, audit or outbox row.
    assert (runtime.store.aggregate(binding.tenant_id, AGGREGATE, binding.contract_id),
            runtime.store.audits(), runtime.store.outbox()) == before


def test_access_control_matches_existing_binding_reporting_and_publication_checks(scenario):
    s, runtime, config, entry = scenario
    route = qa.workspace(entry)
    authorized = qa.consent(s, route, s.call(qa.MEMBER, "GET", route).etag)
    bound = qa.bind(s, route, authorized.etag, qa.source_for(s, entry))
    binding = qa.get_binding(s, s.call(qa.MEMBER, "GET", route).body["member_portfolio_ref"])
    decision = qa.decision_for(s, binding)
    receipt = s.call(qa.MEMBER, "POST", f"{route}/decisions/{decision.id}/adoption-reports", {
        "adoption": "adopted",
    }, etag=bound.etag)
    exec_path = f"{route}/decisions/{decision.id}/execution-outcome"

    s.call(qa.SUPERVISOR, "GET", exec_path, headers=qa.auth(qa.SUPERVISOR, other_tenant=True), expect=(404,))
    qa.onboard_customer(s, config, "member-b", "合成親帶會員乙", "+886900000102", stop_after="accepted")
    s.call("member-b", "GET", exec_path, expect=(404,))
    s.call(qa.OTHER_ADVISOR, "GET", exec_path, expect=(404,))

    unpublished = qa.decision_for(s, binding, publication_id=None, recipient_customer_id=None, published_at=None)
    s.call(qa.MEMBER, "GET", f"{route}/decisions/{unpublished.id}/execution-outcome", expect=(404,))

    analysis_only = qa.consent(s, route, receipt.etag, scopes=(qa.ANALYSIS,))
    assert qa.get_binding(s, s.call(qa.MEMBER, "GET", route).body["member_portfolio_ref"]) is not None
    s.call(qa.MEMBER, "GET", exec_path, expect=(404,))
    s.call(qa.ADVISOR, "GET", exec_path, expect=(404,))

    reporting_again = qa.consent(s, route, analysis_only.etag)
    has_provider = s.service("M02", "member_portfolio_binding")._lookup.__self__.executions is not None
    expected_unavail = "access_denied" if has_provider else "no_provider"
    assert s.call(qa.MEMBER, "GET", exec_path).body["unavailable"] == expected_unavail
    assert s.call(qa.ADVISOR, "GET", exec_path).body["unavailable"] == expected_unavail
    assert reporting_again.etag != analysis_only.etag


def test_verified_execution_is_distinct_from_self_report_and_hides_internal_identifiers(case):
    response = case.client.get(f"/api/v1{case.exec_path}", headers=qa.auth(qa.ADVISOR))
    assert response.status_code == 200
    body = response.json()
    assert body["unavailable"] is None
    assert (body["adoption_status"], body["execution_status"]) == ("adopted", "member_reported")
    assert body["verified_execution"] is True
    assert body["source_kind"] == "verified_member_statement"
    assert body["currency"] == "TWD" and body["gaps"] == []
    # opening 10000, closing before costs 11000, external flow 200, costs 100.
    assert body["net_profit_minor"] == 700
    assert body["version"] == 1 and body["previous_version"] is None and body["correction_reason"] is None
    assert body["evidence_ref"] == "a" * 64
    assert set(body) == {
        "decision_id", "purpose", "unavailable", "adoption_status", "execution_status", "report_id",
        "reported_at", "reported_execution_at", "verified_execution", "source_kind", "observed_at",
        "period_start", "period_end", "currency", "method", "gaps", "net_profit_minor", "change_minor",
        "version", "previous_version", "correction_reason", "evidence_ref",
        "member_return_bps", "return_method_status", "model_reference", "pool_reference",
        "original_version", "original_net_profit_minor", "original_currency", "original_period_start", "original_period_end",
        "previous_net_profit_minor", "previous_currency", "previous_period_start", "previous_period_end",
    }
    raw_fill_id = str(case.provider.original.fills[0].id)
    assert raw_fill_id not in response.text
    assert str(case.binding.member_id) not in response.text
    assert str(case.provider.grant.id) not in response.text


def test_workspace_version_change_during_read_is_rejected_as_stale(case):
    def bump():
        case.provider_service.execute(case.member_principal, Command(
            REPORT_ADOPTION, AGGREGATE, case.binding.contract_id, case.version - 1,
            f"bump-{uuid4()}", {"decision_id": str(case.decision.id), "adoption": "adopted", "executed_at": None}, uuid4(),
        ))

    case.provider.on_read = bump
    response = case.client.get(f"/api/v1{case.exec_path}", headers=qa.auth(qa.ADVISOR))
    assert response.status_code == 409
    assert response.json()["code"] == "MEMBER_WORKSPACE_CHANGED"
    # The read-only GET through the real app never advanced the real workspace either.
    current = case.s.call(qa.MEMBER, "GET", case.route).body
    assert current["version"] == case.version + 1  # only the bump itself landed, exactly once


def test_incomplete_period_withholds_profit_but_keeps_self_report_separate(case):
    case.provider.rows = (replace(case.provider.original, period=replace(case.provider.original.period, costs_minor=None)),)
    body = case.client.get(f"/api/v1{case.exec_path}", headers=qa.auth(qa.ADVISOR)).json()
    assert body["verified_execution"] is True
    assert body["gaps"] == ["costs"]
    assert body["net_profit_minor"] is None
    assert (body["adoption_status"], body["execution_status"]) == ("adopted", "member_reported")


def test_company_capability_gate_applies_to_execution_outcome_like_other_member_reads(case):
    """A member read of this new route is held to the same UC-18 company
    approval as `get_member_portfolio_workspace`; it is not a purpose-escalated
    or withdrawal-only read and gets no carve-out from that gate."""
    # The synthetic authority behind `scenario`'s `runtime.service_capabilities` is
    # reached directly (as qa/test_ux_v4_compliance.py:517 does with its own
    # fixture) because there is no public API to revoke an approval mid-test.
    authority = case.runtime.service_capabilities._authority
    assert case.s.call(qa.MEMBER, "GET", case.route).status == 200
    assert case.s.call(qa.MEMBER, "GET", case.exec_path).status == 200
    saved = dict(authority.rows)
    authority.rows.clear()
    try:
        denied_detail = case.s.call(qa.MEMBER, "GET", case.route, expect=(403,))
        assert denied_detail.body["code"] == "COMPANY_CAPABILITY_NOT_APPROVED"
        denied_outcome = case.s.call(qa.MEMBER, "GET", case.exec_path, expect=(403,))
        assert denied_outcome.body["code"] == "COMPANY_CAPABILITY_NOT_APPROVED"
        # Advisor/supervisor service reads and the withdrawal-purpose entry point
        # are untouched by this customer-display capability, same as before.
        assert case.s.call(qa.ADVISOR, "GET", case.exec_path).status == 200
        assert case.s.call(qa.SUPERVISOR, "GET", case.exec_path).status == 200
        assert case.s.call(qa.MEMBER, "GET", f"{qa.BASE}/withdrawable-authorizations").status == 200
    finally:
        authority.rows.update(saved)
    assert case.s.call(qa.MEMBER, "GET", case.route).status == 200
    assert case.s.call(qa.MEMBER, "GET", case.exec_path).status == 200


def test_unconfigured_source_still_rejects_a_version_change_racing_with_the_read(case, monkeypatch):
    """`execution_outcome`'s post-read recheck must fire even when no
    `ExecutionEvidencePort` is configured -- the self-report snapshot built
    from `state["adoption_reports"]` at the first read is just as capable of
    going stale as a provider's verified dealing."""
    inputs = case.s.service("M02", "member_portfolio_inputs")
    original = inputs.decisions
    entered, release = Event(), Event()
    armed = {"on": True}

    def paused(tenant_id, member_portfolio_ref):
        if armed["on"]:
            armed["on"] = False
            entered.set()
            assert release.wait(timeout=5), "writer thread never released the paused read"
        return original(tenant_id, member_portfolio_ref)

    monkeypatch.setattr(inputs, "decisions", paused)
    with TestClient(create_app(case.runtime)) as writer_client:
        writer = Seeder(writer_client, case.s.world)
        with ThreadPoolExecutor(max_workers=1) as pool:
            reader = pool.submit(case.s.call, qa.ADVISOR, "GET", case.exec_path, None, expect=(200, 409))
            assert entered.wait(timeout=5), "the advisor's GET never reached the paused decisions() read"
            current = case.s.call(qa.MEMBER, "GET", case.route)
            writer.call(qa.MEMBER, "POST", f"{case.route}/decisions/{case.decision.id}/adoption-reports", {
                "adoption": "not_adopted",
            }, etag=current.etag)
            release.set()
            response = reader.result(timeout=5)
    assert response.status == 409
    assert response.body["code"] == "MEMBER_WORKSPACE_CHANGED"
    # Only the bump itself landed; the stale read's own recheck never re-applied it.
    assert case.s.call(qa.MEMBER, "GET", case.exec_path).body["adoption_status"] == "not_adopted"


def test_unconfigured_source_still_rejects_a_read_racing_with_revoked_reporting(case, monkeypatch):
    """Withdrawing the reporting scope mid-read must reject the in-flight read
    (404, the same outcome `_execution_context` already gives a fresh caller)
    instead of returning the self-report snapshot captured before the
    withdrawal landed."""
    inputs = case.s.service("M02", "member_portfolio_inputs")
    original = inputs.decisions
    entered, release = Event(), Event()
    armed = {"on": True}

    def paused(tenant_id, member_portfolio_ref):
        if armed["on"]:
            armed["on"] = False
            entered.set()
            assert release.wait(timeout=5), "writer thread never released the paused read"
        return original(tenant_id, member_portfolio_ref)

    monkeypatch.setattr(inputs, "decisions", paused)
    with TestClient(create_app(case.runtime)) as writer_client:
        writer = Seeder(writer_client, case.s.world)
        with ThreadPoolExecutor(max_workers=1) as pool:
            reader = pool.submit(case.s.call, qa.ADVISOR, "GET", case.exec_path, None, expect=(200, 404, 409))
            assert entered.wait(timeout=5), "the advisor's GET never reached the paused decisions() read"
            current = case.s.call(qa.MEMBER, "GET", case.route)
            qa.consent(writer, case.route, current.etag, scopes=(qa.ANALYSIS,))
            release.set()
            response = reader.result(timeout=5)
    assert response.status == 404
    assert response.body["code"] == "MEMBER_WORKSPACE_NOT_FOUND"


def test_unconfigured_source_rejects_a_reauthorization_racing_with_the_final_decisions_read(case, monkeypatch):
    """The two tests above pause on the *first* `decisions()` read inside
    `execution_outcome`'s own `_execution_context` call -- the one used to
    build the outcome. This covers the second, final call instead: the one
    whose freshly-resolved version and binding `execution_outcome`'s
    post-read recheck actually compares against. A write that lands only
    during that final read was invisible to the comparison before this fix,
    because the version/state it compared was captured *before* the read,
    not after."""
    inputs = case.s.service("M02", "member_portfolio_inputs")
    original = inputs.decisions
    entered, release = Event(), Event()
    calls = {"n": 0}

    def paused(tenant_id, member_portfolio_ref):
        calls["n"] += 1
        if calls["n"] == 2:
            entered.set()
            assert release.wait(timeout=5), "writer thread never released the paused final read"
        return original(tenant_id, member_portfolio_ref)

    monkeypatch.setattr(inputs, "decisions", paused)
    with TestClient(create_app(case.runtime)) as writer_client:
        writer = Seeder(writer_client, case.s.world)
        with ThreadPoolExecutor(max_workers=1) as pool:
            reader = pool.submit(case.s.call, qa.ADVISOR, "GET", case.exec_path, None, expect=(200, 409))
            assert entered.wait(timeout=5), "the advisor's GET never reached the final paused decisions() read"
            current = case.s.call(qa.MEMBER, "GET", case.route)
            qa.consent(writer, case.route, current.etag)  # reauthorize: same scopes, new authorization version
            release.set()
            response = reader.result(timeout=5)
    assert response.status == 409
    assert response.body["code"] == "MEMBER_WORKSPACE_CHANGED"
    # Only the reauthorization itself landed; the stale read's own recheck never re-applied it.
    requeried = case.s.call(qa.MEMBER, "GET", case.exec_path)
    assert requeried.status == 200
    assert requeried.body["adoption_status"] == "adopted"


def test_unconfigured_source_rejects_a_read_racing_with_revoked_reporting_during_the_final_decisions_read(case, monkeypatch):
    """Same final-call race as above, but withdrawing `REPORTING` instead of
    reauthorizing: the in-flight read must come back 404, not the self-report
    snapshot captured before the withdrawal landed."""
    inputs = case.s.service("M02", "member_portfolio_inputs")
    original = inputs.decisions
    entered, release = Event(), Event()
    calls = {"n": 0}

    def paused(tenant_id, member_portfolio_ref):
        calls["n"] += 1
        if calls["n"] == 2:
            entered.set()
            assert release.wait(timeout=5), "writer thread never released the paused final read"
        return original(tenant_id, member_portfolio_ref)

    monkeypatch.setattr(inputs, "decisions", paused)
    with TestClient(create_app(case.runtime)) as writer_client:
        writer = Seeder(writer_client, case.s.world)
        with ThreadPoolExecutor(max_workers=1) as pool:
            reader = pool.submit(case.s.call, qa.ADVISOR, "GET", case.exec_path, None, expect=(200, 404, 409))
            assert entered.wait(timeout=5), "the advisor's GET never reached the final paused decisions() read"
            current = case.s.call(qa.MEMBER, "GET", case.route)
            qa.consent(writer, case.route, current.etag, scopes=(qa.ANALYSIS,))
            release.set()
            response = reader.result(timeout=5)
    assert response.status == 404
    assert response.body["code"] == "MEMBER_WORKSPACE_NOT_FOUND"


def test_configured_provider_rejects_a_read_racing_with_writes_during_the_final_decisions_read(case, monkeypatch):
    """Same race as the two tests above, but through the provider-backed
    router (`case.client`) instead of the real app's unconfigured route --
    the post-read recheck must reject a stale `verified_execution` outcome
    (here net_profit_minor=700) just as readily as a self-report-only one.
    Two writes land in the same paused window: a report change, then the
    REPORTING withdrawal that must ultimately win."""
    inputs = case.s.service("M02", "member_portfolio_inputs")
    original = inputs.decisions
    entered, release = Event(), Event()
    calls = {"n": 0}

    def paused(tenant_id, member_portfolio_ref):
        calls["n"] += 1
        if calls["n"] == 2:
            entered.set()
            assert release.wait(timeout=5), "writer thread never released the paused final read"
        return original(tenant_id, member_portfolio_ref)

    monkeypatch.setattr(inputs, "decisions", paused)
    with ThreadPoolExecutor(max_workers=1) as pool:
        reader = pool.submit(case.client.get, f"/api/v1{case.exec_path}", headers=qa.auth(qa.ADVISOR))
        assert entered.wait(timeout=5), "the advisor's GET never reached the final paused decisions() read"
        case.s.call(qa.MEMBER, "POST", f"{case.route}/decisions/{case.decision.id}/adoption-reports", {
            "adoption": "not_adopted",
        }, etag=case.receipt.etag)
        revoked_etag = case.s.call(qa.MEMBER, "GET", case.route).etag
        qa.consent(case.s, case.route, revoked_etag, scopes=(qa.ANALYSIS,))
        release.set()
        response = reader.result(timeout=5)
    assert response.status_code == 404
    assert response.json()["code"] == "MEMBER_WORKSPACE_NOT_FOUND"
    # Reporting stays withdrawn; a fresh read is rejected the same way, never the stale net_profit_minor=700.
    followup = case.client.get(f"/api/v1{case.exec_path}", headers=qa.auth(qa.ADVISOR))
    assert followup.status_code == 404


def test_unconfigured_source_rejects_a_reauthorization_racing_with_the_final_profile_version_read(case, monkeypatch):
    """The four tests above pause on `_decisions`, either the first call
    (building `outcome`) or the second, final call (confirm_fresh's own
    re-read). Neither covers a write landing while confirm_fresh is still
    resolving the *other* read it must finish before taking its one
    authoritative M02 read: the live M01 profile version `_binding` needs
    to decide whether the portfolio is still bound. An advisor's GET calls
    `eligibility.profile_version` five times in total (inside `_visible`/
    `_binding` for each of `execution_outcome`'s two `_execution_context`
    calls, plus confirm_fresh's own standalone fetch); the fifth is the one
    whose value is handed to the final M02 read, so pausing there proves a
    write landing during *that* read is still caught -- not just one landing
    during `_decisions`."""
    original = SyntheticMemberEligibility.profile_version
    entered, release = Event(), Event()
    calls = {"n": 0}

    def paused(self, tenant_id, customer_id):
        calls["n"] += 1
        if calls["n"] == 5:
            entered.set()
            assert release.wait(timeout=5), "writer thread never released the paused final profile_version read"
        return original(self, tenant_id, customer_id)

    monkeypatch.setattr(SyntheticMemberEligibility, "profile_version", paused)
    with TestClient(create_app(case.runtime)) as writer_client:
        writer = Seeder(writer_client, case.s.world)
        with ThreadPoolExecutor(max_workers=1) as pool:
            reader = pool.submit(case.s.call, qa.ADVISOR, "GET", case.exec_path, None, expect=(200, 409))
            assert entered.wait(timeout=5), "the advisor's GET never reached the final paused profile_version read"
            current = case.s.call(qa.MEMBER, "GET", case.route)
            qa.consent(writer, case.route, current.etag)  # reauthorize: same scopes, new authorization version
            release.set()
            response = reader.result(timeout=5)
    assert response.status == 409
    assert response.body["code"] == "MEMBER_WORKSPACE_CHANGED"
    # Only the reauthorization itself landed; the stale read's own recheck never re-applied it.
    requeried = case.s.call(qa.MEMBER, "GET", case.exec_path)
    assert requeried.status == 200
    assert requeried.body["adoption_status"] == "adopted"


def test_unconfigured_source_rejects_a_read_racing_with_revoked_reporting_during_the_final_profile_version_read(case, monkeypatch):
    """Same final-profile_version-read race as above, but withdrawing
    `REPORTING` instead of reauthorizing: the in-flight read must come back
    404, not the self-report snapshot captured before the withdrawal
    landed."""
    original = SyntheticMemberEligibility.profile_version
    entered, release = Event(), Event()
    calls = {"n": 0}

    def paused(self, tenant_id, customer_id):
        calls["n"] += 1
        if calls["n"] == 5:
            entered.set()
            assert release.wait(timeout=5), "writer thread never released the paused final profile_version read"
        return original(self, tenant_id, customer_id)

    monkeypatch.setattr(SyntheticMemberEligibility, "profile_version", paused)
    with TestClient(create_app(case.runtime)) as writer_client:
        writer = Seeder(writer_client, case.s.world)
        with ThreadPoolExecutor(max_workers=1) as pool:
            reader = pool.submit(case.s.call, qa.ADVISOR, "GET", case.exec_path, None, expect=(200, 404, 409))
            assert entered.wait(timeout=5), "the advisor's GET never reached the final paused profile_version read"
            current = case.s.call(qa.MEMBER, "GET", case.route)
            qa.consent(writer, case.route, current.etag, scopes=(qa.ANALYSIS,))
            release.set()
            response = reader.result(timeout=5)
    assert response.status == 404
    assert response.body["code"] == "MEMBER_WORKSPACE_NOT_FOUND"


def test_configured_provider_rejects_a_full_revocation_racing_with_the_real_m01_repository_lock(case, monkeypatch):
    """Same final-read race as the two tests above, but (a) through the
    provider-backed router (`case.client`) so a verified, non-null
    `net_profit_minor` is actually at stake, and (b) pausing the *real* M01
    `InMemoryRepository.read` lock (`customer_identity_application/
    repository.py`) that `eligibility.profile_version` calls into, instead
    of monkeypatching the port method itself -- proving the fix holds at the
    actual lock the production adapter depends on, not just at a
    conveniently-placed Python seam. The member fully withdraws (empty
    `scopes`) while that lock is held; the in-flight read must come back 404
    and never the stale, still-verified `net_profit_minor=700`."""
    m01 = case.s.world.modules["M01"].repository
    original = m01.read
    entered, release = Event(), Event()
    calls = {"n": 0}

    def paused(callback):
        calls["n"] += 1
        if calls["n"] == 5:
            entered.set()
            assert release.wait(timeout=5), "writer thread never released the paused real M01 repository lock"
        return original(callback)

    monkeypatch.setattr(m01, "read", paused)
    with ThreadPoolExecutor(max_workers=1) as pool:
        reader = pool.submit(case.client.get, f"/api/v1{case.exec_path}", headers=qa.auth(qa.ADVISOR))
        assert entered.wait(timeout=5), "the advisor's GET never reached the real M01 repository lock"
        revoked_etag = case.s.call(qa.MEMBER, "GET", case.route).etag
        qa.consent(case.s, case.route, revoked_etag, scopes=())
        release.set()
        response = reader.result(timeout=5)
    assert response.status_code == 404
    assert response.json()["code"] == "MEMBER_WORKSPACE_NOT_FOUND"
    # Reporting stays withdrawn; a fresh read is rejected the same way, never the stale net_profit_minor=700.
    followup = case.client.get(f"/api/v1{case.exec_path}", headers=qa.auth(qa.ADVISOR))
    assert followup.status_code == 404


def test_configured_provider_rejects_an_entitlement_suspension_racing_with_the_real_m01_repository_lock(case, monkeypatch):
    """Round 4 finding F2: a contract-supervisor suspending the member's
    entitlement (`contracts_entitlements/service.py`'s `suspend_entitlement`,
    which writes to the M02 *contract entitlement* repository `synthetic.py`'s
    `_read_services` queries -- a different store than the workspace
    aggregate `_read` reads) must be caught by the same final-read staleness
    check as a member-side revocation. Before the fix,
    `_execution_context(confirm_fresh=True)` read `eligibility.contract`
    *before* waiting on this real M01 lock inside `profile_version`, so a
    suspension landing while the lock was held was invisible to the
    already-captured `service` snapshot; `_binding` then rebuilt a binding
    from the pre-suspension entitlement and returned the stale,
    still-verified `net_profit_minor=700` with 200 instead of 404."""
    m01 = case.s.world.modules["M01"].repository
    original = m01.read
    entered, release = Event(), Event()
    calls = {"n": 0}

    def paused(callback):
        calls["n"] += 1
        if calls["n"] == 5:
            entered.set()
            assert release.wait(timeout=5), "writer thread never released the paused real M01 repository lock"
        return original(callback)

    monkeypatch.setattr(m01, "read", paused)
    with ThreadPoolExecutor(max_workers=1) as pool:
        reader = pool.submit(case.client.get, f"/api/v1{case.exec_path}", headers=qa.auth(qa.ADVISOR))
        assert entered.wait(timeout=5), "the advisor's GET never reached the real M01 repository lock"
        case.s.call("contract-supervisor", "POST", f"/entitlements/{case.binding.entitlement_id}/suspension", {
            "reason_code": "synthetic_check", "evidence_ref": case.s.asset("synthetic suspension").asset_id,
        }, etag=f'"{case.binding.entitlement_version}"')
        release.set()
        response = reader.result(timeout=5)
    assert response.status_code == 404
    assert response.json()["code"] == "MEMBER_WORKSPACE_NOT_FOUND"
    # The suspension stays in force; a fresh read is rejected the same way, never the stale net_profit_minor=700.
    followup = case.client.get(f"/api/v1{case.exec_path}", headers=qa.auth(qa.ADVISOR))
    assert followup.status_code == 404


def test_unconfigured_source_rejects_an_entitlement_suspension_racing_with_the_real_m01_repository_lock(case, monkeypatch):
    """Same race as the test above, through the real app's unconfigured
    route (`case.s`) instead of the provider-backed test router -- the
    self-report-only path must reject the in-flight read too, not just the
    verified one."""
    m01 = case.s.world.modules["M01"].repository
    original = m01.read
    entered, release = Event(), Event()
    calls = {"n": 0}

    def paused(callback):
        calls["n"] += 1
        if calls["n"] == 5:
            entered.set()
            assert release.wait(timeout=5), "writer thread never released the paused real M01 repository lock"
        return original(callback)

    monkeypatch.setattr(m01, "read", paused)
    with ThreadPoolExecutor(max_workers=1) as pool:
        reader = pool.submit(case.s.call, qa.ADVISOR, "GET", case.exec_path, None, expect=(200, 404, 409))
        assert entered.wait(timeout=5), "the advisor's GET never reached the real M01 repository lock"
        case.s.call("contract-supervisor", "POST", f"/entitlements/{case.binding.entitlement_id}/suspension", {
            "reason_code": "synthetic_check", "evidence_ref": case.s.asset("synthetic suspension").asset_id,
        }, etag=f'"{case.binding.entitlement_version}"')
        release.set()
        response = reader.result(timeout=5)
    assert response.status == 404
    assert response.body["code"] == "MEMBER_WORKSPACE_NOT_FOUND"
    # The suspension stays in force; a fresh read is rejected the same way, never stale self-reported data.
    followup = case.s.call(qa.ADVISOR, "GET", case.exec_path, expect=(404,))
    assert followup.body["code"] == "MEMBER_WORKSPACE_NOT_FOUND"


def test_correction_surfaces_version_and_change_without_any_frontend_recomputation(case):
    corrected_period = replace(case.provider.original.period, closing_before_costs_minor=9700)
    corrected = replace(
        case.provider.original, version=2, evidence_sha256="b" * 64, previous_sha256="a" * 64,
        # Later than the original revision, but never later than "now" at read
        # time -- a microsecond keeps the ordering strict without risking a
        # future timestamp on a slow test run.
        observed_at=case.provider.original.observed_at + timedelta(microseconds=1),
        correction_reason="the source's own free-text reason, never projected",
        period=corrected_period,
    )
    case.provider.rows = (case.provider.original, corrected)
    case.provider.grant = replace(case.provider.grant, head_version=2, head_sha256="b" * 64)
    response = case.client.get(f"/api/v1{case.exec_path}", headers=qa.auth(qa.ADVISOR))
    body = response.json()
    assert body["version"] == 2 and body["previous_version"] == 1
    # new profit 9700-10000-200-100 = -600; previous was 700; delta -1300.
    assert body["net_profit_minor"] == -600 and body["change_minor"] == -1300
    assert body["correction_reason"] == "valuation_adjusted"
    assert "never projected" not in response.text


def test_round3_verified_correction(case):
    supervisor = PERSONAS_BY_KEY[qa.SUPERVISOR].principal()
    source = case.provider
    source.grant = replace(source.grant, reader_id=supervisor.actor_id)

    def send(path, version, **body):
        return case.s.client.post(f"/api/v1{case.route}{path}", json=body, headers={
            **qa.auth(qa.SUPERVISOR), "If-Match": f'"{version}"', "Idempotency-Key": str(uuid4()),
        })

    service = case.s.world.service("M02", "member_portfolio_binding")._lookup.__self__
    service.executions = source
    path = f"/decisions/{case.decision.id}/discrepancies"
    for digest in ["b" * 64, "a" * 64]:
        result = send(path, case.version, reason="對帳", evidence_ref=digest, evidence_version=1)
        assert result.status_code == (200 if digest.startswith("a") else 409), result.text
    receipt = result.json()
    resolve = f"/discrepancies/{receipt['adoption_report_id']}/resolve"
    revised = replace(source.original, version=2, previous_sha256="a" * 64, evidence_sha256="b" * 64,
                      correction_reason="更正費用", observed_at=utc_now())
    source.rows = (source.original, revised)
    source.grant = replace(source.grant, head_version=2, head_sha256="b" * 64)
    for version in [3, 2]:
        response = send(resolve, receipt["version"], resolution="resolved_corrected",
                        resolution_note="確認更正版", corrected_evidence_version=version)
        assert response.status_code == (200 if version == 2 else 409), response.text

    # Opening without a user-supplied version still pins the verified v2 head.
    opened = send(path, response.json()["version"], reason="第二版費用仍有誤")
    assert opened.status_code == 200
    receipt = opened.json()
    unchanged = send(f"/discrepancies/{receipt['adoption_report_id']}/resolve", receipt["version"],
                     resolution="resolved_corrected", resolution_note="沿用第二版", corrected_evidence_version=2)
    assert unchanged.status_code == 409 and unchanged.json()["code"] == "MEMBER_CORRECTED_VERSION_MISSING"
