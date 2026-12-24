"""UC-03-B-E02: upstream source read/confirmation failures return retryable 503. Gap G10 of UX5-MATCH-DEV-19.

Every HTTP call runs through the assembled application with TestClient(raise_server_exceptions=False) so
unhandled 500s fail on assertion cleanly. No direct PostgreSQL connections are used. Identities, profile
facts, model catalog, company approval and stores are synthetic. See ux5-reevaluation-gap-fix.md.
"""
from dataclasses import replace
from datetime import datetime, timezone

from fastapi.testclient import TestClient
import pytest

from longhao_platform.types import PlatformError
from modules.compliance.gate import CUSTOMER_DISPLAY, MODEL_SIGNAL_SUBSCRIPTION
from modules.kyc_suitability.domain import DependencyUnavailableError
from qa.test_ux_v4_matching import (
    MEMBER, METRICS, REVIEWER, auth, authority, catalog, matching_snapshot, ready_profile, scenario, schema,
    staff_path,
)
from qa.test_ux_v4_subscriptions import APPLICATIONS, platform
from tests.modules.matching.test_ux5_matching_subflow_behavior import (
    assert_unchanged, desk, no_match, refused, rows, subscribable,
)

SOURCE_ERRORS = (TimeoutError, ConnectionError, DependencyUnavailableError)


def _assert_problem_503(response, schema, marker):
    assert response.status_code == 503, (response.status_code, response.text)
    assert response.headers["content-type"] == "application/problem+json"
    assert marker not in response.text
    body = response.json()
    schema.evolve(schema={"$ref": "#/components/schemas/Problem"}).validate(body)
    assert body["status"] == 503
    assert body["code"] == "matching_source_unavailable"
    assert body["retryable"] is True
    assert body["correlation_id"] == response.headers["X-Correlation-Id"]


@pytest.mark.parametrize("error_type", SOURCE_ERRORS)
def test_source_read_failures_return_retryable_503_and_never_become_no_match(
    subscribable, schema, monkeypatch, error_type,
):
    desk = subscribable
    first = desk.staff()
    desk.facts(markets=("US", "JP"))
    desk.world.tick()
    second = desk.staff()
    assert first["evaluation_version"] < second["evaluation_version"]

    chosen = desk.select("model-a")
    assert chosen.status_code == 200, chosen.text
    handoff_id = chosen.json()["handoff_id"]
    current_view = desk.staff()
    member_view = desk.member()
    assert member_view["handoff_id"] == handoff_id

    saved_before = desk.saved()
    business_before = desk.business()
    services_before = desk.services()
    counts_before = desk.counts(second["cohort"])

    marker = "synthetic internal source detail"

    def fail_read(*subject):
        raise error_type(marker)

    client = TestClient(desk.client.app, raise_server_exceptions=False)
    monkeypatch.setattr(desk.inputs, "read", fail_read)

    staff_headers = auth(REVIEWER)
    member_headers = auth("member-a")
    eval_key = "retry-after-outage-eval"
    eval_headers = staff_headers | {"If-Match": f'"{current_view["version"]}"', "Idempotency-Key": eval_key}
    clarify_headers = staff_headers | {"If-Match": f'"{current_view["version"]}"', "Idempotency-Key": "outage-clarify"}
    select_headers = member_headers | {"If-Match": f'"{member_view["version"]}"', "Idempotency-Key": "outage-select"}
    decline_headers = member_headers | {"If-Match": f'"{member_view["version"]}"', "Idempotency-Key": "outage-decline"}

    for response in (
        client.get(desk.path, headers=staff_headers),
        client.get(desk.path, headers=staff_headers, params={"evaluation_version": first["evaluation_version"]}),
        client.get(
            desk.path + "/contract-impact",
            headers=staff_headers,
            params={"previous_version": first["evaluation_version"], "current_version": second["evaluation_version"]},
        ),
        client.get(MEMBER, headers=member_headers),
        client.post(desk.path + "/evaluations", headers=eval_headers, json={"action": "evaluate"}),
        client.post(desk.path + "/evaluations", headers=clarify_headers, json={"action": "request_clarification"}),
        client.post(MEMBER + "/selection", headers=select_headers, json={"action": "select", "portfolio_refs": ["model-b"]}),
        client.post(MEMBER + "/selection", headers=decline_headers, json={"action": "decline", "portfolio_refs": []}),
    ):
        _assert_problem_503(response, schema, marker)

    # Downstream handoff read must fail closed rather than serve a cached selection or raise 500.
    assert desk.matching.subscription_input(desk.world.tenant_id, desk.customer, handoff_id) is None
    checkout = client.post(
        "/api/v1" + APPLICATIONS,
        headers=member_headers | {"Idempotency-Key": "outage-checkout"},
        json={"plan_id": "model_signal", "handoff_id": handoff_id, "preceding_contract_id": desk.active["contract_id"]},
    )
    refused(checkout, 409, "match_handoff_unavailable")

    assert desk.saved() == saved_before
    assert desk.business() == business_before
    assert desk.services() == services_before

    # Recovery preserves history, active handoff, and allows safe retry with the same Idempotency-Key.
    monkeypatch.undo()
    assert desk.staff() == current_view
    assert desk.member()["handoff_id"] == handoff_id
    assert desk.counts(second["cohort"]) == counts_before
    assert_unchanged(desk, first, second)

    retried = client.post(desk.path + "/evaluations", headers=eval_headers, json={"action": "evaluate"})
    assert retried.status_code == 200, retried.text
    assert retried.headers["Idempotency-Replayed"] == "false"
    assert retried.json() == current_view
    after_retry = desk.saved()
    assert len(after_retry[0].runs) == len(saved_before[0].runs)
    assert len(after_retry[1]) == len(saved_before[1]) + 1
    assert len(after_retry[2]) == len(saved_before[2]) + 1

    replayed = client.post(desk.path + "/evaluations", headers=eval_headers, json={"action": "evaluate"})
    assert replayed.status_code == 200, replayed.text
    assert replayed.headers["Idempotency-Replayed"] == "true"
    assert replayed.json() == current_view
    assert desk.saved() == after_retry


@pytest.mark.parametrize("error_type", SOURCE_ERRORS)
def test_subscription_confirmation_source_failures_return_retryable_503_without_partial_writes(
    subscribable, schema, monkeypatch, error_type,
):
    desk = subscribable
    first = desk.staff()
    chosen = desk.select("model-a")
    assert chosen.status_code == 200, chosen.text
    handoff_id = chosen.json()["handoff_id"]
    current_view = desk.staff()
    member_view = desk.member()

    saved_before = desk.saved()
    business_before = desk.business()
    marker = "synthetic subscription confirmation detail"

    def fail_subscribed(tenant_id, ref):
        raise error_type(marker)

    client = TestClient(desk.client.app, raise_server_exceptions=False)
    monkeypatch.setattr(desk.inputs, "subscribed_portfolios", fail_subscribed)

    metrics_resp = client.get(METRICS, headers=auth(REVIEWER), params={"cohort": first["cohort"]})
    _assert_problem_503(metrics_resp, schema, marker)

    decline_resp = client.post(
        MEMBER + "/selection",
        headers=auth("member-a") | {"If-Match": f'"{member_view["version"]}"', "Idempotency-Key": "sub-outage-decline"},
        json={"action": "decline", "portfolio_refs": []},
    )
    _assert_problem_503(decline_resp, schema, marker)

    # A catalog change makes evaluate call _update -> _close_handoff -> subscribed_portfolios inside atomic().
    desk.revise("model-b", risk_level="high")
    eval_key = "sub-outage-eval-retry"
    eval_headers = auth(REVIEWER) | {"If-Match": f'"{current_view["version"]}"', "Idempotency-Key": eval_key}
    eval_resp = client.post(desk.path + "/evaluations", headers=eval_headers, json={"action": "evaluate"})
    _assert_problem_503(eval_resp, schema, marker)

    # Atomic rollback: no version bump, no new run, pending handoff still stored, no audit/outbox/receipt.
    assert desk.saved() == saved_before
    assert desk.business() == business_before
    assert desk.saved()[0].pending_handoff == handoff_id
    stale_member = desk.member()
    assert stale_member["reason"] == "evaluation_stale" and stale_member["handoff_id"] is None

    # After recovery, metrics and the retried command with the same key both succeed cleanly.
    monkeypatch.undo()
    recovered_metrics = client.get(METRICS, headers=auth(REVIEWER), params={"cohort": first["cohort"]})
    assert recovered_metrics.status_code == 200, recovered_metrics.text
    assert recovered_metrics.json()["evaluated_members"] == 1

    retried = client.post(desk.path + "/evaluations", headers=eval_headers, json={"action": "evaluate"})
    assert retried.status_code == 200, retried.text
    assert retried.headers["Idempotency-Replayed"] == "false"
    updated_view = retried.json()
    assert updated_view["evaluation_version"] == first["evaluation_version"] + 1
    assert rows(updated_view)["model-b"] == ("excluded", "risk_outside_profile")
    assert updated_view["handoff_id"] is None

    after_retry = desk.saved()
    assert after_retry[0].pending_handoff is None
    assert handoff_id in after_retry[0].closed_handoffs
    assert len(after_retry[0].runs) == len(saved_before[0].runs) + 1
    assert len(after_retry[1]) == len(saved_before[1]) + 1
    assert len(after_retry[2]) == len(saved_before[2]) + 1
    assert_unchanged(desk, first)

    replayed = client.post(desk.path + "/evaluations", headers=eval_headers, json={"action": "evaluate"})
    assert replayed.status_code == 200, replayed.text
    assert replayed.headers["Idempotency-Replayed"] == "true"
    assert replayed.json() == updated_view
    assert desk.saved() == after_retry


def _approve_and_assess_second(client, world, customer):
    submission_path = f"/api/v1/kyc-submissions/{customer['kyc_submission_id']}"
    submission = client.get(submission_path, headers=auth("kyc-reviewer"))
    assert submission.status_code == 200, submission.text
    approved = client.post(
        submission_path + "/decision",
        headers=auth("kyc-reviewer") | {"If-Match": submission.headers["ETag"], "Idempotency-Key": "second-kyc-approve"},
        json={
            "decision": "approve", "identity_verification_method": "manual_document_review",
            "verification_evidence_ids": submission.json()["document_ids"], "reason_code": "evidence_confirmed",
            "next_review_due_at": "2040-01-01T00:00:00Z",
        },
    )
    assert approved.status_code == 200, approved.text
    app = client.get(f"/api/v1/applications/{customer['application_id']}", headers=auth("cms-operator"))
    assert app.status_code == 200, app.text
    assessed = client.post(
        f"/api/v1/applications/{customer['application_id']}/suitability-assessments",
        headers=auth(REVIEWER) | {"If-Match": app.headers["ETag"], "Idempotency-Key": "second-suitability"},
        json={
            "kyc_submission_id": customer["kyc_submission_id"],
            "questionnaire_version": "m03-suitability-questionnaire-v1",
            "rule_version": "m03-suitability-rule-v1", "service_codes": ["RESEARCH_ACCESS"], "decision": "suitable",
            "answers": [
                {"question_id": "risk_tolerance", "answer_type": "choice", "choice_codes": ["medium"]},
                {"question_id": "investment_experience_years", "answer_type": "number", "number_value": "5"},
            ],
            "conditions": [], "reason_code": "synthetic_review", "next_review_due_at": "2040-01-01T00:00:00Z",
        },
    )
    assert assessed.status_code == 201, assessed.text
    return {**customer, "suitability_assessment_id": assessed.json()["id"]}


def test_refresh_tracked_isolates_failing_subject_and_raises_retryable_503(scenario, monkeypatch):
    client, world, summary = scenario
    first, second = summary["customers"][:2]
    second = _approve_and_assess_second(client, world, second)
    ready_profile(client, world, first)
    ready_profile(client, world, second)
    # Fail on the customer processed first in sorted(subjects) order so isolation is tested deterministically.
    failing, healthy = sorted((first, second), key=lambda row: row["customer_id"])
    inputs = world.service("M03", "matching_inputs")
    matching = world.service("M03", "matching")
    listings, offers = catalog(summary, datetime.now(timezone.utc))
    inputs.set_catalog(listings[:2], offers[:2])
    world.tick()

    before_failing = matching_snapshot(world, failing)
    before_healthy = matching_snapshot(world, healthy)
    assert before_failing[0].runs[-1].decision.state == "eligible"
    assert before_healthy[0].runs[-1].decision.state == "eligible"

    # Pause model-b so both customers have a pending refresh.
    inputs.set_catalog((replace(listings[0], state="paused"), listings[1]), offers[:2])
    real_read = inputs.read
    marker = "synthetic worker timeout"

    def read_with_single_outage(tenant_id, customer_id):
        if customer_id == failing["customer_id"]:
            raise TimeoutError(marker)
        return real_read(tenant_id, customer_id)

    monkeypatch.setattr(inputs, "read", read_with_single_outage)
    subjects = ((world.tenant_id, failing["customer_id"]), (world.tenant_id, healthy["customer_id"]))
    with pytest.raises(PlatformError) as exc_info:
        matching.refresh_tracked(subjects, tenant_id=world.tenant_id)
    assert (exc_info.value.status, exc_info.value.code, exc_info.value.retryable) == (
        503, "matching_source_unavailable", True,
    )
    assert marker not in exc_info.value.detail

    # Failing customer stays completely untouched (never becomes no_match). Unaffected customer refreshes.
    assert matching_snapshot(world, failing) == before_failing
    after_healthy = matching_snapshot(world, healthy)
    assert len(after_healthy[0].runs) == len(before_healthy[0].runs) + 1
    assert after_healthy[0].runs[-1].decision.eligible.keys() == {"model-a"}
    assert len(after_healthy[1]) == len(before_healthy[1]) + 1
    assert len(after_healthy[2]) == len(before_healthy[2]) + 1

    # After recovery, failing customer refreshes once and preserves its historical runs; another pass is a no-op.
    monkeypatch.undo()
    matching.refresh_tracked(subjects, tenant_id=world.tenant_id)
    after_failing = matching_snapshot(world, failing)
    assert len(after_failing[0].runs) == len(before_failing[0].runs) + 1
    assert after_failing[0].runs[:-1] == before_failing[0].runs
    assert after_failing[0].runs[-1].decision.eligible.keys() == {"model-a"}
    assert len(after_failing[1]) == len(before_failing[1]) + 1
    assert len(after_failing[2]) == len(before_failing[2]) + 1
    assert matching_snapshot(world, healthy) == after_healthy

    matching.refresh_tracked(subjects, tenant_id=world.tenant_id)
    assert matching_snapshot(world, failing) == after_failing
    assert matching_snapshot(world, healthy) == after_healthy


def test_refresh_tracked_reports_the_first_of_several_failures_and_still_tries_everyone(scenario, monkeypatch):
    client, world, summary = scenario
    customers = summary["customers"][:2]
    customers = [customers[0], _approve_and_assess_second(client, world, customers[1])]
    for customer in customers:
        ready_profile(client, world, customer)
    first, last = sorted(customers, key=lambda row: row["customer_id"])
    inputs = world.service("M03", "matching_inputs")
    matching = world.service("M03", "matching")
    listings, offers = catalog(summary, datetime.now(timezone.utc))
    inputs.set_catalog(listings[:2], offers[:2])
    world.tick()

    # The first customer fails inside the transaction, while its pending handoff is being closed.
    subject = (world.tenant_id, first["customer_id"])
    chosen, _ = matching.member_command(
        subject, "00000000-0000-0000-0000-00000000000a", "first-selects",
        matching.get(subject, member=True)["version"], "select", ["model-a"],
        correlation_id="00000000-0000-0000-0000-00000000000b",
    )
    before = [matching_snapshot(world, customer) for customer in (first, last)]
    inputs.set_catalog((replace(listings[0], state="paused"), listings[1]), offers[:2])
    real_read, reads = inputs.read, []

    def read(tenant_id, customer_id):
        reads.append(customer_id)
        if customer_id == last["customer_id"]:
            raise ConnectionError("synthetic read outage")
        return real_read(tenant_id, customer_id)

    def subscribed(tenant_id, handoff_id):
        assert handoff_id == chosen["handoff_id"]
        raise DependencyUnavailableError("synthetic confirmation outage")

    monkeypatch.setattr(inputs, "read", read)
    monkeypatch.setattr(inputs, "subscribed_portfolios", subscribed)
    with pytest.raises(PlatformError) as exc_info:
        matching.refresh_tracked(tenant_id=world.tenant_id)
    assert (exc_info.value.status, exc_info.value.code) == (503, "matching_source_unavailable")
    assert exc_info.value.detail.startswith("訂閱確認來源")  # The later read failure does not replace it.
    assert reads == [first["customer_id"], first["customer_id"], last["customer_id"]]
    assert [matching_snapshot(world, customer) for customer in (first, last)] == before

    monkeypatch.undo()
    matching.refresh_tracked(tenant_id=world.tenant_id)
    for customer, (workspace, audits, events) in zip((first, last), before, strict=True):
        after = matching_snapshot(world, customer)
        assert after[0].runs[:-1] == workspace.runs
        assert after[0].runs[-1].decision.eligible.keys() == {"model-a"}
        assert (len(after[1]), len(after[2])) == (len(audits) + 1, len(events) + 1)


def test_authorization_stale_version_and_no_match_protection_hold_across_source_outage(desk, monkeypatch):
    first = no_match(desk)
    saved_before = desk.saved()
    business_before = desk.business()
    client = TestClient(desk.client.app, raise_server_exceptions=False)

    def fail_read(*subject):
        raise TimeoutError("synthetic outage during guard checks")

    with monkeypatch.context() as patch:
        patch.setattr(desk.inputs, "read", fail_read)
        for actor in ("sales", "sales-supervisor", "product-operator", "member-a"):
            refused(client.get(desk.path, headers=auth(actor)), 403, "matching_staff_required")
            refused(
                client.post(
                    desk.path + "/evaluations",
                    headers=auth(actor) | {"If-Match": f'"{first["version"]}"', "Idempotency-Key": f"guard-{actor}"},
                    json={"action": "evaluate"},
                ),
                403, "matching_staff_required",
            )
        refused(client.get(MEMBER, headers=auth("sales")), 403, "matching_member_required")
        for body in ({"action": "force_eligible"}, {"action": "evaluate", "state": "eligible"}):
            refused(
                client.post(
                    desk.path + "/evaluations",
                    headers=auth(REVIEWER) | {"If-Match": f'"{first["version"]}"', "Idempotency-Key": "invalid-body"},
                    json=body,
                ),
                422, "matching_invalid_action",
            )
        refused(
            client.post(
                desk.path + "/evaluations",
                headers=auth(REVIEWER) | {"Idempotency-Key": "missing-if-match"},
                json={"action": "evaluate"},
            ),
            428, "matching_version_required",
        )
        # Withdrawn company display approval fails closed before touching the upstream source.
        desk.authority.rows.clear()
        refused(client.get(desk.path, headers=auth(REVIEWER)), 403, "COMPANY_CAPABILITY_NOT_APPROVED")
        desk.authority.approve(MODEL_SIGNAL_SUBSCRIPTION, CUSTOMER_DISPLAY)
        assert desk.saved() == saved_before
        assert desk.business() == business_before

    # After recovery, a genuine no_match still rejects overrides and stale versions.
    assert desk.staff() == first
    refused(
        desk.send(desk.path + "/evaluations", {"action": "evaluate"}, version=first["version"], actor="sales"),
        403, "matching_staff_required",
    )
    refused(
        desk.send(desk.path + "/evaluations", {"action": "evaluate"}, version=first["version"] + 1),
        412, "matching_version_conflict",
    )
    assert desk.saved() == saved_before

    # Missing catalog (None) produces needs_review/source_unavailable, never no_match, and keeps history intact.
    desk.inputs.set_catalog(None, None)
    desk.world.tick()
    unavailable = desk.staff()
    assert (unavailable["state"], unavailable["reason"], unavailable["candidates"]) == (
        "needs_review", "source_unavailable", [],
    )
    assert desk.saved()[0].runs[-1].decision.valid_evaluation is False
    assert_unchanged(desk, first)
