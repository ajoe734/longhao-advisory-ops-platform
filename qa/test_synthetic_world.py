"""The composed development world: modules see each other through events and projections."""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from longhao_platform.app import PlatformRuntime
from longhao_platform.contracts import PlatformConfig
from longhao_platform.http import create_app
from datetime import timedelta
from uuid import uuid4

from longhao_platform.synthetic_identities import PERSONAS_BY_KEY
from longhao_platform.synthetic_seed import SERVICE_CODE, Seeder, _consent, iso, seed_app
from longhao_platform.synthetic_world import existing_world, latest_event, world_for


@pytest.fixture(scope="module")
def seeded():
    runtime = PlatformRuntime.bootstrap()
    app = create_app(runtime)
    summary = seed_app(app, runtime)
    return runtime, app, summary


def auth(persona: str) -> dict[str, str]:
    return {"Authorization": PERSONAS_BY_KEY[persona].authorization}


def test_world_binds_every_module_with_its_consumer(seeded):
    runtime, _app, _summary = seeded
    status = existing_world(runtime).status()
    expected = [f"M{n:02d}" for n in range(1, 15)]
    assert status["bound_modules"] == expected
    assert status["consumers"] == expected


def test_seed_runs_without_failures_and_no_event_is_left_waiting(seeded):
    runtime, _app, summary = seeded
    assert summary["failures"] == []
    status = existing_world(runtime).status()
    assert status["pending_retries"] == []
    failed = [(d.event_type, d.target, d.code) for d in existing_world(runtime).deliveries if d.status in {"failed", "skipped"}]
    assert failed == []


def test_onboarded_customer_has_an_effective_contract_and_active_entitlement(seeded):
    _runtime, app, summary = seeded
    member_a = summary["customers"][0]
    assert member_a["stage"] == "effective"
    client = TestClient(app)
    contract = client.get(f"/api/v1/contracts/{member_a['contract_id']}", headers=auth("contract-operator"))
    assert contract.status_code == 200 and contract.json()["state"] == "effective"
    # M14 must consume M02's public service projection, not M02's repository.
    services = contract.json()["services"]
    assert [(row["contract_service_id"], row["service_code"], row["status"])
            for row in services] == [(member_a["contract_service_id"], SERVICE_CODE, "active")]
    entitlements = client.get(f"/api/v1/customers/{member_a['customer_id']}/entitlements", headers=auth("contract-operator"))
    assert [row["state"] for row in entitlements.json()["items"]] == ["active"]


def test_cross_module_projections_reached_downstream_modules(seeded):
    runtime, _app, _summary = seeded
    # the full delivery log, not the status endpoint's most recent 50
    delivered = {(d.event_type, d.target) for d in existing_world(runtime).deliveries if d.status == "applied"}
    for pair in [
        ("application.customer_signed", "M03"),   # M02 -> M03 signed application for KYC
        ("kyc.decision_recorded", "M02"),         # M03 -> M02 acceptance gate
        ("business_clearance.changed", "M02"),    # M04 -> M02 acceptance gate
        ("finance.payment_confirmed", "M02"),     # M14 -> M02 payment condition
        ("entitlement.changed", "M09"),           # M02 -> M09 delivery audience
        ("contract.effective", "M11"),            # M02 -> M11 ownership window
        ("customer.identity_linked", "M09"),      # partial subscriber, sequence gap accepted
    ]:
        assert pair in delivered, pair


def test_member_identity_acts_as_its_linked_customer(seeded):
    runtime, app, summary = seeded
    world = existing_world(runtime)
    member_a = summary["customers"][0]
    assert world.customer_for(str(PERSONAS_BY_KEY["member-a"].id)) == member_a["customer_id"]
    feed = TestClient(app).get("/api/v1/member/feed", headers=auth("member-a"))
    assert feed.status_code == 200


def test_world_status_is_operator_only(seeded):
    _runtime, app, _summary = seeded
    client = TestClient(app)
    assert client.get("/internal/platform/world").status_code == 401
    assert client.get("/internal/platform/world", headers=auth("sales")).status_code == 403
    assert client.get("/internal/platform/world", headers=auth("platform-admin")).status_code == 200


def test_no_world_without_synthetic_providers():
    class Runtime:
        config = PlatformConfig(environment="test", synthetic_providers=False, allow_missing_modules=True)

    assert world_for(Runtime()) is None


def test_signed_research_is_published_automatically_and_delivered_to_entitled_members(seeded):
    runtime, app, summary = seeded
    research = summary["research"][0]
    assert research["stage"] == "published"
    client = TestClient(app)
    publications = client.get("/api/v1/publications", headers=auth("analyst")).json()["items"]
    assert [(row["state"], row["recipient_count"]) for row in publications] == [("published", 1)]
    publication = client.get(f"/api/v1/publications/{research['publication_id']}", headers=auth("analyst"))
    report = client.get(f"/api/v1/report-versions/{research['report_version_id']}", headers=auth("analyst"))
    assert publication.status_code == report.status_code == 200
    assert report.json()["recommendation_version_ids"] == [research["recommendation_version_id"]]
    assert publication.json()["report_version_id"] == research["report_version_id"]
    assert publication.json()["recommendation_version_ids"] == [research["recommendation_version_id"]]
    assert publication.json()["bundle_manifest_sha256"] == report.json()["bundle_manifest_sha256"]

    deliveries = client.get("/api/v1/deliveries", headers=auth("delivery-operator"))
    assert deliveries.status_code == 200
    assert [(row["state"], row["channel"], row["publication_id"]) for row in deliveries.json()["items"]] == [
        ("accepted", "legendflow", research["publication_id"])
    ]
    entitled = client.get("/api/v1/member/feed", headers=auth("member-a")).json()["items"]
    assert [row["action"] for row in entitled] == ["entry"]
    not_entitled = client.get("/api/v1/member/feed", headers=auth("member-b")).json()["items"]
    assert not_entitled == []
    assert client.get(f"/api/v1/member/reports/{research['report_version_id']}/access", headers=auth("member-a")).status_code == 200
    denied = client.get(f"/api/v1/member/reports/{research['report_version_id']}/access", headers=auth("member-b"))
    assert denied.status_code == 403 and denied.json()["code"] == "report_access_not_entitled"

    # A later worker tick is a safe replay: it cannot publish or dispatch a
    # second message for the already-verified signature.
    existing_world(runtime).tick()
    replayed = client.get("/api/v1/deliveries", headers=auth("delivery-operator")).json()["items"]
    assert [(row["id"], row["attempt_count"], row["state"]) for row in replayed] == [
        (row["id"], row["attempt_count"], row["state"]) for row in deliveries.json()["items"]
    ]


def test_synthetic_evidence_upload_needs_an_identity_and_reaches_every_module(seeded):
    runtime, app, _summary = seeded
    client = TestClient(app)
    assert client.post("/internal/platform/world/assets", json={"label": "x"}).status_code == 401
    bad = client.post("/internal/platform/world/assets", json={"label": "x", "classification": "public"}, headers=auth("kyc-reviewer"))
    assert bad.status_code == 422
    created = client.post("/internal/platform/world/assets", json={"label": "kyc evidence"}, headers=auth("kyc-reviewer"))
    assert created.status_code == 201
    asset_id = created.json()["asset_id"]
    world = existing_world(runtime)
    assert world.service("M02", "applications") is not None
    assert asset_id in world.assets


def test_converting_salesperson_gets_the_sales_share_of_recognized_revenue(seeded):
    _runtime, app, summary = seeded
    client = TestClient(app)
    member_a = summary["customers"][0]
    assert member_a["conversion_state"] == "approved"
    month = summary["month_close"]
    assert month["recognized"]["amount"] != "0"
    run = client.get(f"/api/v1/commissions/runs/{month['commission_run_id']}", headers=auth("commission-approver")).json()
    assert run["state"] == "approved"
    entries = client.get("/api/v1/commissions/entries", headers=auth("commission-approver")).json()["items"]
    entries = [row for row in entries if row["run_id"] == month["commission_run_id"]]
    by_type = {row["recipient_type"]: row for row in entries}
    assert by_type["sales"]["recipient_id"] == str(PERSONAS_BY_KEY["sales"].id)
    total = sum(float(row["amount"]["amount"]) for row in entries)
    # the base pool (10% of the recognized untaxed revenue) is fully allocated
    assert round(total, 2) == round(float(month["recognized"]["amount"]) * 0.10, 2)
    batch = client.get(f"/api/v1/commissions/payout-batches/{month['payout_batch_id']}", headers=auth("payroll-operator")).json()
    assert batch["state"] == "approval_pending"


def test_work_items_close_when_their_condition_is_resolved(seeded):
    _runtime, app, summary = seeded
    client = TestClient(app)
    member_a, member_b = summary["customers"]
    items = client.get("/api/v1/crm/worklists", headers=auth("sales-supervisor")).json()["items"]
    states = {(row["customer_id"], row["worklist"]): row["state"] for row in items}
    assert {key[1]: value for key, value in states.items() if key[0] == member_a["customer_id"]} == {
        "pending_review": "completed", "incomplete_application": "completed", "company_pool": "completed"}
    assert states[(member_b["customer_id"], "pending_review")] == "open"


def test_accepted_customer_is_active_and_owned(seeded):
    _runtime, app, summary = seeded
    client = TestClient(app)
    member_a, member_b = summary["customers"]
    assert client.get(f"/api/v1/customers/{member_a['customer_id']}", headers=auth("cms-operator")).json()["status"] == "active"
    assert client.get(f"/api/v1/customers/{member_b['customer_id']}", headers=auth("cms-operator")).json()["status"] == "applicant"
    history = client.get(f"/api/v1/customers/{member_a['customer_id']}/ownership-history", headers=auth("sales-supervisor")).json()
    assert [row["state"] for row in history["items"]] == ["active"]


def test_service_case_answer_is_approved_by_a_second_agent_and_sent(seeded):
    _runtime, app, summary = seeded
    client = TestClient(app)
    answered, waiting = summary["service_cases"]
    response = client.get(f"/api/v1/service-responses/{answered['response_id']}", headers=auth("service-agent")).json()
    assert response["state"] == "accepted"
    cases = {row["id"]: row for row in client.get("/api/v1/service-cases", headers=auth("service-supervisor")).json()["items"]}
    assert cases[waiting["case_id"]]["state"] == "new"
    # the case queue is staff-only
    assert client.get("/api/v1/service-cases", headers=auth("member-b")).status_code == 403


def test_finance_queues_have_work_and_nothing_was_paid_out(seeded):
    _runtime, app, summary = seeded
    client = TestClient(app)
    finance = summary["finance"]
    items = client.get("/api/v1/finance/reconciliation-items", headers=auth("finance-operator")).json()["items"]
    # only the provider line no payment matches is left to resolve; the member's payment reconciles
    assert [(row["status"] if "status" in row else row["state"]) for row in items] == ["open"]
    refund = client.get(f"/api/v1/finance/refunds/{finance['refund_id']}", headers=auth("finance-checker")).json()
    assert refund["state"] == "approval_pending"
    # Preserve the M14 invoice-line identity through the refund allocation.
    assert refund["allocations"][0]["invoice_line_ref"] == summary["customers"][0]["invoice_line_id"]
    export = client.get(f"/api/v1/finance/accounting-exports/{finance['accounting_export_id']}", headers=auth("finance-operator")).json()
    assert export["state"] == "prepared"
    # the pending refund has not touched the member's entitlement
    member_a = summary["customers"][0]
    entitlements = client.get(f"/api/v1/customers/{member_a['customer_id']}/entitlements", headers=auth("contract-operator")).json()
    assert [row["state"] for row in entitlements["items"]] == ["active"]


def test_seeded_company_pool_policy_uses_two_http_supervisors(seeded):
    _runtime, app, summary = seeded
    policy = TestClient(app).get("/api/v1/ownership/company-pool-policies/current", headers=auth("sales-supervisor"))
    assert policy.status_code == 200
    body = policy.json()
    business = summary["business"]
    assert body["id"] == business["pool_policy_id"]
    assert body["policy_version"] == business["pool_policy_version"]
    assert body["approval_status"] == "approved"
    assert body["proposed_by"] == business["pool_policy_proposed_by"]
    assert body["approved_by"] == business["pool_policy_approved_by"]
    assert body["proposed_by"] != body["approved_by"]


def test_live_application_and_customer_etags_authorize_m02_m03_writes(seeded):
    """Regression: M01 bumps application.version on kyc.decision_recorded/
    suitability.assessed/business_clearance.changed, and customer.version on
    application.company_decided(accept); M02's cached application snapshot and
    M03's cached signed application/customer version must follow, or a fresh
    GET ETag is rejected by the very write it is meant to authorize.

    member-b is seeded only up to "kyc_submitted" (see onboard_customer's
    stop_after="kyc"); this test drives it the rest of the way through the
    real API, always re-fetching the ETag immediately before each write.
    """
    runtime, app, summary = seeded
    member_b = summary["customers"][1]
    assert member_b["stage"] == "kyc_submitted"
    s = Seeder(client=TestClient(app), world=existing_world(runtime))
    customer = member_b["customer_id"]
    application = member_b["application_id"]
    signature_id = member_b["signature_id"]
    kyc_id = member_b["kyc_submission_id"]

    submission = s.call("kyc-reviewer", "GET", f"/kyc-submissions/{kyc_id}")
    s.call("kyc-reviewer", "POST", f"/kyc-submissions/{kyc_id}/decision", {
        "decision": "approve", "identity_verification_method": "manual_document_review",
        "verification_evidence_ids": submission.body["document_ids"], "reason_code": "evidence_confirmed",
        "next_review_due_at": iso(s.now + timedelta(days=365)),
    }, etag=submission.etag)

    # kyc.decision_recorded bumped application.version in M01; a stale M03
    # cache rejects this fresh-GET ETag unless the projection re-synced it.
    current = s.call("cms-operator", "GET", f"/applications/{application}")
    assessment = s.call("suitability-reviewer", "POST", f"/applications/{application}/suitability-assessments", {
        "kyc_submission_id": kyc_id, "questionnaire_version": "m03-suitability-questionnaire-v1",
        "rule_version": "m03-suitability-rule-v1", "service_codes": [SERVICE_CODE], "decision": "suitable",
        "answers": [{"question_id": "risk_tolerance", "answer_type": "choice", "choice_codes": ["medium"]},
                    {"question_id": "investment_experience_years", "answer_type": "number", "number_value": "5"}],
        "conditions": [], "reason_code": "rule_pass", "next_review_due_at": iso(s.now + timedelta(days=180)),
    }, etag=current.etag).body["id"]

    aml_consent = _consent(s, customer, "aml_declaration", "aml declaration")
    answers = s.asset("member-b aml answers", content="synthetic aml answers member-b", customer_id=customer,
                      classification="aml_restricted")
    identity = s.asset("member-b identity document", content="synthetic identity document member-b",
                       customer_id=customer, classification="customer_confidential")
    s.call("member-b", "POST", f"/applications/{application}/aml-declarations", {
        "form_version": "aml-decl-v1", "declaration_consent_id": aml_consent, "restricted_answer_asset_id": answers.asset_id,
        "restricted_document_ids": [identity.asset_id], "customer_signature_id": signature_id,
    })
    screening = s.call("aml-officer", "POST", "/aml/screenings", {
        "application_id": application, "customer_id": customer, "kyc_submission_id": kyc_id,
        "screening_policy_version": "policy-v1", "scope": ["sanctions", "pep"],
        "restricted_identity_asset_id": identity.asset_id, "reason_code": "application_intake",
    }).body["id"]
    s.world.tick()  # the dispatch worker hands the request to the screening provider
    result = s.asset(f"screening result {screening}", content=f"synthetic clear result {screening}", classification="aml_restricted")
    s.call("aml-adapter", "POST", "/webhooks/aml-screenings", {
        "event_id": str(uuid4()), "screening_id": screening, "provider_ref": "synthetic-watchlist:sanctions",
        "list_version": "list-2026.11", "screened_at": iso(s.now), "result": "clear",
        "restricted_result_asset_id": result.asset_id, "result_sha256": result.sha256,
    }, headers=s.webhook_headers("integration-adapter-001", epoch=True))
    clearance = latest_event(s.world, "business_clearance.changed", application_id=application)["payload"]["clearance_id"]

    # business_clearance.changed bumped application.version again; same stale-M02-cache risk.
    current = s.call("cms-operator", "GET", f"/applications/{application}")
    accepted = s.call("company-acceptor", "POST", f"/applications/{application}/company-acceptance", {
        "decision": "accept", "package_version_id": current.body["package_version_id"], "customer_signature_id": signature_id,
        "reason_code": "all_gates_passed", "kyc_submission_id": kyc_id, "suitability_assessment_id": assessment,
        "business_clearance_id": clearance, "intended_effective_at": iso(s.now),
        "payment_condition_version": "payment-terms-2026.11",
    }, etag=current.etag)
    assert accepted.body["contract_id"]
    assert s.call("cms-operator", "GET", f"/customers/{customer}").body["status"] == "active"

    # application.company_decided(accept) bumped customer.version in M01 (prospect/
    # applicant -> active); M03's cached customer version must follow or this
    # fresh-GET ETag is rejected by the due-diligence-refresh it is meant to authorize.
    current_customer = s.call("cms-operator", "GET", f"/customers/{customer}")
    refresh = s.call("kyc-reviewer", "POST", f"/customers/{customer}/due-diligence-refreshes", {
        "trigger": "scheduled", "reason_code": "periodic_review", "due_at": iso(s.now + timedelta(days=90)),
        "form_version": "m03-kyc-form-v1",
    }, etag=current_customer.etag)
    assert refresh.status == 201
