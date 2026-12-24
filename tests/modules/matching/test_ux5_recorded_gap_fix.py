"""UC-03-B step 2: a reviewer can open a clarification on a No Match. Gap G6 of UX5-MATCH-DEV-19.

Every command goes through the assembled application over HTTP and the store is only read. Customer
answers, model catalog, company approval and identities are synthetic. See ux5-recorded-gap-fix.md.
"""
from dataclasses import replace

import pytest

from qa.test_ux_v4_matching import REVIEWER, schema, validated
from qa.test_ux_v4_subscriptions import platform
from tests.modules.matching.test_ux5_matching_subflow_behavior import (
    HIGH_RISK, RECORDED, RESEARCH, assert_unchanged, desk, no_match, refused, rows,
)

CLARIFY = {"action": "request_clarification"}


def suitability_denial(desk):
    """The questionnaire rule finds the customer unsuitable, so no model is compared at all."""
    desk.offer("model-a")
    desk.assess([HIGH_RISK], "not_suitable", "low")
    desk.world.tick()
    return desk.staff()


def kyc_denial(desk):
    """The synthetic Profile source reports a rejected KYC. This is not a valid evaluation."""
    read = desk.inputs.read

    def rejected(*subject):
        found = read(*subject)
        return replace(found, profile=replace(found.profile, state="kyc_denied"))

    desk.inputs.read = rejected
    desk.offer("model-a")
    desk.world.tick()
    return desk.staff()


@pytest.mark.parametrize("arrange, reason", [
    (no_match, "no_eligible_listing"), (suitability_denial, "suitability_denied"), (kyc_denial, "suitability_denied"),
])
def test_a_no_match_is_clarified_once_and_its_conclusion_stands(desk, schema, arrange, reason):
    first = arrange(desk)
    assert (first["state"], first["reason"], first["stale"]) == ("no_match", reason, False)
    assert not first["clarification_requested"]
    member, business, services = desk.member(), desk.business(), desk.services()
    counts = desk.counts(first["cohort"])
    before, audits, events = desk.saved()

    response = desk.send(desk.path + "/evaluations", CLARIFY, version=first["version"], key="dispute-no-match")
    assert response.status_code == 200, response.text
    view = validated(response, schema, "PortfolioMatchingStaffView")
    # Only the clarification and the workspace version change. The rule result does not.
    assert view == {**first, "version": first["version"] + 1, "clarification_requested": True} == desk.staff()
    assert response.headers["ETag"] == f'"{view["version"]}"'

    saved = desk.saved()
    workspace, after_audits, after_events = saved
    audit, = after_audits[len(audits):]
    event, = after_events[len(events):]
    actor = desk.seeder.actor(REVIEWER)
    (run, by, at), = workspace.clarifications
    assert (run, by, at) == (first["evaluation_version"], actor, audit.recorded_at)
    assert workspace.runs == before.runs and workspace.handoffs == before.handoffs
    assert len(workspace.receipts) == len(before.receipts) + 1
    assert (audit.actor_id, audit.reason_code, audit.result) == (actor, "request_clarification", "succeeded")
    assert audit.aggregate_version == event.aggregate_version == view["version"]
    assert audit.correlation_id == event.correlation_id == response.headers["X-Correlation-Id"]
    assert event.event_type == RECORDED
    assert event.payload["action"] == "request_clarification"
    assert event.payload["evaluation_version"] == first["evaluation_version"]

    # The same command again writes nothing.
    replay = desk.send(desk.path + "/evaluations", CLARIFY, version=first["version"], key="dispute-no-match")
    assert replay.status_code == 200 and replay.headers["Idempotency-Replayed"] == "true"
    assert replay.json() == view and desk.saved() == saved
    # Another request for the same evaluation is recorded, but opens no second clarification.
    repeated = desk.command(CLARIFY)
    assert repeated.status_code == 200 and repeated.json() == view
    workspace, after_audits, after_events = desk.saved()
    assert workspace.clarifications == [(run, by, at)] and workspace.version == view["version"]
    assert (len(after_audits), len(after_events)) == (len(audits) + 2, len(events) + 2)

    # A dispute offers nothing to the member and starts no sale. The statistics stay as they were.
    assert desk.member() == {**member, "version": view["version"]}
    refused(desk.select("model-a"), 409, "matching_selection_ineligible")
    evaluated = desk.command({"action": "evaluate"})
    assert evaluated.status_code == 200 and evaluated.json() == view
    assert desk.counts(first["cohort"]) == counts
    assert desk.business() == business and desk.services() == services


def test_corrected_facts_give_a_new_evaluation_and_the_disputed_one_stays_on_record(desk):
    first = no_match(desk)
    assert desk.command(CLARIFY).status_code == 200
    clarifications = list(desk.saved()[0].clarifications)

    # The first correction still leaves every model excluded, and can be disputed again.
    desk.assess([RESEARCH], risk="low")
    desk.facts(risks=("low",), markets=("US", "JP"))
    desk.world.tick()
    second = desk.staff()
    assert second["state"] == "no_match" and not second["clarification_requested"]
    assert second["evaluation_version"] > first["evaluation_version"]
    assert desk.command(CLARIFY).status_code == 200

    # Hard limits decide before any ranking: the market restriction still excludes model-foreign.
    desk.assess([RESEARCH])
    desk.facts()
    desk.world.tick()
    third = desk.staff()
    assert third["state"] == "eligible" and not third["clarification_requested"]
    assert rows(third) == {
        "model-b": ("eligible", "meets_versioned_rules"), "model-foreign": ("excluded", "market_restricted"),
        "model-paused": ("excluded", "listing_unavailable"),
    }
    assert [row["portfolio_ref"] for row in desk.member()["candidates"]] == ["model-b"]

    # Both disputed results keep their own basis and their own clarification.
    assert_unchanged(desk, first, second)
    assert all(desk.staff(old["evaluation_version"])["clarification_requested"] for old in (first, second))
    assert len({view["assessment_ref"] for view in (first, second, third)}) == 3
    kept = desk.saved()[0].clarifications
    assert kept[:1] == clarifications
    assert [run for run, _, _ in kept] == [first["evaluation_version"], second["evaluation_version"]]


def test_a_refused_dispute_writes_nothing(desk):
    first = no_match(desk)
    saved, url = desk.saved(), desk.path + "/evaluations"
    for actor in ("sales", "sales-supervisor", "product-operator", "cms-supervisor", "suitability-authorizer", "member-a"):
        refused(desk.send(url, CLARIFY, version=first["version"], actor=actor), 403, "matching_staff_required")
    for body in ({**CLARIFY, "state": "eligible"}, {**CLARIFY, "portfolio_ref": "model-b"}):
        refused(desk.send(url, body, version=first["version"]), 422, "matching_invalid_action")
    refused(desk.send(url, CLARIFY), 428, "matching_version_required")
    refused(desk.send(url, CLARIFY, version=first["version"] + 1), 412, "matching_version_conflict")
    assert desk.saved() == saved

    opened = desk.send(url, CLARIFY, version=first["version"], key="dispute-no-match")
    assert opened.status_code == 200, opened.text
    saved = desk.saved()
    refused(desk.send(url, CLARIFY, version=first["version"]), 412, "matching_version_conflict")
    refused(desk.send(url, {"action": "evaluate"}, version=opened.json()["version"], key="dispute-no-match"),
            409, "matching_idempotency_conflict")
    # The replay carries the original result, so losing the role also loses the replay.
    refused(desk.send(url, CLARIFY, version=first["version"], key="dispute-no-match", actor="sales"),
            403, "matching_staff_required")
    assert desk.saved() == saved


@pytest.mark.parametrize("risk, state", [("low", "eligible"), ("high", "no_match")])
def test_an_outdated_no_match_is_evaluated_again_before_it_can_be_disputed(desk, risk, state):
    first = no_match(desk)
    _, audits, _ = desk.saved()
    desk.revise("model-b", risk_level=risk)
    assert desk.staff()["stale"]
    refused(desk.command(CLARIFY), 409, "matching_clarification_unavailable")
    # The synthetic world runs its workers after a request, so only the refresh is on record.
    workspace, after, _ = desk.saved()
    assert not workspace.clarifications and [row.reason_code for row in after[len(audits):]] == ["refresh"]

    current = desk.staff()
    assert current["state"] == state and current["evaluation_version"] == first["evaluation_version"] + 1
    assert "needs_review" not in {row_state for row_state, _ in rows(current).values()}
    saved = desk.saved()
    if state == "eligible":
        # A model is available now, and nothing in this result waits for a reviewer.
        refused(desk.command(CLARIFY), 409, "matching_clarification_unavailable")
        assert desk.saved() == saved
    else:
        # Still no match, but the clarification belongs to the new evaluation and not to the outdated one.
        assert desk.command(CLARIFY).status_code == 200
        assert [run for run, _, _ in desk.saved()[0].clarifications] == [current["evaluation_version"]]
    assert_unchanged(desk, first)
    assert not desk.staff(first["evaluation_version"])["clarification_requested"]
