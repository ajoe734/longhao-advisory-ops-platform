"""G5 and G4 of UX5-MEMBER-DEV-10: the supervisor, then the responsible advisor, see which source
expired and when, while nothing uses it.

Same assembled application and synthetic adapters as test_ux5_member_subflow_behavior.py. The choice
of G5 among the seven recorded gaps and the results before and after are in ux5-recorded-gap-fix.md.
"""
from __future__ import annotations

from dataclasses import replace
from datetime import timedelta
import json
from time import sleep
from types import SimpleNamespace

import pytest

from longhao_platform.types import utc_now
from modules.member_portfolio.service import ANALYSIS, BIND_SOURCE, REPORTING
from modules.member_portfolio.synthetic import SyntheticMemberEligibility
from modules.pantheon_intake.domain import wire_time
from qa import test_ux_v4_member_portfolio as qa
from qa.test_ux_v4_decision import action, post_event
from qa.test_ux_v4_member_portfolio import scenario, validate, validator  # noqa: F401
from test_ux5_member_subflow_behavior import (  # noqa: F401
    ADVISOR, MEMBER, OTHER_MEMBER, SUPERVISOR, decisions_in_memory, ok, portfolio, refused,
)


@pytest.fixture
def expired(portfolio):  # noqa: F811
    """An open case and a self-reported execution, then the only source passes its own expiry time."""
    p = portfolio
    source = p.source(valid_until=utc_now() + timedelta(seconds=5))
    ok(p.consent(ANALYSIS, REPORTING))
    ok(p.bind(source))
    binding = p.binding()
    record = p.receive(p.event(binding))
    p.act(record, "take")
    decision = f"{p.route}/decisions/{qa.decision_for(p.seeder, binding).id}"
    ok(p.post(MEMBER, f"{decision}/adoption-reports", {"adoption": "adopted", "executed_at": wire_time(utc_now())},
              version=p.version()))
    late = p.event(binding)
    active = p.view()
    assert active["status"] == "active"
    sleep(max(0, (source.valid_until - utc_now()).total_seconds()) + 0.05)
    return SimpleNamespace(p=p, source=source, record=record, decision=decision, late=late, active=active)


def evidence(view):
    return view["portfolio"], view["source_history"]


def test_the_supervisor_sees_the_expired_source_and_nothing_uses_it(expired, validator):  # noqa: F811
    p, source, before = expired.p, expired.source, expired.p.saved()
    with p.adds():
        view, own = p.view(), p.view(MEMBER)
        validate(validator, "MemberPortfolioWorkspace", view)
        assert view["status"] == own["status"] == "source_stale"
        assert view["portfolio"], evidence(view)
        assert (view["portfolio"]["source_snapshot_id"], view["portfolio"]["source_ref"]) == (
            str(source.id), source.source_ref)
        assert (view["portfolio"]["source_as_of"], view["portfolio"]["source_valid_until"]) == (
            wire_time(source.observed_at), wire_time(source.valid_until))
        assert evidence(view) == evidence(own) == evidence(expired.active) == (view["portfolio"], [view["portfolio"]])

        # Seeing the source is not using it. The self-report stays the member's own and confirms no execution.
        assert p.binding() is None and view["decisions"] == view["adoption_reports"] == []
        assert view["allowed_actions"] == [BIND_SOURCE]
        assert [row["execution_evidence"]["source"] for row in own["adoption_reports"]] == ["member_self_report"]
        for actor in (SUPERVISOR, MEMBER):
            p.get(actor, f"{expired.decision}/execution-outcome", status=404)
        refused(post_event(p.client, expired.late), 409, "DECISION_MEMBER_BINDING_MISSING")
        assert action(p.client, p.decision(expired.record.json()["id"]), "supplement").status_code == 409

        for actor in ("sales", "analyst"):
            p.get(actor, p.route, status=403)
        op_view = p.get("contract-operator", p.route)
        assert op_view["status"] == "source_stale"
        assert op_view["portfolio"] is None and op_view["source_history"] == []
        assert op_view["decisions"] == [] and op_view["adoption_reports"] == []
        assert op_view["allowed_actions"] == []
        p.get(OTHER_MEMBER, p.route, status=404)
        refused(p.client.get(f"/api/v1{p.route}", headers=qa.auth(SUPERVISOR, other_tenant=True)),
                404, "MEMBER_WORKSPACE_NOT_FOUND")
    assert p.saved() == before


def test_the_supervisor_replaces_the_expired_source_once_and_both_stay_on_record(expired):
    p, old, version = expired.p, expired.p.view()["portfolio"], expired.p.version()
    fresh = p.source(observed_at=utc_now())
    with p.adds():
        refused(p.bind(fresh, actor=MEMBER, version=version), 403, "MEMBER_ACTION_FORBIDDEN")
        refused(p.bind(fresh, version=version - 1), 412, "STALE_AGGREGATE_VERSION")
    with p.adds(bindings=1, audits=1, events=1):
        first = ok(p.bind(fresh, version=version, key="replace-expired-source"))
        again = ok(p.bind(fresh, version=version, key="replace-expired-source"))
        p.world.tick()
    assert (first.headers["Idempotency-Replayed"], again.headers["Idempotency-Replayed"]) == ("false", "true")
    assert first.json() == again.json() and first.json()["version"] == version + 1
    audit = p.runtime.store.audits()[-1]
    assert (str(audit.actor_id), audit.action) == (p.seeder.actor(SUPERVISOR), BIND_SOURCE)

    view = p.view()
    assert (view["status"], view["version"]) == ("active", version + 1)
    assert view["source_history"] == [old, view["portfolio"]]
    assert view["portfolio"]["source_snapshot_id"] == str(fresh.id)
    with p.adds():
        refused(post_event(p.client, expired.late), 409, "DECISION_MEMBER_BINDING_INACTIVE")


def test_an_expired_source_is_withheld_again_once_the_consent_no_longer_covers_it(expired):
    p, kept = expired.p, expired.p.saved()
    with p.adds(audits=1, events=1):
        ok(p.consent())
    withdrawn, own = p.view(), p.view(MEMBER)
    assert (withdrawn["status"], *evidence(withdrawn)) == ("authorization_required", None, [])
    # The records themselves are kept, and the member can still read them.
    assert evidence(own) == (kept["portfolio"], kept["source_history"])
    assert [row["scopes"] for row in own["authorization_history"]] == [[REPORTING, ANALYSIS], []]
    assert p.saved()["source_history"] == kept["source_history"]

    # A new consent does not reach back to a source that was bound under the withdrawn one.
    ok(p.consent(ANALYSIS, REPORTING))
    renewed = p.view()
    assert (renewed["status"], *evidence(renewed)) == ("source_required", None, [])
    assert p.binding() is None


def test_an_expired_source_is_withheld_when_the_profile_changed(expired):
    p = expired.p
    p.change_profile()
    view = p.view()
    assert (view["status"], *evidence(view)) == ("authorization_required", None, [])
    assert p.view(MEMBER)["portfolio"]["source_snapshot_id"] == str(expired.source.id)


def test_an_expired_source_is_withheld_when_the_service_is_suspended(expired):
    p = expired.p
    entitlement, = p.get("contract-operator", f"/customers/{p.entry['customer_id']}/entitlements")["items"]
    ok(p.post("contract-supervisor", f"/entitlements/{entitlement['id']}/suspension", {
        "reason_code": "synthetic_check", "evidence_ref": p.seeder.asset("synthetic suspension").asset_id,
    }, version=entitlement["version"]))
    view = p.view()
    assert (view["status"], *evidence(view)) == ("service_inactive", None, [])


def test_an_expired_source_is_withheld_when_the_service_period_ended_too(expired, monkeypatch):
    """The entitlement read a moment ago has itself run out: that is not merely an expired source."""
    p, read = expired.p, SyntheticMemberEligibility.contract
    monkeypatch.setattr(SyntheticMemberEligibility, "contract",
                        lambda self, *args: replace(read(self, *args), valid_until=utc_now()))
    view = p.view()
    assert (view["status"], *evidence(view)) == ("service_inactive", None, [])


def test_one_response_never_mixes_two_profile_versions(expired, monkeypatch):
    """The Profile changes while the response is being built: status and source answer from the same version."""
    p, read, calls = expired.p, SyntheticMemberEligibility.profile_version, []

    def changing(self, *args):
        calls.append(args)
        return read(self, *args) + (len(calls) > 1)

    monkeypatch.setattr(SyntheticMemberEligibility, "profile_version", changing)
    view = p.view()
    assert view["status"] == "source_stale" and view["portfolio"], (len(calls), view["status"], evidence(view))


# ---- G4: the responsible advisor --------------------------------------------------


def listed(p, actor=ADVISOR):
    return p.get(actor, qa.BASE)["items"]


def hidden_from(p, actor):
    """Neither the workspace itself nor the list shows it."""
    refused(p.client.get(f"/api/v1{p.route}", headers=qa.auth(actor)), 404, "MEMBER_WORKSPACE_NOT_FOUND")
    assert p.entry["contract_id"] not in {row["contract_id"] for row in listed(p, actor)}


def test_the_advisor_sees_the_expired_source_and_can_do_nothing_with_it(expired, validator):  # noqa: F811
    p, source, before = expired.p, expired.source, expired.p.saved()
    # While active there was a decision and a self-report to withhold.
    decision, report = expired.active["decisions"][0]["decision_id"], expired.active["adoption_reports"][0]["id"]
    with p.adds():
        response = p.client.get(f"/api/v1{p.route}", headers=qa.auth(ADVISOR))
        assert response.status_code == 200, response.text
        view = response.json()
        validate(validator, "MemberPortfolioWorkspace", view)
        assert view["status"] == "source_stale"
        assert (view["portfolio"]["source_snapshot_id"], view["portfolio"]["source_as_of"],
                view["portfolio"]["source_valid_until"]) == (
            str(source.id), wire_time(source.observed_at), wire_time(source.valid_until))
        assert evidence(view) == evidence(p.view())
        summary, = listed(p)
        assert summary == {name: view[name] for name in summary}

        assert view["decisions"] == view["adoption_reports"] == view["authorization_history"] == []
        assert view["allowed_actions"] == []
        assert decision not in json.dumps(view) and report not in json.dumps(view)
        refused(p.client.get(f"/api/v1{expired.decision}/execution-outcome", headers=qa.auth(ADVISOR)),
                404, "MEMBER_WORKSPACE_NOT_FOUND")
        version = view["version"]
        for write in (
            p.bind(p.source(observed_at=utc_now()), actor=ADVISOR, version=version),
            p.consent(ANALYSIS, REPORTING, actor=ADVISOR, version=version),
            p.consent(actor=ADVISOR, version=version),
            p.post(ADVISOR, f"{expired.decision}/adoption-reports", {"adoption": "adopted"}, version=version),
        ):
            refused(write, 403, "MEMBER_ACTION_FORBIDDEN")
    assert p.saved() == before


def test_an_expired_source_stays_closed_to_other_advisors_and_members(expired):
    p, other = expired.p, expired.p.other_member()
    assert [row["contract_id"] for row in listed(p)] == [p.entry["contract_id"]]
    p.get(ADVISOR, qa.workspace(other), status=404)
    for actor in (qa.OTHER_ADVISOR, OTHER_MEMBER):
        hidden_from(p, actor)
    assert [row["contract_id"] for row in listed(p, OTHER_MEMBER)] == [other["contract_id"]]
    refused(p.client.get(f"/api/v1{p.route}", headers=qa.auth(ADVISOR, other_tenant=True)),
            404, "MEMBER_WORKSPACE_NOT_FOUND")


@pytest.mark.parametrize("cause, status", [
    ("withdrawn", "authorization_required"), ("terminated", "service_inactive"),
    ("profile_changed", "authorization_required"), ("service_period_ended", "service_inactive"),
])
def test_the_advisor_loses_the_expired_workspace_for_any_other_reason(expired, monkeypatch, cause, status):
    p, read = expired.p, SyntheticMemberEligibility.contract
    assert p.view(ADVISOR)["status"] == "source_stale"
    if cause == "withdrawn":
        ok(p.consent())
    elif cause == "terminated":
        p.terminate()
    elif cause == "profile_changed":
        p.change_profile()
    else:
        services = SyntheticMemberEligibility.contracts
        monkeypatch.setattr(SyntheticMemberEligibility, "contract",
                            lambda self, *args: replace(read(self, *args), valid_until=utc_now()))
        monkeypatch.setattr(SyntheticMemberEligibility, "contracts",
                            lambda self, *args: tuple(replace(row, valid_until=utc_now()) for row in services(self, *args)))
    hidden_from(p, ADVISOR)
    assert p.view()["status"] == status
    if cause == "withdrawn":
        # A new consent does not reopen the source that was bound under the withdrawn one.
        ok(p.consent(ANALYSIS, REPORTING))
        assert p.view()["status"] == "source_required"
        hidden_from(p, ADVISOR)


def test_a_source_that_expires_after_the_withdrawal_reopens_nothing(portfolio):  # noqa: F811
    p = portfolio
    source = p.source(valid_until=utc_now() + timedelta(seconds=5))
    ok(p.consent(ANALYSIS, REPORTING))
    ok(p.bind(source))
    ok(p.consent())
    hidden_from(p, ADVISOR)
    sleep(max(0, (source.valid_until - utc_now()).total_seconds()) + 0.05)
    hidden_from(p, ADVISOR)


def test_a_new_source_restores_the_advisor_without_the_old_decision(expired):
    p = expired.p
    with p.adds(bindings=1, audits=1, events=1):
        ok(p.bind(p.source(observed_at=utc_now())))
        p.world.tick()
        refused(post_event(p.client, expired.late), 409, "DECISION_MEMBER_BINDING_INACTIVE")
        view = p.view(ADVISOR)
        assert (view["status"], view["decisions"]) == ("active", [])
        assert [row["status"] for row in listed(p)] == ["active"]
        p.get(ADVISOR, f"{expired.decision}/execution-outcome", status=404)

    # Handing the workspace to another advisor closes it to the first one.
    handed = p.source(observed_at=utc_now())
    ok(p.post(SUPERVISOR, f"{p.route}/portfolio", {
        "source_snapshot_id": str(handed.id), "advisor_id": p.seeder.actor(qa.OTHER_ADVISOR),
    }, version=p.version()))
    hidden_from(p, ADVISOR)
    assert p.view(qa.OTHER_ADVISOR)["status"] == "active"


def test_the_advisor_is_admitted_and_answered_from_one_profile_version(expired, monkeypatch):
    """The Profile changes right after it was first read, once for the workspace and once for the list."""
    p, read, calls = expired.p, SyntheticMemberEligibility.profile_version, []

    def changing(self, *args):
        calls.append(args)
        return read(self, *args) + (len(calls) > 1)

    monkeypatch.setattr(SyntheticMemberEligibility, "profile_version", changing)
    view = p.view(ADVISOR)
    assert (len(calls), view["status"], bool(view["portfolio"])) == (1, "source_stale", True)
    calls.clear()
    assert [row["status"] for row in listed(p)] == ["source_stale"] and len(calls) == 1


# ---- UX5-MEMBER-DEV-13: mid-read recheck (adopted from handoff member.patch) & G1/G2/G3/G6/G8/G16/G17/G18/G19/G21/G22/workers ----


@pytest.mark.parametrize("actor,overview,change", [
    (ADVISOR, False, "suspend"),
    (ADVISOR, True, "suspend"),
    (SUPERVISOR, False, "suspend"),
    (MEMBER, False, "suspend"),
    (ADVISOR, False, "withdraw"),
    (SUPERVISOR, True, "withdraw"),
])
def test_expired_workspace_reflects_changes_while_waiting_for_the_profile(expired, monkeypatch, actor, overview, change):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event

    p = expired.p
    assert p.view(actor)["status"] == "source_stale"
    entitlement, = p.get("contract-operator", f"/customers/{p.entry['customer_id']}/entitlements")["items"]
    version = p.version()
    uri = f"/api/v1{qa.BASE if overview else p.route}"
    profiles = p.world.modules["M01"].repository
    read, waiting, resume = profiles.read, Event(), Event()

    def pause_once(callback):
        if not waiting.is_set():
            waiting.set()
            assert resume.wait(timeout=15)
        return read(callback)

    monkeypatch.setattr(profiles, "read", pause_once)
    with ThreadPoolExecutor(max_workers=1) as pool:
        reader = pool.submit(p.client.get, uri, headers=qa.auth(actor))
        try:
            assert waiting.wait(timeout=15)
            if change == "withdraw":
                ok(p.consent(version=version))
            else:
                ok(p.post("contract-supervisor", f"/entitlements/{entitlement['id']}/suspension", {
                    "reason_code": "synthetic_check", "evidence_ref": p.seeder.asset("synthetic suspension").asset_id,
                }, version=entitlement["version"]))
        finally:
            resume.set()
        response = reader.result(timeout=15)

    again = p.client.get(uri, headers=qa.auth(actor))
    for result in (again, response):
        if overview:
            assert result.status_code == 200
            rows = [r for r in result.json()["items"] if r["contract_id"] == p.entry["contract_id"]]
            assert [row["status"] for row in rows] == ([] if actor == ADVISOR else ["authorization_required"])
        elif actor == SUPERVISOR:
            assert result.status_code == 200
            view = result.json()
            assert view["status"] == "service_inactive"
            assert view["entitlement_id"] is None and view["portfolio"] is None
            assert not view["source_history"] and not view["allowed_actions"]
        else:
            assert result.status_code == 404
            assert result.json()["code"] == "MEMBER_WORKSPACE_NOT_FOUND"


def test_g21_external_reference_lost_receipt_recovers_original_without_duplicate(portfolio):  # noqa: F811
    from modules.member_portfolio.service import MemberPortfolioService
    from modules.member_portfolio.synthetic import SyntheticExternalReferenceAdapter

    p = portfolio
    adapter = SyntheticExternalReferenceAdapter(lose_next_receipt=True)
    # Swap reference provider on the active M02 service instance (synthetic test seam).
    mp_svc = p.world.service("M02", "member_portfolio_binding")._lookup.__self__
    assert isinstance(mp_svc, MemberPortfolioService)
    mp_svc.reference_provider = adapter
    ok(p.consent(ANALYSIS))
    path = f"{p.route}/reference-requests"
    before = p.view()
    applied = ok(p.post(SUPERVISOR, path, {"advisor_id": p.seeder.actor(ADVISOR)}, version=before["version"]))
    req_id = applied.json()["adoption_report_id"]
    pending = p.view()
    assert pending["status"] == "mapping_pending"
    assert "reconcile_member_external_reference" in pending["allowed_actions"]
    assert adapter.create_calls == 1
    # Second create request is blocked while the original is pending_unknown.
    refused(p.post(SUPERVISOR, path, {"advisor_id": p.seeder.actor(ADVISOR)}, version=pending["version"]),
            409, "MEMBER_REFERENCE_REQUEST_PENDING")
    assert adapter.create_calls == 1
    # Query original request only; recovers the exact agent_ref without creating a second agent.
    ok(p.post(SUPERVISOR, f"{path}/{req_id}/reconcile", {}, version=pending["version"]))
    assert adapter.create_calls == 1 and adapter.query_calls == 1
    listed_reqs = p.get(SUPERVISOR, path)["items"]
    assert listed_reqs[-1]["id"] == req_id and listed_reqs[-1]["status"] == "confirmed"
    assert listed_reqs[-1]["agent_ref"]
    # Contract operator sees redacted status only (no holdings, no agent_ref leak).
    op_view = p.get("contract-operator", p.route)
    assert op_view["portfolio"] is None and op_view["source_history"] == [] and op_view["decisions"] == []
    assert "agent_ref" not in p.get("contract-operator", path)["items"][-1]


def test_workers_project_published_decision_and_queue_remaining_service_review(portfolio):  # noqa: F811
    from uuid import UUID
    from workers.tasks.member_portfolio.consumer import MemberPortfolioEventConsumer
    from workers.tasks.member_portfolio.tasks import MemberSourceFreshnessWorker

    p = portfolio
    binding = p.activate()
    record = p.receive(p.event(binding))
    formal, publication = p.publish(record)
    from modules.member_portfolio.service import MemberPortfolioService
    mp_svc = p.world.service("M02", "member_portfolio_binding")._lookup.__self__
    assert isinstance(mp_svc, MemberPortfolioService)

    from modules.member_portfolio.ports import MemberDecisionReference
    expected_ref = MemberDecisionReference(
        id=UUID(record.json()["event"]["event_id"]),
        tenant_id=binding.tenant_id,
        member_portfolio_ref=binding.member_portfolio_ref,
        customer_id=binding.customer_id,
        agent_ref=binding.agent_ref,
        authorization_id=binding.authorization_id,
        profile_version=binding.profile_version,
        source_snapshot_id=binding.source_snapshot_id,
        decision_at=binding.bound_at,
        research_kind="supplemental",
        report_version_id=UUID(formal["id"]),
        publication_id=UUID(publication["id"]),
        published_at=binding.bound_at,
        recipient_customer_id=binding.customer_id,
    )
    consumer = MemberPortfolioEventConsumer(
        mp_svc,
        resolve_publication=lambda _t, _pub: expected_ref,
    )
    pub_env = {
        "tenant_id": str(binding.tenant_id),
        "event_id": f"pub-evt-{publication['id']}",
        "event_type": "publication.created",
        "payload_sha256": "a" * 64,
        "payload": {"publication_id": publication["id"]},
    }
    first = consumer.consume(pub_env)
    dup = consumer.consume(pub_env)
    assert first.status == "applied" and first.result_code == "member_decision_projected"
    assert dup.status == "duplicate"
    # Member can now answer the projected published decision.
    ok(p.post(MEMBER, f"{p.route}/decisions/{expected_ref.id}/adoption-reports", {"adoption": "adopted"},
              version=p.version()))

    # Withdrawal triggers an idempotent remaining-service review item (G9) and privacy handoff ID (G10).
    ok(p.consent())
    auth_env = {
        "tenant_id": str(binding.tenant_id),
        "event_id": f"auth-evt-{p.version()}",
        "event_type": "member_portfolio.changed",
        "payload_sha256": "b" * 64,
        "payload": {"contract_id": str(binding.contract_id), "change": "authorization"},
    }
    res = consumer.consume(auth_env)
    assert res.status == "applied" and res.result_code == "remaining_service_review_queued"
    reviews = consumer.remaining_reviews(binding.tenant_id)
    assert len(reviews) == 1 and reviews[0].reason == "member_withdrew_consent" and reviews[0].privacy_handoff_id

    # Freshness worker notifies once per restricted (status, version).
    seen = []
    worker = MemberSourceFreshnessWorker(mp_svc, binding.tenant_id, on_restricted=lambda t, c, s: seen.append((t, c, s)))
    assert worker.run_once() == 1
    assert worker.run_once() == 0
    assert seen == [(binding.tenant_id, binding.contract_id, "authorization_required")]


def test_g16_commercial_purpose_requires_separate_consent_and_blocks_member(portfolio):  # noqa: F811
    from longhao_platform.synthetic_identities import PERSONAS_BY_KEY
    from longhao_platform.types import PlatformError
    from modules.member_portfolio.service import COMMERCIAL, MemberPortfolioService

    p = portfolio
    binding = p.activate()
    record = p.receive(p.event(binding))
    decision_path = p.workspace_decision(record, *p.publish(record), binding)
    # Without commercial consent, HTTP GET with purpose=internal_business_analysis stays fail-closed (access_denied).
    denied = p.get(ADVISOR, f"{decision_path}/execution-outcome?purpose={COMMERCIAL}")
    assert denied["purpose"] == COMMERCIAL and denied["unavailable"] == "access_denied"
    assert denied["net_profit_minor"] is None and denied["adoption_status"] == "unknown"
    # Member cannot request commercial analysis.
    p.get(MEMBER, f"{decision_path}/execution-outcome?purpose={COMMERCIAL}", status=403)
    # Commercial scope alone without analysis is rejected.
    refused(p.consent(COMMERCIAL), 422, "MEMBER_SCOPES_INVALID")
    # Invalid purpose rejected with 403.
    p.get(ADVISOR, f"{decision_path}/execution-outcome?purpose=marketing", status=403)
    # With separate commercial consent, purpose passes workspace check (still no_provider until provider wired).
    ok(p.consent(ANALYSIS, REPORTING, COMMERCIAL))
    allowed = p.get(ADVISOR, f"{decision_path}/execution-outcome?purpose={COMMERCIAL}")
    assert allowed["purpose"] == COMMERCIAL and allowed["unavailable"] == "no_provider"
    assert allowed["adoption_status"] == "unknown"
