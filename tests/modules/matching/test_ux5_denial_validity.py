"""UC-03-A: a suitability denial only decides matching while it is current."""
from datetime import datetime, timedelta, timezone

import pytest

from longhao_platform.synthetic_seed import iso
from modules.compliance.gate import CUSTOMER_DISPLAY, MODEL_SIGNAL_SUBSCRIPTION, SERVICE_ACTIVATION
from modules.matching.domain import Inputs, Profile
from modules.matching.rules import evaluate
from qa.test_ux_v4_matching import (
    MEMBER, METRICS, REVIEWER, auth, authority, catalog, command, matching_snapshot,
    ready_profile, scenario, schema, staff_path, validated,
)


NOW = datetime(2026, 12, 17, 21, 0, 0, tzinfo=timezone.utc)
SECOND = timedelta(seconds=1)
SELECT = {"action": "select", "portfolio_refs": ["model-a"]}


@pytest.mark.parametrize(
    "state, valid_until, expected_state, reason, valid",
    [
        ("not_suitable", NOW - SECOND, "needs_review", "profile_expired_or_incomplete", False),
        ("not_suitable", NOW, "needs_review", "profile_expired_or_incomplete", False),
        ("not_suitable", NOW + SECOND, "no_match", "suitability_denied", True),
        ("not_suitable", None, "needs_review", "profile_expired_or_incomplete", False),
        ("kyc_denied", None, "no_match", "suitability_denied", False),
        ("kyc_denied", NOW + SECOND, "no_match", "suitability_denied", False),
    ],
    ids=["expired", "at-expiry", "current", "missing", "kyc-denied", "kyc-with-deadline"],
)
def test_denial_validity(state, valid_until, expected_state, reason, valid):
    profile = Profile(
        reference="assessment-1", version="1:2:rule-1", state=state, valid_until=valid_until,
        allowed_risks=frozenset(), qualifications=frozenset(), restricted_markets=frozenset(),
        assessed_services=frozenset(),
    )
    decision = evaluate(Inputs(True, profile, (), ()), NOW)

    assert (decision.state, decision.reason, decision.valid_evaluation) == (expected_state, reason, valid)
    assert (decision.assessment_ref, decision.profile_version) == (profile.reference, profile.version)
    assert not decision.candidates and not decision.eligible


def approve_kyc(client, customer, due):
    path = f"/api/v1/kyc-submissions/{customer['kyc_submission_id']}"
    submission = client.get(path, headers=auth("kyc-reviewer"))
    payload = {
        "decision": "approve", "identity_verification_method": "manual_document_review",
        "verification_evidence_ids": submission.json()["document_ids"], "reason_code": "evidence_confirmed",
    }
    if due is not None:
        payload["next_review_due_at"] = iso(due)
    response = command(client, path + "/decision", "kyc-reviewer", submission, payload)
    assert response.status_code == 200, response.text


def assess(client, customer, due, *, service, decision, reason):
    path = f"/api/v1/applications/{customer['application_id']}"
    application = client.get(path, headers=auth("cms-operator"))
    response = command(client, path + "/suitability-assessments", REVIEWER, application, {
        "kyc_submission_id": customer["kyc_submission_id"], "questionnaire_version": "m03-suitability-questionnaire-v1",
        "rule_version": "m03-suitability-rule-v1", "service_codes": [service], "decision": decision,
        "answers": [
            {"question_id": "risk_tolerance", "answer_type": "choice", "choice_codes": ["low"]},
            {"question_id": "investment_experience_years", "answer_type": "number", "number_value": "1"},
        ],
        "conditions": [], "reason_code": reason, "next_review_due_at": iso(due),
    })
    assert response.status_code == 201, response.text
    return response.json()["id"]


def subscription_state(world):
    # M01 updates the existing application's gate when it consumes suitability.assessed.
    return (
        world.modules["M01"].repository.read(lambda state: frozenset(state.applications)),
        world.modules["M02"].repository.read(lambda state: state.entitlements),
    )


@pytest.mark.parametrize("due, state, evaluated", [
    (NOW - SECOND, "needs_review", 0),
    (NOW, "needs_review", 0),
    (NOW + SECOND, "no_match", 1),
    (None, "needs_review", 0),
])
def test_denial_projection_and_selection(scenario, schema, due, state, evaluated):
    client, world, summary = scenario
    customer = summary["customers"][1]
    subject = world.tenant_id, customer["customer_id"]
    matching = world.service("M03", "matching")
    matching.clock = lambda: NOW
    approve_kyc(client, customer, due)
    before = subscription_state(world)
    # The projection needs both deadlines, and takes the earlier one.
    assessment = assess(client, customer, NOW + timedelta(days=1), service="leveraged_fx",
                        decision="not_suitable", reason="risk_tolerance_mismatch")
    profile = matching.sources.read(*subject).profile
    assert (profile.state, profile.valid_until) == ("not_suitable", due)
    staff = validated(client.get(staff_path(customer), headers=auth(REVIEWER)), schema, "PortfolioMatchingStaffView")
    assert staff == matching.get(subject)
    assert staff["assessment_ref"] == assessment and not staff["stale"]
    assert staff["state"] == state and not staff["candidates"]
    assert staff["reason"] == ("suitability_denied" if evaluated else "profile_expired_or_incomplete")
    metrics = client.get(METRICS, headers=auth(REVIEWER), params={"cohort": staff["cohort"]})
    counts = validated(metrics, schema, "PortfolioMatchingMetrics")
    assert (counts["evaluated_members"], counts["matched_members"], counts["recommended_portfolios"]) == (evaluated, 0, 0)

    view = client.get(MEMBER, headers=auth("member-b"))
    member = validated(view, schema, "PortfolioMatchingMemberView")
    assert member["state"] == state and member["handoff_id"] is None and not member["candidates"]
    assert member["reason"] == ("no_eligible_listing" if evaluated else "evaluation_pending")
    snapshot = matching_snapshot(world, customer)
    rejected = command(client, MEMBER + "/selection", "member-b", view, SELECT)
    assert rejected.status_code == 409 and rejected.json()["code"] == "matching_selection_ineligible"
    assert matching_snapshot(world, customer) == snapshot
    assert subscription_state(world) == before
