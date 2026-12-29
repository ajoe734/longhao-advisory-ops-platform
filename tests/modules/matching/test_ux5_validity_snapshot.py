"""UC-03-A/C: read the Profile deadline from the committed Run, even after re-evaluation."""
from dataclasses import FrozenInstanceError
from datetime import datetime, timedelta, timezone

import pytest

from modules.compliance.gate import CUSTOMER_DISPLAY, MODEL_SIGNAL_SUBSCRIPTION, SERVICE_ACTIVATION
from qa.test_ux_v4_matching import (
    MEMBER, REVIEWER, auth, authority, catalog, command, matching_snapshot, ready_profile,
    scenario, schema, staff_path, validated,
)
from tests.modules.matching.test_ux5_denial_validity import SELECT, approve_kyc, assess, subscription_state


NOW = datetime(2026, 12, 18, 8, 0, 0, 123456, tzinfo=timezone.utc)
SECOND = timedelta(seconds=1)


@pytest.mark.parametrize("due, state, reason", [
    (NOW + SECOND, "no_match", "suitability_denied"),
    (NOW, "needs_review", "profile_expired_or_incomplete"),
    (NOW - SECOND, "needs_review", "profile_expired_or_incomplete"),
    (None, "needs_review", "profile_expired_or_incomplete"),
], ids=["before", "at-expiry", "after", "missing-deadline"])
def test_denial_run_keeps_projected_deadline(scenario, due, state, reason):
    client, world, summary = scenario
    customer = summary["customers"][1]
    matching = world.service("M03", "matching")
    matching.clock = lambda: NOW
    approve_kyc(client, customer, due)
    assessment = assess(client, customer, NOW + timedelta(days=1), service="leveraged_fx",
                        decision="not_suitable", reason="risk_tolerance_mismatch")
    profile = matching.sources.read(world.tenant_id, customer["customer_id"]).profile
    assert (profile.reference, profile.valid_until) == (assessment, due)

    workspace, _, _ = matching_snapshot(world, customer)
    run, = workspace.runs
    decision = run.decision
    assert run.evaluated_at == NOW
    assert (decision.state, decision.reason) == (state, reason)
    assert (decision.assessment_ref, decision.profile_version) == (assessment, profile.version)
    assert decision.profile_valid_until == due


def assess_suitable(client, world, customer, due):
    assessment = assess(client, customer, due, service="RESEARCH_ACCESS", decision="suitable", reason="rule_pass")
    ready_profile(client, world, {**customer, "suitability_assessment_id": assessment})
    matching = world.service("M03", "matching")
    matching.refresh_tracked()
    profile = matching.sources.read(world.tenant_id, customer["customer_id"]).profile
    assert (profile.reference, profile.valid_until) == (assessment, due)
    return profile


def test_missing_profile_stays_absent_when_only_catalog_is_missing_later(scenario):
    client, world, summary = scenario
    customer = summary["customers"][1]
    path = staff_path(customer)
    matching = world.service("M03", "matching")
    matching.clock = lambda: NOW
    initial = client.get(path, headers=auth(REVIEWER))
    response = command(client, path + "/evaluations", REVIEWER, initial, {"action": "evaluate"})
    assert response.status_code == 200 and response.json()["reason"] == "profile_incomplete"
    workspace, _, _ = matching_snapshot(world, customer)
    first, = workspace.runs
    decision = first.decision
    assert (decision.assessment_ref, decision.profile_version, decision.profile_valid_until) == (None, None, None)

    approve_kyc(client, customer, NOW + timedelta(days=1))
    profile = assess_suitable(client, world, customer, NOW + SECOND)
    updated, _, _ = matching_snapshot(world, customer)
    assert updated.runs[0] == first
    latest = updated.runs[-1].decision
    assert (latest.state, latest.reason) == ("needs_review", "source_unavailable")
    assert (latest.assessment_ref, latest.profile_version) == (profile.reference, profile.version)
    assert latest.profile_valid_until == profile.valid_until


def test_clarification_receipt_before_profile_completion_cannot_write_to_later_run(scenario):
    client, world, summary = scenario
    customer = summary["customers"][1]
    path = staff_path(customer)
    world.service("M03", "matching").clock = lambda: NOW
    initial = client.get(path, headers=auth(REVIEWER))
    first = command(client, path + "/evaluations", REVIEWER, initial, {"action": "evaluate"})
    assert first.status_code == 200 and first.headers["ETag"] == '"2"'
    assert first.json()["evaluation_version"] == 1 and first.json()["assessment_ref"] is None

    def clarify(key):
        return command(client, path + "/evaluations", REVIEWER, first, {"action": "request_clarification"}, key=key)

    before, audits, events = matching_snapshot(world, customer)
    issued = clarify("before-profile")
    assert issued.status_code == 200 and issued.headers["Idempotency-Replayed"] == "false"
    assert issued.json()["clarification_requested"] and issued.json()["assessment_ref"] is None
    after, written, emitted = matching_snapshot(world, customer)
    assert after.runs == before.runs
    assert len(after.clarifications) == len(before.clarifications) + 1
    assert len(after.receipts) == len(before.receipts) + 1 and len(after.activity) == len(before.activity) + 1
    assert len(written) == len(audits) + 1 and len(emitted) == len(events) + 1
    assert written[-1].correlation_id == emitted[-1].correlation_id == issued.headers["X-Correlation-Id"]

    approve_kyc(client, customer, NOW + timedelta(days=1))
    profile = assess_suitable(client, world, customer, NOW + SECOND)
    latest = client.get(path, headers=auth(REVIEWER)).json()
    assert latest["assessment_ref"] == profile.reference and latest["evaluation_version"] > 1
    assert not latest["clarification_requested"]
    history = path + "?evaluation_version=1"
    assert client.get(history, headers=auth("sales")).status_code == 403
    prior = client.get(history, headers=auth(REVIEWER)).json()
    assert prior["evaluation_version"] == 1 and prior["assessment_ref"] is None and prior["clarification_requested"]
    committed = matching_snapshot(world, customer)
    replay = clarify("before-profile")
    assert replay.status_code == 200 and replay.headers["Idempotency-Replayed"] == "true"
    assert replay.json() == issued.json()
    assert clarify("never-delivered").status_code == 412
    assert matching_snapshot(world, customer) == committed
    assert client.get(path, headers=auth(REVIEWER)).json() == latest


def test_expiry_and_new_profile_preserve_runs_and_close_old_handoff(scenario, authority, schema):
    client, world, summary = scenario
    customer = summary["customers"][1]
    subject = world.tenant_id, customer["customer_id"]
    path = staff_path(customer)
    matching = world.service("M03", "matching")
    matching.clock = lambda: NOW
    authority.approve(MODEL_SIGNAL_SUBSCRIPTION, CUSTOMER_DISPLAY, SERVICE_ACTIVATION)
    matching.sources.set_catalog(*catalog(summary, NOW))
    approve_kyc(client, customer, NOW + timedelta(days=1))
    due = NOW + SECOND
    original = assess_suitable(client, world, customer, due)
    member = client.get(MEMBER, headers=auth("member-b"))

    def select():
        return command(client, MEMBER + "/selection", "member-b", member, SELECT, key="original-selection")

    selection = validated(select(), schema, "PortfolioMatchingMemberView")
    handoff = selection["handoff_id"]
    before, audits, events = matching_snapshot(world, customer)
    eligible = before.runs[-1]
    assert eligible.decision.state == "eligible" and eligible.decision.profile_valid_until == due
    assert (eligible.decision.assessment_ref, eligible.decision.profile_version) == (original.reference, original.version)
    with pytest.raises(FrozenInstanceError):
        eligible.decision.profile_valid_until = NOW
    transfer = matching.subscription_input(*subject, handoff)
    assert set(transfer) == {
        "handoff_id", "customer_id", "evaluation_version", "portfolios", "package_version_id", "service_selections",
    }
    assert transfer["evaluation_version"] == eligible.version
    portfolio, = transfer["portfolios"]
    service, = transfer["service_selections"]
    assert set(portfolio) == {"portfolio_ref", "listing_version", "description_version", "offer_version"}
    assert set(service) == {
        "service_code", "offer_version", "quantity", "billing_interval", "quoted_price", "tax_mapping_version",
    }
    assert service["quoted_price"] == {"amount": "1500.00", "currency": "TWD"}

    # The live check must block even before the next Run closes the pending handoff.
    matching.clock = lambda: due
    assert matching.subscription_input(*subject, handoff) is None
    stale = client.get(path, headers=auth(REVIEWER))
    assert validated(stale, schema, "PortfolioMatchingStaffView")["stale"]

    def reevaluate():
        return command(client, path + "/evaluations", REVIEWER, stale, {"action": "evaluate"}, key="at-deadline")

    expired = validated(reevaluate(), schema, "PortfolioMatchingStaffView")
    assert (expired["state"], expired["reason"]) == ("needs_review", "profile_expired_or_incomplete")
    committed, after_audits, after_events = matching_snapshot(world, customer)
    assert committed.runs[:-1] == before.runs
    latest = committed.runs[-1]
    assert (latest.evaluated_at, latest.decision.profile_valid_until) == (due, due)
    assert latest.decision.source_digest == eligible.decision.source_digest
    assert not latest.decision.valid_evaluation and latest.decision.profile_version == original.version
    assert committed.pending_handoff is None and handoff in committed.closed_handoffs
    assert len(committed.receipts) == len(before.receipts) + 1
    action_audits = [row for row in after_audits if row.action != "m03.record_overdue_notice"]
    prev_action_audits = [row for row in audits if row.action != "m03.record_overdue_notice"]
    action_events = [row for row in after_events if row.event_type == "portfolio_matching.action_recorded"]
    prev_action_events = [row for row in events if row.event_type == "portfolio_matching.action_recorded"]
    assert len(action_audits) == len(prev_action_audits) + 1
    assert len(action_events) == len(prev_action_events) + 1
    notice_events = [row for row in after_events if row.event_type == "portfolio_matching.overdue_notice_recorded"]
    notice_audits = [row for row in after_audits if row.action == "m03.record_overdue_notice"]
    assert [row.payload["state"] for row in sorted(notice_events, key=lambda r: r.sequence_no)] == ["queued", "sent"]
    assert [row.reason_code for row in notice_audits] == ["overdue_notice_queued", "overdue_notice_sent"]

    matching.clock = lambda: due + SECOND
    replacement = assess_suitable(client, world, customer, due + timedelta(hours=1))
    assert replacement.version != original.version and replacement.reference != original.reference
    snapshot = matching_snapshot(world, customer)
    updated, _, recorded = snapshot
    assert updated.runs[:len(committed.runs)] == committed.runs
    current = updated.runs[-1].decision
    assert current.state == "eligible" and current.profile_valid_until == replacement.valid_until
    assert (current.assessment_ref, current.profile_version) == (replacement.reference, replacement.version)
    assert current.source_digest and current.source_digest != eligible.decision.source_digest
    for event in recorded:
        matching.catalog.validate(event.envelope())
        if event.event_type == "portfolio_matching.action_recorded":
            assert set(event.payload) == {"action", "actor_id", "purpose", "evaluation_version", "rule_version"}
        elif event.event_type == "portfolio_matching.overdue_notice_recorded":
            assert event.payload["policy_status"] == "TBD"
    historical = client.get(path, headers=auth(REVIEWER), params={"evaluation_version": eligible.version})
    history = validated(historical, schema, "PortfolioMatchingStaffView")
    assert (history["state"], history["profile_version"]) == ("eligible", original.version)

    # Original receipts still describe their original results, including the now closed handoff ID.
    for retry, expected in ((reevaluate, expired), (select, selection)):
        replay = retry()
        assert replay.headers["Idempotency-Replayed"] == "true" and replay.json() == expected
    matching.refresh_tracked()
    assert matching_snapshot(world, customer) == snapshot
    assert matching.subscription_input(*subject, handoff) is None
    current_member = client.get(MEMBER, headers=auth("member-b"))
    assert validated(current_member, schema, "PortfolioMatchingMemberView")["handoff_id"] is None
    subscriptions = subscription_state(world)
    checkout = client.post(
        "/api/v1/subscriptions/applications", headers=auth("member-b") | {"Idempotency-Key": "old-handoff"},
        json={"plan_id": "model_signal", "handoff_id": handoff},
    )
    assert checkout.status_code == 409 and checkout.json()["code"] == "match_handoff_unavailable"
    assert subscription_state(world) == subscriptions and not world.failures
