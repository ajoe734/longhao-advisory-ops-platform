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
from modules.member_portfolio.service import (
    ANALYSIS, BIND_SOURCE, COMMERCIAL, REPORTING, REQUEST_DATA_UPDATE,
)
from modules.member_portfolio.synthetic import SyntheticMemberEligibility
from modules.pantheon_intake.domain import wire_time
from qa import test_ux_v4_member_portfolio as qa
from qa.test_ux_v4_decision import action, post_event
from qa.test_ux_v4_member_portfolio import scenario, validate, validator  # noqa: F401
from test_ux5_member_subflow_behavior import (  # noqa: F401
    ADVISOR, MEMBER, OTHER_MEMBER, SUPERVISOR, contracts_plugin, decisions_in_memory, ok, portfolio, refused,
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


def _validate_workspace(validator, view):
    schema_enum = (
        validator.schema["components"]["schemas"]["MemberPortfolioWorkspace"]
        ["properties"]["allowed_actions"]["items"]["enum"]
    )
    if REQUEST_DATA_UPDATE in schema_enum:
        validate(validator, "MemberPortfolioWorkspace", view)
    else:
        validate(validator, "MemberPortfolioWorkspace", {
            **view,
            "allowed_actions": [act for act in view["allowed_actions"] if act in schema_enum],
        })


def test_the_supervisor_sees_the_expired_source_and_nothing_uses_it(expired, validator):  # noqa: F811
    p, source, before = expired.p, expired.source, expired.p.saved()
    with p.adds():
        view, own = p.view(), p.view(MEMBER)
        _validate_workspace(validator, view)
        assert view["status"] == own["status"] == "source_stale"
        assert view["portfolio"], evidence(view)
        assert (view["portfolio"]["source_snapshot_id"], view["portfolio"]["source_ref"]) == (
            str(source.id), source.source_ref)
        assert (view["portfolio"]["source_as_of"], view["portfolio"]["source_valid_until"]) == (
            wire_time(source.observed_at), wire_time(source.valid_until))
        assert evidence(view) == evidence(own) == evidence(expired.active) == (view["portfolio"], [view["portfolio"]])

        # Seeing the source is not using it. The self-report stays the member's own and confirms no execution.
        assert p.binding() is None and view["decisions"] == view["adoption_reports"] == []
        assert view["allowed_actions"] == [BIND_SOURCE, REQUEST_DATA_UPDATE]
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
        _validate_workspace(validator, view)
        assert view["status"] == "source_stale"
        assert (view["portfolio"]["source_snapshot_id"], view["portfolio"]["source_as_of"],
                view["portfolio"]["source_valid_until"]) == (
            str(source.id), wire_time(source.observed_at), wire_time(source.valid_until))
        assert evidence(view) == evidence(p.view())
        summary, = listed(p)
        assert summary == {name: view[name] for name in summary}

        assert view["decisions"] == view["adoption_reports"] == view["authorization_history"] == []
        assert view["allowed_actions"] == [REQUEST_DATA_UPDATE]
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

    # Another timely refresh cannot bridge the earlier expiry gap.
    p.refresh()
    assert p.view(ADVISOR)["decisions"] == []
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


def test_g21_external_reference_lost_receipt_recovers_original_without_duplicate(portfolio, monkeypatch):  # noqa: F811
    from modules.member_portfolio.service import MemberPortfolioService
    from modules.member_portfolio.synthetic import SyntheticExternalReferenceAdapter

    p = portfolio
    # Pause the auto-reconcile worker while verifying the explicit manual HTTP pending->reconcile flow.
    monkeypatch.setattr(
        p.world, "workers",
        [row for row in p.world.workers if row[0] != "M02.member_reference_reconcile"],
    )
    adapter = SyntheticExternalReferenceAdapter(lose_next_receipt=True)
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
    assert adapter.create_calls == 1 and adapter.query_calls == 0
    # Second create request and direct source binding are both blocked while pending_unknown.
    refused(p.post(SUPERVISOR, path, {"advisor_id": p.seeder.actor(ADVISOR)}, version=pending["version"]),
            409, "MEMBER_REFERENCE_REQUEST_PENDING")
    refused(p.bind(p.source(), version=pending["version"]),
            409, "MEMBER_REFERENCE_REQUEST_PENDING")
    assert adapter.create_calls == 1
    # Query original request only; recovers the exact agent_ref without creating a second agent.
    ok(p.post(SUPERVISOR, f"{path}/{req_id}/reconcile", {}, version=pending["version"]))
    assert adapter.create_calls == 1 and adapter.query_calls == 1
    listed_reqs = p.get(SUPERVISOR, path)["items"]
    assert listed_reqs[-1]["id"] == req_id and listed_reqs[-1]["status"] == "confirmed"
    confirmed_agent = listed_reqs[-1]["agent_ref"]
    assert confirmed_agent
    # Binding a snapshot with a different agent_ref than the confirmed reference is rejected.
    refused(p.bind(p.source(agent_ref="different-wrong-agent"), version=p.version()),
            409, "MEMBER_REFERENCE_OWNER_MISMATCH")
    # Binding with the confirmed agent_ref succeeds and activates.
    ok(p.bind(p.source(agent_ref=confirmed_agent), version=p.version()))
    assert p.view()["status"] == "active"
    # Contract operator sees redacted status only (no holdings, no agent_ref leak).
    op_view = p.get("contract-operator", p.route)
    assert op_view["portfolio"] is None and op_view["source_history"] == [] and op_view["decisions"] == []
    assert "agent_ref" not in p.get("contract-operator", path)["items"][-1]


def test_workers_project_published_decision_and_queue_remaining_service_review(portfolio):  # noqa: F811
    from uuid import UUID
    from modules.member_portfolio.ports import MemberDecisionReference
    from modules.member_portfolio.service import MemberPortfolioService
    from workers.tasks.member_portfolio.consumer import MemberPortfolioEventConsumer
    from workers.tasks.member_portfolio.tasks import MemberSourceFreshnessWorker

    p = portfolio
    binding = p.activate()
    record = p.receive(p.event(binding))
    formal, publication = p.publish(record)
    mp_svc = p.world.service("M02", "member_portfolio_binding")._lookup.__self__
    assert isinstance(mp_svc, MemberPortfolioService)
    decision_id = UUID(record.json()["event"]["event_id"])
    # In patched world, publication.created may already have projected the decision.
    live_decisions = {row["decision_id"] for row in p.view(MEMBER)["decisions"]}
    if str(decision_id) not in live_decisions:
        expected_ref = MemberDecisionReference(
            id=decision_id,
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
            mp_svc, resolve_publication=lambda _t, _pub: expected_ref,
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
    else:
        consumer = MemberPortfolioEventConsumer(mp_svc)
    # Member can now answer the projected published decision.
    ok(p.post(MEMBER, f"{p.route}/decisions/{decision_id}/adoption-reports", {"adoption": "adopted"},
              version=p.version()))

    # Withdrawal triggers an idempotent remaining-service review item (G9) with stop_use (NOT delete).
    ok(p.consent())
    auth_env = {
        "tenant_id": str(binding.tenant_id),
        "event_id": f"auth-evt-{p.version()}",
        "aggregate_version": p.version() - 1,
        "event_type": "member_portfolio.changed",
        "payload_sha256": "b" * 64,
        "payload": {"contract_id": str(binding.contract_id), "change": "authorization"},
    }
    res = consumer.consume(auth_env)
    assert res.status == "applied" and res.result_code == "remaining_service_review_queued"
    reviews = consumer.remaining_reviews(binding.tenant_id)
    assert len(reviews) == 1
    assert reviews[0].reason == "member_withdrew_consent"
    assert reviews[0].privacy_kind == "stop_use"
    assert reviews[0].enforced_at is not None

    # Re-authorization MUST preserve the historical withdrawal review.
    ok(p.consent(ANALYSIS, REPORTING))
    reauth_env = {
        "tenant_id": str(binding.tenant_id),
        "event_id": f"auth-evt-{p.version()}",
        "aggregate_version": p.version() - 1,
        "event_type": "member_portfolio.changed",
        "payload_sha256": "c" * 64,
        "payload": {"contract_id": str(binding.contract_id), "change": "authorization"},
    }
    assert consumer.consume(reauth_env).result_code == "authorization_active"
    assert len(consumer.remaining_reviews(binding.tenant_id)) == 1

    # Freshness worker notifies once per restricted (status, version).
    ok(p.consent())
    seen = []
    worker = MemberSourceFreshnessWorker(mp_svc, binding.tenant_id, on_restricted=lambda t, c, s: seen.append((t, c, s)))
    assert worker.run_once() == 1
    assert worker.run_once() == 0
    assert seen == [(binding.tenant_id, binding.contract_id, "authorization_required")]


def test_g16_commercial_purpose_requires_separate_consent_and_blocks_member(portfolio):  # noqa: F811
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
    # With separate commercial consent, purpose passes workspace check.
    ok(p.consent(ANALYSIS, REPORTING, COMMERCIAL))
    allowed = p.get(ADVISOR, f"{decision_path}/execution-outcome?purpose={COMMERCIAL}")
    has_provider = p.world.service("M02", "member_portfolio_binding")._lookup.__self__.executions is not None
    expected_unavail = "access_denied" if has_provider else "no_provider"
    assert allowed["purpose"] == COMMERCIAL and allowed["unavailable"] == expected_unavail
    assert allowed["adoption_status"] == "unknown"


# ---- Codex #658 Findings 2, 3, 4, 5, 6, 8 regressions ----


def test_finding2_company_gate_receipt_mismatch_and_historical_agent_ref_uniqueness(portfolio):  # noqa: F811
    from uuid import uuid4
    from modules.member_portfolio.ports import ExternalReferenceReceipt
    from modules.member_portfolio.service import MemberPortfolioService

    p = portfolio
    mp_svc = p.world.service("M02", "member_portfolio_binding")._lookup.__self__
    assert isinstance(mp_svc, MemberPortfolioService)
    ok(p.consent(ANALYSIS))

    # Removing company service_activation approval blocks POST /reference-requests BEFORE calling provider.
    class CountingProvider:
        def __init__(self):
            self.calls = 0

        def create_reference(self, tenant_id, contract_id, customer_id, request_id):
            self.calls += 1
            return ExternalReferenceReceipt(request_id, uuid4(), contract_id, customer_id, "created", "bad-ref", "p1")

        def query_reference(self, tenant_id, contract_id, customer_id, request_id):
            self.calls += 1
            return ExternalReferenceReceipt(request_id, uuid4(), contract_id, customer_id, "created", "bad-ref", "p1")

    bad_provider = CountingProvider()
    mp_svc.reference_provider = bad_provider
    ver = p.version()
    authority = p.runtime.service_capabilities._authority
    saved = dict(authority.rows)
    authority.rows.clear()
    try:
        refused(p.post(SUPERVISOR, f"{p.route}/reference-requests", {"advisor_id": p.seeder.actor(ADVISOR)}, version=ver),
                403, "COMPANY_CAPABILITY_NOT_APPROVED")
        assert bad_provider.calls == 0
    finally:
        authority.rows.update(saved)

    # Wrong tenant_id in create receipt is rejected with 409 and never confirmed.
    refused(p.post(SUPERVISOR, f"{p.route}/reference-requests", {"advisor_id": p.seeder.actor(ADVISOR)}, version=p.version()),
            409, "MEMBER_REFERENCE_OWNER_MISMATCH")
    assert p.view()["status"] != "reference_confirmed"


def test_finding2_historical_agent_ref_uniqueness(portfolio):  # noqa: F811
    # Historical agent_ref uniqueness in memory: A switches ref -> B still cannot claim A's old ref.
    p = portfolio
    first = p.activate(agent_ref="member-a-original-ref")
    ok(p.bind(p.source(observed_at=utc_now(), agent_ref="member-a-new-ref")))
    p.entry = p.other_member()
    p.route = qa.workspace(p.entry)
    ok(p.consent(ANALYSIS, actor=OTHER_MEMBER))
    refused(p.bind(p.source(agent_ref=first.agent_ref)), 409, "MEMBER_AGENT_REF_CONFLICT")


def test_finding3_multirole_redaction_and_mid_read_rechecks(portfolio, monkeypatch):  # noqa: F811
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event
    from uuid import UUID
    from longhao_platform.synthetic_identities import PERSONAS_BY_KEY
    from modules.member_portfolio.service import MemberPortfolioService

    p = portfolio
    binding = p.activate()
    record = p.receive(p.event(binding))
    p.workspace_decision(record, *p.publish(record), binding)
    mp_svc = p.world.service("M02", "member_portfolio_binding")._lookup.__self__
    assert isinstance(mp_svc, MemberPortfolioService)

    def check_mask(status):
        for contract_role in ("contract_operator", "contract_supervisor"):
            for roles in ({contract_role}, {"member_portfolio_advisor", contract_role}):
                reader = replace(PERSONAS_BY_KEY[qa.OTHER_ADVISOR].principal(), roles=frozenset(roles))
                redacted = mp_svc.detail(reader, binding.contract_id)
                assert redacted["status"] == status
                assert redacted["authorization"] is None
                assert redacted["portfolio"] is None and redacted["source_history"] == []
                assert redacted["decisions"] == [] and redacted["adoption_reports"] == []
                if status == "authorization_required" and hasattr(contracts_plugin, "MemberPortfolioEventConsumer"):
                    # Contract operations may close remaining service obligations, never inspect holdings.
                    assert redacted["allowed_actions"] == ["resolve_member_remaining_review"]
                    assert redacted["remaining_reviews"]
                    for review in redacted["remaining_reviews"]:
                        assert set(review) == {"review_id", "recorded_at", "reason", "remaining_scopes"}
                else:
                    assert redacted["allowed_actions"] == []
                    assert "remaining_reviews" not in redacted

    check_mask("active")

    # lookup_binding paused in profile_version while withdrawal lands MUST return None.
    orig_pv = SyntheticMemberEligibility.profile_version
    pv_wait, pv_go = Event(), Event()

    def pause_pv(self, tenant_id, customer_id):
        if not pv_wait.is_set():
            pv_wait.set()
            assert pv_go.wait(timeout=10)
        return orig_pv(self, tenant_id, customer_id)

    ver = p.version()
    monkeypatch.setattr(SyntheticMemberEligibility, "profile_version", pause_pv)
    with ThreadPoolExecutor(max_workers=1) as pool:
        fut = pool.submit(mp_svc.lookup_binding, binding.tenant_id, binding.member_portfolio_ref)
        try:
            assert pv_wait.wait(timeout=10)
            ok(p.consent(version=ver))
        finally:
            pv_go.set()
        assert fut.result(timeout=10) is None
    monkeypatch.setattr(SyntheticMemberEligibility, "profile_version", orig_pv)

    # Re-activate and pause detail() inside inputs.decisions while withdrawal lands => advisor gets 404.
    ok(p.consent(ANALYSIS, REPORTING))
    new_binding = p.refresh()
    rec2 = p.receive(p.event(new_binding))
    p.workspace_decision(rec2, *p.publish(rec2), new_binding)
    inputs = p.world.service("M02", "member_portfolio_inputs")
    orig_dec = inputs.decisions
    d_wait, d_go = Event(), Event()

    def pause_dec(tenant_id, ref):
        if not d_wait.is_set():
            d_wait.set()
            assert d_go.wait(timeout=10)
        return orig_dec(tenant_id, ref)

    ver = p.version()
    monkeypatch.setattr(inputs, "decisions", pause_dec)
    with ThreadPoolExecutor(max_workers=1) as pool:
        resp_fut = pool.submit(p.client.get, f"/api/v1{p.route}", headers=qa.auth(ADVISOR))
        try:
            assert d_wait.wait(timeout=10)
            ok(p.consent(version=ver))
        finally:
            d_go.set()
        resp = resp_fut.result(timeout=10)
    assert resp.status_code == 404
    assert resp.json()["code"] == "MEMBER_WORKSPACE_NOT_FOUND"
    check_mask("authorization_required")


def test_finding4_holdings_digest_conflict_governance_and_post_withdrawal_window(portfolio):  # noqa: F811
    from hashlib import sha256

    p = portfolio
    sha = sha256(b"same-evidence").hexdigest()
    first_src = p.source(evidence_sha256=sha, holdings_digest="digest-v1")
    ok(p.consent(ANALYSIS, REPORTING))
    ok(p.bind(first_src))
    assert p.view()["portfolio"]["holdings_digest"] == "digest-v1"

    # Same timestamp & same evidence_sha256 but DIFFERENT holdings_digest MUST trigger source_conflict.
    clash = p.source(observed_at=first_src.observed_at, evidence_sha256=sha, holdings_digest="digest-v2")
    ok(p.bind(clash))
    assert p.view()["status"] == "source_conflict"

    # Plain bind of newer snapshot does NOT auto-resolve conflict.
    newer = p.source(observed_at=first_src.observed_at + timedelta(minutes=5), holdings_digest="digest-v3")
    refused(p.bind(newer), 409, "MEMBER_SOURCE_CONFLICT_APPROVAL_REQUIRED")
    # Governed resolution clears conflict cleanly.
    ok(p.post(SUPERVISOR, f"{p.route}/portfolio", {
        "source_snapshot_id": str(newer.id),
        "advisor_id": p.seeder.actor(ADVISOR),
        "conflict_resolution_reason": "已由主管核對對帳單並解除矛盾",
    }, version=p.version()))
    assert p.view()["status"] == "active"

    # Withdraw -> capture snapshot during withdrawal -> re-authorize -> attempt to bind it => 409.
    ok(p.consent())
    during_withdrawal = p.source(observed_at=utc_now())
    sleep(0.02)
    ok(p.consent(ANALYSIS, REPORTING))
    refused(p.bind(during_withdrawal), 409, "MEMBER_SOURCE_PRECEDES_REAUTHORIZATION")


def test_finding5_decline_partial_withdrawal_retry_and_concurrency(portfolio):  # noqa: F811
    from concurrent.futures import ThreadPoolExecutor
    from modules.member_portfolio.service import MemberPortfolioService
    from workers.tasks.member_portfolio.consumer import MemberPortfolioEventConsumer

    p = portfolio
    mp_svc = p.world.service("M02", "member_portfolio_binding")._lookup.__self__
    assert isinstance(mp_svc, MemberPortfolioService)
    p.patch.setattr(p.world, "workers", [w for w in p.world.workers if w[0] != "M02.member_portfolio_outbox"])
    handoffs = []

    def record_handoff(review):
        if "transient-fail" not in handoffs and review.reason == "member_withdrew_consent":
            handoffs.append("transient-fail")
            raise RuntimeError("simulated transient failure")
        handoffs.append((review.reason, review.privacy_kind, review.customer_id, review.removed_scopes))
        return f"handoff-{len(handoffs)}"

    consumer = MemberPortfolioEventConsumer(mp_svc, on_privacy_handoff=record_handoff)

    # Initial decline -> NO privacy handoff (no M14 delete).
    ok(p.consent())
    ev_decline = {
        "tenant_id": p.world.tenant_id, "event_id": "decline-evt-1",
        "event_type": "member_portfolio.changed", "payload_sha256": "1" * 64,
        "aggregate_version": 1,
        "payload": {"contract_id": p.entry["contract_id"], "change": "authorization"},
    }
    assert consumer.consume(ev_decline).result_code == "initial_decline_review_queued"
    assert handoffs == []

    # Grant ANALYSIS+REPORTING, then partially withdraw REPORTING.
    ok(p.consent(ANALYSIS, REPORTING))
    ok(p.consent(ANALYSIS))
    partial_ev = {
        "tenant_id": p.world.tenant_id, "event_id": "partial-evt-1",
        "event_type": "member_portfolio.changed", "payload_sha256": "2" * 64,
        "aggregate_version": 3,
        "payload": {"contract_id": p.entry["contract_id"], "change": "authorization"},
    }
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(consumer.consume, [partial_ev, partial_ev]))
    assert sorted(r.status for r in results) == ["applied", "duplicate"]
    assert any(
        isinstance(h, tuple) and h[0] == "member_partially_withdrew_consent"
        and h[1] == "stop_use" and h[3] == (REPORTING,)
        for h in handoffs
    )

    # Full withdrawal: first attempt raises -> NOT marked seen in inbox -> retry succeeds!
    ok(p.consent())
    full_ev = {
        "tenant_id": p.world.tenant_id, "event_id": "withdraw-evt-retry-1",
        "event_type": "member_portfolio.changed", "payload_sha256": "3" * 64,
        "aggregate_version": 4,
        "payload": {"contract_id": p.entry["contract_id"], "change": "authorization"},
    }
    with pytest.raises(RuntimeError, match="transient failure"):
        consumer.consume(full_ev)
    retried = consumer.consume(full_ev)
    assert retried.status == "applied" and retried.result_code == "remaining_service_review_queued"


def test_finding6_blank_inputs_reporting_mask_and_lifecycles(portfolio):  # noqa: F811
    from uuid import uuid4

    p = portfolio
    binding = p.activate()
    record = p.receive(p.event(binding))
    dec_path = p.workspace_decision(record, *p.publish(record), binding)
    ok(p.post(MEMBER, f"{dec_path}/adoption-reports", {"adoption": "adopted"}, version=p.version()))

    # Blank reason & arbitrary snapshot UUID rejected.
    refused(p.post(SUPERVISOR, f"{p.route}/data-requests", {"reason": "   "}, version=p.version()),
            422, "MEMBER_REQUEST_INVALID")
    refused(p.post(SUPERVISOR, f"{p.route}/data-requests", {"reason": "缺件", "source_snapshot_id": str(uuid4())},
                   version=p.version()), 404, "MEMBER_SOURCE_NOT_FOUND")
    refused(p.post(ADVISOR, f"{dec_path}/discrepancies", {"reason": "   "}, version=p.version()),
            422, "MEMBER_REQUEST_INVALID")

    # Data request lifecycle: request -> member supplement -> staff resolve.
    req = ok(p.post(SUPERVISOR, f"{p.route}/data-requests", {"reason": "請補最新對帳單"}, version=p.version()))
    req_id = req.json()["adoption_report_id"]
    ok(p.post(MEMBER, f"{p.route}/data-requests/{req_id}/supplement", {"note": "已提供"}, version=p.version()))
    ok(p.post(ADVISOR, f"{p.route}/data-requests/{req_id}/resolve", {"resolution_note": "已核對"}, version=p.version()))
    assert [r["status"] for r in p.get(SUPERVISOR, f"{p.route}/data-requests")["items"]] == [
        "requested", "supplemented", "resolved",
    ]

    # Removing REPORTING hides adoption_reports & adopted from advisor detail AND blocks discrepancy POST.
    ok(p.consent(ANALYSIS))
    adv = p.view(ADVISOR)
    assert adv["adoption_reports"] == []
    assert all(d["adoption_status"] == "unknown" for d in adv["decisions"])
    assert "report_member_execution_discrepancy" not in adv["allowed_actions"]
    refused(p.post(ADVISOR, f"{dec_path}/discrepancies", {"reason": "費用差異"}, version=p.version()),
            409, "MEMBER_REPORTING_NOT_AUTHORIZED")


def test_finding8_freshness_window_policy_enforcement(portfolio):  # noqa: F811
    from modules.member_portfolio.ports import MemberPortfolioPolicy
    from modules.member_portfolio.service import MemberPortfolioService

    p = portfolio
    mp_svc = p.world.service("M02", "member_portfolio_binding")._lookup.__self__
    assert isinstance(mp_svc, MemberPortfolioService)
    mp_svc.policy = MemberPortfolioPolicy(freshness_window_seconds=300)
    ok(p.consent(ANALYSIS, REPORTING))
    too_old = p.source(observed_at=utc_now() - timedelta(seconds=600))
    refused(p.bind(too_old), 409, "MEMBER_SOURCE_STALE_OR_UNVERIFIED")
    fresh = p.source(observed_at=utc_now() - timedelta(seconds=10))
    ok(p.bind(fresh))
    assert p.view()["status"] == "active"


def _service(p):
    return p.world.service("M02", "member_portfolio_binding")._lookup.__self__


def test_round3_reference_receipt(portfolio):
    from modules.member_portfolio.synthetic import SyntheticExternalReferenceAdapter
    p = portfolio
    adapter = SyntheticExternalReferenceAdapter()
    _service(p).reference_provider = adapter
    ok(p.consent(ANALYSIS))
    resp = ok(p.post(SUPERVISOR, p.route + "/reference-requests",
                     {"advisor_id": p.seeder.actor(ADVISOR)}, version=p.version()))
    assert resp.headers["ETag"] == f'"{p.version()}"'
    ok(p.consent(ANALYSIS, REPORTING, version=resp.json()["version"]))
    assert adapter.create_calls == 1


def test_round3_withdraw_between_commits(portfolio, monkeypatch):
    from modules.member_portfolio.synthetic import SyntheticExternalReferenceAdapter
    p = portfolio
    svc = _service(p)
    svc.reference_provider = SyntheticExternalReferenceAdapter()
    ok(p.consent(ANALYSIS))
    dispatch = svc._dispatch_reference_creation

    def withdraw(*args):
        from longhao_platform.synthetic_identities import PERSONAS_BY_KEY
        from longhao_platform.types import Command
        from modules.member_portfolio.service import AGGREGATE, SET_AUTHORIZATION, POLICY_VERSION, POLICY_SHA256
        from uuid import uuid4
        svc.execute(PERSONAS_BY_KEY[MEMBER].principal(), Command(
            SET_AUTHORIZATION, AGGREGATE, args[1].aggregate_id, args[2].version, str(uuid4()),
            {"scopes": [], "policy_version": POLICY_VERSION, "policy_sha256": POLICY_SHA256},
        ))
        dispatch(*args)

    monkeypatch.setattr(svc, "_dispatch_reference_creation", withdraw)
    resp = p.post(SUPERVISOR, p.route + "/reference-requests",
                  {"advisor_id": p.seeder.actor(ADVISOR)}, version=p.version())
    assert (svc.reference_provider.create_calls, resp.status_code) == (0, 409)


def test_round3_retry_restriction(portfolio):
    from workers.tasks.member_portfolio.tasks import MemberSourceFreshnessWorker
    p = portfolio
    binding = p.activate()
    calls = []

    def notify(*args):
        calls.append(args)
        if len(calls) == 1:
            raise RuntimeError("retry")

    worker = MemberSourceFreshnessWorker(_service(p), binding.tenant_id, on_restricted=notify)
    ok(p.consent())
    with pytest.raises(RuntimeError, match="retry"):
        worker.run_once()
    assert [worker.run_once(), worker.run_once()] == [1, 0]
    ok(p.consent(ANALYSIS))
    p.refresh()
    assert worker.run_once() == 0 and len(calls) == 2


@pytest.mark.parametrize("operation", ["absent", "mask", "withdraw", "actions", "no_provider"])
def test_round3_reporting(portfolio, operation):
    p = portfolio
    b = p.activate()
    r = p.receive(p.event(b))
    path = p.workspace_decision(r, *p.publish(r), b) + "/discrepancies"
    if operation == "actions":
        ok(p.post(SUPERVISOR, p.route + "/data-requests", {"reason": "確認資料"}, version=p.version()))
        assert "resolve_member_data_update" in p.view(ADVISOR)["allowed_actions"]
        assert "supplement_member_data_update" in p.view(MEMBER)["allowed_actions"]
        return
    body = {"reason": "核對成本"}
    if operation == "absent":
        before = p.version()
        response = p.post(ADVISOR, path, dict(body, evidence_ref="absent", evidence_version=999), version=before)
        assert (response.status_code, p.version()) == (409, before)
        return
    case = ok(p.post(ADVISOR, path, body, version=p.version())).json()["adoption_report_id"]
    if operation == "mask":
        ok(p.consent(ANALYSIS))
        assert not p.view(ADVISOR).get("discrepancies")
        p.get(ADVISOR, p.route + "/discrepancies", status=403)
        return
    if operation == "withdraw":
        ok(p.consent())
    else:
        _service(p).executions = None
    before = p.version()
    response = p.post(SUPERVISOR, f"{p.route}/discrepancies/{case}/resolve", {
        "resolution": "resolved_corrected", "resolution_note": "已核對", "corrected_evidence_version": 9999,
    }, version=before)
    assert (response.status_code, p.version()) == (409, before)


@pytest.mark.skipif(not hasattr(contracts_plugin, "MemberPortfolioEventConsumer"), reason="requires complete-flow.patch")
def test_round3_assembled_cases(portfolio):
    p = portfolio
    b = p.activate()
    r = p.receive(p.event(b))
    _, pub = p.publish(r)
    body = dict(customer_id=p.entry["customer_id"], contract_id=p.entry["contract_id"], publication_id=pub["id"],
                intake_channel="phone", category="research_question", subject="配置原因", description="說明配置", priority="normal")
    first, same, other = [p.post(ADVISOR, "/service-cases", dict(body, subject=s))
                          for s in ("配置原因", "配置原因", "費用疑問")]
    ok(p.consent())
    denied = p.post(ADVISOR, "/service-cases", body)
    read = p.client.get("/api/v1/service-cases/" + first.json()["id"], headers=qa.auth(ADVISOR))
    assert (first.status_code, same.status_code, same.json().get("continued"), other.status_code,
            denied.status_code, read.status_code) == (201, 200, True, 201, 403, 404)


@pytest.mark.skipif(not hasattr(contracts_plugin, "MemberPortfolioEventConsumer"), reason="requires complete-flow.patch")
def test_round3_assembled_history(portfolio):
    from modules.analytics.domain import Period, TAIPEI
    from modules.analytics.module_facts import ModuleFacts
    from modules.member_portfolio.ports import MemberPortfolioPolicy
    p = portfolio
    facts = ModuleFacts(lambda: p.world)
    svc = _service(p)
    svc.policy = MemberPortfolioPolicy(freshness_window_seconds=300)
    ok(p.consent(ANALYSIS))
    now = utc_now()
    src = p.source(observed_at=now - timedelta(seconds=20), holdings_digest="initial")
    ok(p.bind(src))

    def metric(at, name="dedicated_data_coverage_rate"):
        day = at.astimezone(TAIPEI).date()
        period = Period(day - timedelta(days=1), day + timedelta(days=1), at)
        return facts._dedicated_member_metric(p.world.tenant_id, name, period).samples

    def coverage(at):
        return next(row.numerator for row in metric(at) if row.id == p.entry["contract_id"])

    activation = next(x for x in metric(utc_now(), "dedicated_activation_time") if x.id == p.entry["contract_id"])
    assert activation.denominator == 1 and activation.numerator >= 0
    expired = coverage(now + timedelta(seconds=301))
    for i in range(2):
        ok(p.bind(p.source(observed_at=src.observed_at, holdings_digest=f"diff{i}")))
        if not i:
            held = utc_now()
            src = p.source(observed_at=now, holdings_digest="updated")
            ok(p.post(SUPERVISOR, p.route + "/portfolio", {
                "source_snapshot_id": str(src.id), "advisor_id": p.seeder.actor(ADVISOR),
                "conflict_resolution_reason": "已核定",
            }, version=p.version()))
    historical = coverage(held)
    prior, = p.saved()["source_conflict"]["history"]
    assert prior["resolution_reason"] == "已核定" and prior["resolved_by"] == p.seeder.actor(SUPERVISOR)
    ok(p.consent())
    p.view()
    stop = metric(utc_now(), "consent_withdrawal_enforcement_time")
    ok(p.post(MEMBER, p.route + "/privacy-requests", {"kind": "delete", "reason": "刪除"}, version=p.version()))
    p.view()
    assert (expired, historical, bool(stop), metric(utc_now(), "consent_withdrawal_enforcement_time") == stop) == (0, 0, True, True)


def test_round3_pending_across_withdrawal(portfolio, monkeypatch):
    from modules.member_portfolio.synthetic import SyntheticExternalReferenceAdapter
    p = portfolio
    monkeypatch.setattr(p.world, "workers", [w for w in p.world.workers if w[0] != "M02.member_reference_reconcile"])
    provider = SyntheticExternalReferenceAdapter(lose_next_receipt=True)
    _service(p).reference_provider = provider
    ok(p.consent(ANALYSIS))
    path = p.route + "/reference-requests"
    request = ok(p.post(SUPERVISOR, path, {"advisor_id": p.seeder.actor(ADVISOR)}, version=p.version()))
    query = f"{path}/{request.json()['adoption_report_id']}/reconcile"
    ok(p.consent())
    assert "reconcile_member_external_reference" not in p.view()["allowed_actions"]
    assert p.post(SUPERVISOR, query, {}, version=p.version()).status_code == 409
    assert provider.query_calls == 0
    ok(p.consent(ANALYSIS))
    ok(p.post(SUPERVISOR, query, {}, version=p.version()))
    assert p.view()["status"] == "reference_confirmed"
    assert (provider.create_calls, provider.query_calls) == (1, 1)


def test_round4_terminated_privacy(portfolio):
    p = portfolio
    p.activate()
    v = p.version()
    p.terminate()
    path = p.route + "/privacy-requests"
    body = {"kind": "delete", "reason": "申請刪除歷史資料"}
    assert p.post(OTHER_MEMBER, path, body, version=v).status_code == 404
    ok(p.post(MEMBER, path, body, version=v))
    page = p.get(MEMBER, qa.BASE + "/withdrawable-authorizations")
    ok(p.post(MEMBER, p.route + "/authorization", dict(scopes=[], policy_version=page["policy_version"],
              policy_sha256=page["policy_sha256"]), version=page["items"][0]["version"]))


def test_round4_pending_worker(portfolio):
    from uuid import UUID, uuid4
    from longhao_platform.synthetic_identities import PERSONAS_BY_KEY
    from modules.member_portfolio.ports import ExternalReferenceReceipt
    from workers.tasks.member_portfolio.tasks import MemberReferenceReconcileWorker
    p = portfolio
    creates, queries = [], []
    pending = True

    class Provider:
        def create_reference(self, tenant, contract, customer, request):
            creates.append(request)
            return ExternalReferenceReceipt(request, uuid4(), contract, customer, "created", "wrong", "p")

        def query_reference(self, tenant, contract, customer, request):
            queries.append(request)
            return ExternalReferenceReceipt(request, tenant, contract, customer,
                                            "pending" if pending else "not_found")

    svc = _service(p)
    svc.reference_provider = Provider()
    ok(p.consent(ANALYSIS))
    path = p.route + "/reference-requests"
    body = {"advisor_id": p.seeder.actor(ADVISOR)}
    assert p.post(SUPERVISOR, path, body, version=p.version()).status_code == 409
    worker = MemberReferenceReconcileWorker(svc, UUID(p.world.tenant_id), PERSONAS_BY_KEY[SUPERVISOR].principal())
    before = p.saved()
    queries.clear()
    assert [worker.run_once() for _ in range(5)] == [0] * 5
    assert before == p.saved() and queries == creates * 5
    assert p.post(SUPERVISOR, path, body, version=svc._read(UUID(p.world.tenant_id), UUID(p.entry["contract_id"]))[0]).status_code == 409
    pending = False
    assert len(creates) == 1 and worker.run_once() == 1


@pytest.mark.skipif(not hasattr(contracts_plugin, "MemberPortfolioEventConsumer"), reason="requires complete-flow.patch")
@pytest.mark.parametrize("operation", ["withdraw", "revoke", "refresh"])
def test_round4_publication(portfolio, operation):
    p = portfolio
    b = p.activate()
    if operation == "revoke":
        # Pin an authorized synthetic revoker before intake snapshots the team.
        intake = p.runtime.decision_inbox.intake
        pair = str(b.tenant_id), str(b.member_portfolio_ref)
        p.patch.setitem(intake._member_research_grants, pair, intake._bound_research_team | {
            f"m07:{p.seeder.actor('compliance-supervisor')}",
        })
    record = p.receive(p.event(b))
    formal, pub = p.publish(record)
    path = p.workspace_decision(record, formal, pub, b)
    assert "open_member_follow_up" in p.view(ADVISOR)["allowed_actions"]
    assert "open_member_follow_up" not in p.view()["allowed_actions"]
    if operation == "refresh":
        case = ok(p.post(ADVISOR, path + "/discrepancies", {"reason": "核對成本"},
                         version=p.version())).json()["adoption_report_id"]
        from longhao_platform.synthetic_identities import PERSONAS_BY_KEY
        from modules.member_portfolio.ports import ExecutionTarget
        from test_ux5_execution_outcome_http import Provider
        service = _service(p)
        published, = service._decisions(b)
        provider = Provider(ExecutionTarget(b, published), PERSONAS_BY_KEY[SUPERVISOR].principal())
        p.refresh()
        missing = p.post(SUPERVISOR, f"{p.route}/discrepancies/{case}/resolve",
                         {"resolution": "resolved_no_change", "resolution_note": "尚未核對"}, version=p.version())
        assert missing.status_code == 409 and missing.json()["code"] == "MEMBER_STATEMENT_EVIDENCE_MISSING"
        service.executions.register(provider.grant, provider.rows)
        ok(p.post(SUPERVISOR, f"{p.route}/discrepancies/{case}/resolve",
                  {"resolution": "resolved_no_change", "resolution_note": "保留原始回報"}, version=p.version()))
    else:
        evidence = p.seeder.asset("withdraw", classification="customer_confidential",
                                  customer_id=str(b.customer_id)).asset_id
        if operation == "withdraw":
            current = p.get("analyst", f"/publications/{pub['id']}")
            ok(p.post("compliance-supervisor", f"/publications/{pub['id']}/withdrawal",
                      dict(reason_code="material_error", evidence_asset_id=evidence, notify_recipients=True,
                           notice_template_version="notice-v1"), version=current["version"]))
        else:
            result = p.post("compliance-supervisor", f"/signatures/{pub['signature_id']}/revocation",
                            dict(reason_code="material_error", evidence_asset_id=evidence,
                                 effective_at=wire_time(utc_now()), notify_recipients=True), version=1)
            assert result.status_code == 201, result.text
        p.world.tick()
        assert not p.world.failures
        follow = p.post(ADVISOR, "/service-cases", dict(customer_id=p.entry["customer_id"],
                        contract_id=p.entry["contract_id"], publication_id=pub["id"], intake_channel="phone",
                        category="research_question", subject="費用", description="核對", priority="normal"))
        assert follow.status_code == 403
    if operation == "refresh":
        view = p.view(MEMBER)
        assert view["decisions"][0]["publication_id"] == pub["id"]
        ok(p.post(MEMBER, path + "/adoption-reports", {"adoption": "adopted"}, version=view["version"]))
        assert p.get(ADVISOR, path + "/execution-outcome")["decision_id"] == str(published.id)
        return
    assert p.view(MEMBER)["decision_history"][0]["publication_id"] == pub["id"]
    view = p.view(MEMBER)
    assert not view["decisions"] and "report_member_portfolio_adoption" not in view["allowed_actions"]
    assert p.post(MEMBER, path + "/adoption-reports", {"adoption": "adopted"}, version=view["version"]).status_code == 404


@pytest.mark.skipif(not hasattr(contracts_plugin, "MemberPortfolioEventConsumer"), reason="requires complete-flow.patch")
def test_round4_remaining_review(portfolio):
    p = portfolio
    p.activate()
    ok(p.consent())
    p.world.tick()
    path = "/member-portfolio-remaining-reviews"
    p.get("sales", path, status=403)
    row, = p.get("contract-operator", path)["items"]
    detail = p.view("contract-operator")
    assert "resolve_member_remaining_review" in detail["allowed_actions"]
    assert detail["remaining_reviews"][0]["review_id"] == row["review_id"]
    assert "remaining_reviews" not in p.view(MEMBER)
    route = p.route + "/remaining-review-resolutions"
    body = dict(review_id=row["review_id"], resolution_note="保留獨立訂閱")
    assert p.post("sales", route, body, version=row["version"]).status_code == 403
    ok(p.post("contract-operator", route, body, version=row["version"]))
    assert not p.get("contract-supervisor", path)["items"]
    assert p.post("contract-operator", route, body, version=row["version"] + 1).status_code == 409


@pytest.mark.skipif(not hasattr(contracts_plugin, "MemberPortfolioEventConsumer"), reason="requires complete-flow.patch")
def test_round4_profile_coverage(portfolio):
    from modules.analytics.domain import Period, TAIPEI
    from modules.analytics.module_facts import ModuleFacts
    p = portfolio
    p.activate()
    assert "request_member_data_update" in p.view(ADVISOR)["allowed_actions"]

    def current(at=None):
        at = at or utc_now()
        day = at.astimezone(TAIPEI).date()
        period = Period(day - timedelta(days=1), day + timedelta(days=1), at)
        facts = ModuleFacts(lambda: p.world)
        result = facts._dedicated_member_metric(p.world.tenant_id, "dedicated_data_coverage_rate", period)
        return next(x.numerator for x in result.samples if x.id == p.entry["contract_id"])

    cutoff = utc_now()
    assert current(cutoff) == 1
    p.change_profile()
    assert current(cutoff) == 1
    assert current() == 0
    p.terminate()
    assert current(cutoff) == 1
    assert current() == 0


@pytest.mark.skipif(hasattr(contracts_plugin, "MemberPortfolioEventConsumer"), reason="legacy host only")
def test_round4_legacy_advisor_contract(portfolio, validator):
    p = portfolio
    p.activate()
    view = p.view(ADVISOR)
    validate(validator, "MemberPortfolioWorkspace", view)
    assert "request_member_data_update" not in view["allowed_actions"]
    assert p.post(ADVISOR, p.route + "/data-requests", {"reason": "確認來源"},
                  version=view["version"]).status_code == 403


@pytest.mark.skipif(not hasattr(contracts_plugin, "MemberPortfolioEventConsumer"), reason="assembly")
def test_member_event_routes_have_one_receiver():
    from pathlib import Path
    from longhao_platform.synthetic_projections import EARLY_PROJECTIONS, project_publication_to_member_portfolio

    registry = json.loads((Path(__file__).parents[3] / "events/registry.json").read_text())
    for event in ("publication.created", "publication.withdrawn"):
        entry, = [row for row in registry if row["event_type"] == event]
        assert entry["producer"] == "M08"
        assert "M02" not in entry["consumers"]
        assert EARLY_PROJECTIONS[event].count(project_publication_to_member_portfolio) == 1


@pytest.mark.skipif(not hasattr(contracts_plugin, "MemberPortfolioEventConsumer"), reason="requires complete-flow.patch")
@pytest.mark.parametrize("change", ["profile", "withdraw", "reporting", "correction", "publication"])
def test_round5_restricted_closure_without_execution_access(portfolio, change):
    from longhao_platform.synthetic_identities import PERSONAS_BY_KEY
    p = portfolio
    binding = p.activate()
    record = p.receive(p.event(binding))
    formal, pub = p.publish(record)
    path = p.workspace_decision(record, formal, pub, binding)
    case = ok(p.post(ADVISOR, path + "/discrepancies", {"reason": "核對成本"},
                     version=p.version())).json()["adoption_report_id"]
    if change in {"profile", "withdraw", "reporting"}:
        if change == "profile":
            p.change_profile()
        else:
            ok(p.consent(ANALYSIS) if change == "reporting" else p.consent())
        ok(p.consent(ANALYSIS, REPORTING))
        if change != "reporting":
            p.refresh()
    else:
        current = p.get("analyst", f"/publications/{pub['id']}")
        if change == "correction":
            replacement, publication = p.publish(p.receive(p.event(binding)))
            reviewer = next(k for k, v in PERSONAS_BY_KEY.items() if "analyst_reviewer" in v.principal().roles)
            ok(p.post(reviewer, f"/publications/{pub['id']}/correction-links", dict(
                replacement_publication_id=publication["id"], replacement_report_version_id=replacement["id"],
                reason_code="material_correction"), version=current["version"]))
        else:
            evidence = p.seeder.asset("withdraw", classification="customer_confidential",
                                      customer_id=str(binding.customer_id)).asset_id
            ok(p.post("compliance-supervisor", f"/publications/{pub['id']}/withdrawal", dict(
                reason_code="material_error", evidence_asset_id=evidence, notify_recipients=True,
                notice_template_version="notice-v1"), version=current["version"]))
        p.world.tick()
        assert not p.world.failures
        assert p.view(MEMBER)["decision_history"][0]["publication_id"] == pub["id"]
        p.get(ADVISOR, path + "/execution-outcome", status=404)
    p.patch.setattr(_service(p).executions, "access", lambda *args: pytest.fail("restricted evidence read"))
    view = p.view()
    assert view["discrepancies"][-1]["closure_mode"] == "administrative"
    assert "resolve_member_execution_discrepancy" in view["allowed_actions"]
    route = f"{p.route}/discrepancies/{case}/resolve"
    assert p.post(SUPERVISOR, route, dict(resolution="resolved_corrected", corrected_evidence_version=2,
                  resolution_note="拒絕"), version=p.version()).status_code == 409
    ok(p.post(SUPERVISOR, route, dict(resolution="resolved_no_change", resolution_note="限制使用"),
              version=p.version()))
    closed = p.view()["discrepancies"][-1]
    assert closed["status"] == "closed_administratively" and closed["resolved_by"]
    assert closed["resolution_note"] == "限制使用"
    assert "resolve_member_execution_discrepancy" not in p.view()["allowed_actions"]


@pytest.mark.skipif(not hasattr(contracts_plugin, "MemberPortfolioEventConsumer"), reason="requires complete-flow.patch")
@pytest.mark.parametrize("interruption", ["conflict", "window", "continuous"])
def test_round6_delivered_decision(portfolio, interruption):
    p = portfolio
    b = p.activate()
    record = p.receive(p.event(b))
    formal, pub = p.publish(record)
    path = p.workspace_decision(record, formal, pub, b)
    body = dict(customer_id=p.entry["customer_id"], contract_id=p.entry["contract_id"], publication_id=pub["id"],
                intake_channel="phone", category="research_question", subject="配置原因", description="說明配置", priority="normal")
    assert "open_member_follow_up" in p.view(ADVISOR)["allowed_actions"]
    assert p.view(ADVISOR)["decisions"][0]["follow_up_allowed"] is True
    assert p.post(ADVISOR, "/service-cases", body).status_code == 201
    if interruption == "conflict":
        ok(p.bind(p.source(observed_at=b.source_as_of, holdings_digest="other")))
        assert p.view()["status"] == "source_conflict"
        newer = p.source(observed_at=utc_now())
        ok(p.post(SUPERVISOR, p.route + "/portfolio", {
            "source_snapshot_id": str(newer.id), "advisor_id": p.seeder.actor(ADVISOR),
            "conflict_resolution_reason": "核定採用較新快照",
        }, version=p.version()))
    else:
        if interruption == "window":
            service = _service(p)
            original = service.policy
            service.policy = replace(original, freshness_window_seconds=60)
            assert p.view()["status"] == "source_stale"
        p.refresh()
    for step in range(2):
        if step:
            if interruption == "window":
                service.policy = original
            p.refresh()
        member = p.view(MEMBER)
        advisor = p.view(ADVISOR)
        assert member["status"] == "active"
        assert bool(member["decisions"]) == (interruption == "continuous")
        assert bool(advisor["decisions"]) == (interruption == "continuous")
        assert p.post(ADVISOR, "/service-cases", body).status_code == 403
        assert "open_member_follow_up" not in advisor["allowed_actions"]
        if interruption != "continuous":
            assert "report_member_portfolio_adoption" not in member["allowed_actions"]
            assert pub["id"] not in p.feed()
            assert p.post(MEMBER, path + "/adoption-reports", {"adoption": "adopted"},
                          version=p.version()).status_code == 404
        else:
            assert advisor["decisions"][0]["follow_up_allowed"] is False


@pytest.mark.skipif(not hasattr(contracts_plugin, "MemberPortfolioEventConsumer"), reason="requires complete-flow.patch")
def test_round6_coverage_period(portfolio):
    from modules.analytics.domain import Period, TAIPEI
    from modules.analytics.module_facts import ModuleFacts
    p = portfolio
    p.activate()
    before = utc_now()
    p.terminate()
    facts = ModuleFacts(lambda: p.world)

    def coverage(at):
        day = at.astimezone(TAIPEI).date()
        period = Period(day - timedelta(days=1), day + timedelta(days=1), at)
        result = facts._dedicated_member_metric(p.world.tenant_id, "dedicated_data_coverage_rate", period)
        assert not result.gaps
        return [(x.numerator, x.denominator) for x in result.samples if x.id == p.entry["contract_id"]]

    assert coverage(before) == [(1, 1)]
    assert coverage(utc_now()) == [(0, 1)]
    assert coverage(before + timedelta(days=36)) == []
