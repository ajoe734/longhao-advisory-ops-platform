"""G5 of UX5-MEMBER-DEV-10: staff see which source expired and when, while nothing uses it.

Same assembled application and synthetic adapters as test_ux5_member_subflow_behavior.py. The choice
of G5 among the seven recorded gaps and the results before and after are in ux5-recorded-gap-fix.md.
"""
from __future__ import annotations

from dataclasses import replace
from datetime import timedelta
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
    MEMBER, OTHER_MEMBER, SUPERVISOR, decisions_in_memory, ok, portfolio, refused,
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

        for actor in ("sales", "analyst", "contract-operator"):
            p.get(actor, p.route, status=403)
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
