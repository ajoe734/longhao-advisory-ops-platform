"""UC04/13 contract and application entry points with synthetic providers."""
from dataclasses import replace
from datetime import timedelta
from functools import cache
from pathlib import Path
from uuid import uuid4

import pytest
import yaml
from jsonschema import Draft202012Validator, FormatChecker
from fastapi.testclient import TestClient

from longhao_platform import synthetic_seed
from longhao_platform.app import PlatformRuntime
from longhao_platform.contracts import PlatformConfig
from longhao_platform.synthetic_world import existing_world
from longhao_platform.http import create_app

from longhao_platform.synthetic_seed import _consent, iso, latest_event, TAX_CODE, TAX_MAPPING_VERSION
from modules.compliance.gate import CAPABILITIES, CUSTOMER_DISPLAY, SERVICE_ACTIVATION, MODEL_SIGNAL_SUBSCRIPTION
from qa.test_ux_v4_compliance import CompanyAuthorityFixture
from qa.test_ux_v4_matching import TwoTenantAuthenticator, auth, catalog, ready_profile

PLANS = "/subscriptions/plans"
APPLICATIONS = "/subscriptions/applications"


@pytest.fixture
def platform():
    authority = CompanyAuthorityFixture()
    runtime = PlatformRuntime.bootstrap(PlatformConfig(environment="test"), company_approvals=authority,
                                        authenticator=TwoTenantAuthenticator())
    with TestClient(create_app(runtime)) as client:
        demo = SubscriptionSeeder(client, existing_world(runtime))
        configuration = synthetic_seed.seed_configuration(demo)
        active = synthetic_seed.onboard_customer(demo, configuration, "member-a", "合成原契約會員", "+886900008601")
        yield demo, authority, configuration, active


def test_fixed_catalog_and_checkout_use_actual_m01(platform):
    demo, _, configuration, active = platform
    catalog = demo.call("member-a", "GET", PLANS).body["items"]
    assert len(catalog) == 3 and all(row["policy_status"] == "TBD" for row in catalog)
    standard = next(row for row in catalog if row["plan_id"] == "standard_member")
    assert standard["available"] and standard["fixed_price"]["amount"] == "36000.00"
    assert standard["shared_model_ref"] == "synthetic-shared-model"
    assert all(row["fixed_price"] is None and row["title"] is None for row in catalog if row is not standard)
    demo.call("member-a", "POST", APPLICATIONS, {"plan_id": "model_signal", "handoff_id": str(uuid4())}, expect=(409,))
    demo.call("sales", "POST", APPLICATIONS, {"plan_id": "standard_member"}, expect=(403,))
    demo.call("member-a", "POST", APPLICATIONS, {"plan_id": "standard_member", "quoted_price": "1"}, expect=(422,))
    demo.call("member-a", "POST", APPLICATIONS, {"plan_id": "standard_member", "investment_return": "100000"}, expect=(422,))

    request = {"plan_id": "standard_member", "preceding_contract_id": active["contract_id"]}
    initial = demo.call("member-a", "POST", APPLICATIONS, request, headers={"Idempotency-Key": "standard-checkout-replay"}).body
    path = f"{APPLICATIONS}/{initial['application_id']}"
    replay = demo.call("member-a", "POST", APPLICATIONS, request, headers={"Idempotency-Key": "standard-checkout-replay"}).body
    assert replay["application_id"] == initial["application_id"]
    assert demo.call("member-a", "GET", f"/applications/{initial['application_id']}").body["package_version_id"] == configuration["package_id"]
    assert initial["entitlement"]["state"] == "locked" and initial["legendflow"]["state"] == "pending"
    demo.call("sales", "GET", path, expect=(403,))

    other = synthetic_seed.onboard_customer(demo, configuration, "member-b", "合成無權會員", "+886900008602", stop_after="signed")
    demo.call("member-b", "GET", path, expect=(404,))
    assert other["customer_id"] != active["customer_id"]
    before = demo.call("contract-operator", "GET", f"/customers/{active['customer_id']}/entitlements").body["items"]
    demo.call("member-a", "POST", f"/applications/{initial['application_id']}/withdrawal",
              {"reason_code": "decline_subscription_upgrade"}, etag=f'"{initial["application_version"]}"')
    assert demo.call("member-a", "GET", path).body["state"] == "withdrawn"
    after = demo.call("contract-operator", "GET", f"/customers/{active['customer_id']}/entitlements").body["items"]
    assert after == before and all(row["state"] == "active" for row in after)


@cache
def response_schema(name):
    path = Path(__file__).resolve().parents[1] / "api/openapi.yaml"
    components = yaml.safe_load(path.read_text())["components"]
    return Draft202012Validator({"components": components, "$ref": "#/components/schemas/" + name},
                                format_checker=FormatChecker())


class SubscriptionSeeder(synthetic_seed.Seeder):
    """Ask M03 to assess both the original service and the candidate upgrade."""

    def call(self, persona, method, path, body=None, **kwargs):
        if method == "POST" and path.endswith("/suitability-assessments"):
            body = {**body, "service_codes": [synthetic_seed.SERVICE_CODE, MODEL_SIGNAL_SUBSCRIPTION]}
        response = super().call(persona, method, path, body, **kwargs)
        if path.startswith("/subscriptions/") and response.status < 300:
            response_schema("SubscriptionPlans" if path == PLANS else "SubscriptionProgress").validate(response.body)
        return response


def prepare_catalog(platform):
    s, authority, _, active = platform
    for capability in CAPABILITIES:
        authority.approve(capability, CUSTOMER_DISPLAY, SERVICE_ACTIVATION)
    assert all(plan["fixed_price"] for plan in s.call("member-a", "GET", PLANS).body["items"])
    document = s.asset("contract package MODEL-SIGNAL 2026.11", content="synthetic advisory contract terms 2026.11")
    package = s.call("contract-operator", "POST", "/contract-packages", {
        "package_code": "MODEL-SIGNAL", "version_label": "2026.11", "service_codes": [MODEL_SIGNAL_SUBSCRIPTION],
        "effective_from": iso(s.now - timedelta(days=1)), "acceptance_terms_version": "terms-2026.11",
        "documents": [{"asset_id": document.asset_id, "sha256": document.sha256, "media_type": "application/pdf",
                       "classification": "internal", "scan_status": "clean"}],
    })
    s.call("compliance-reviewer", "POST", f"/contract-packages/{package.body['id']}/approval",
           {"decision": "approve", "reason_code": "terms_reviewed"}, etag=package.etag)

    ready_profile(s.client, s.world, active, markets={"US"})
    listings, offers = catalog({"configuration": {"package_id": package.body["id"]}}, s.now)
    offers = tuple(replace(row, service_code=MODEL_SIGNAL_SUBSCRIPTION, amount="1200.00",
                           billing_interval="month", term_months=1) for row in offers)
    s.service("M03", "matching_inputs").set_catalog(listings, offers)
    s.world.tick()


def model_checkout(platform, refs):
    prepare_catalog(platform)
    s, _, _, active = platform
    path = "/member/portfolio-matching"
    view = s.call("member-a", "GET", path)
    assert view.body["state"] == "eligible", view.body
    choice = s.call("member-a", "POST", path + "/selection", {
        "action": "select", "portfolio_refs": refs,
    }, etag=view.etag).body
    body = {"plan_id": "model_signal", "preceding_contract_id": active["contract_id"], "handoff_id": choice["handoff_id"]}
    initial = s.call("member-a", "POST", APPLICATIONS, body).body
    assert initial["fixed_total"]["amount"] == f"{1200 * len(refs)}.00"
    assert s.call("member-a", "POST", APPLICATIONS, body).body == initial
    return initial


def sign(s, customer, initial):
    application = initial["application_id"]
    esign = _consent(s, customer, "electronic_signing", "electronic signing consent")
    current = s.call("cms-operator", "GET", f"/applications/{application}")
    session = s.call("member-a", "POST", f"/applications/{application}/customer-signature", {
        "package_version_id": initial["package_version_id"], "package_sha256": initial["package_sha256"],
        "electronic_signing_consent_id": esign, "return_route": "application_progress",
    }, etag=current.etag).body
    signed = s.asset(f"signed contract {application}", content=f"synthetic signed container {application}", customer_id=customer)
    verification = s.asset(f"signature verification {application}")
    s.call("signature-adapter", "POST", "/webhooks/customer-signatures", {
        "event_id": str(uuid4()), "provider_session_ref": session["provider_session_ref"], "application_id": application,
        "package_version_id": initial["package_version_id"], "document_sha256": initial["package_sha256"], "result": "signed",
        "signed_asset_id": signed.asset_id, "signed_file_sha256": signed.sha256, "provider_signed_at": iso(s.now),
        "verification_evidence_asset_id": verification.asset_id,
    }, headers=s.webhook_headers("m02-signature-provider", signature="valid"))
    signature_id = latest_event(s.world, "application.customer_signed", application_id=application)["payload"]["customer_signature_id"]
    return signature_id


def check_and_accept(s, customer, initial):
    application = initial["application_id"]
    signature_id = sign(s, customer, initial)
    member = "member-a"
    decision = {
        "decision": "accept", "package_version_id": initial["package_version_id"], "customer_signature_id": signature_id,
        "reason_code": "gates", "kyc_submission_id": str(uuid4()), "suitability_assessment_id": str(uuid4()),
        "business_clearance_id": str(uuid4()), "intended_effective_at": iso(s.now),
        "payment_condition_version": "payment-terms-2026.11",
    }

    def decide(*expected):
        current = s.call("cms-operator", "GET", f"/applications/{application}")
        return s.call("company-acceptor", "POST", f"/applications/{application}/company-acceptance",
                      decision, etag=current.etag, expect=expected).body

    assert decide(422)["code"] == "gate_not_satisfied"
    # KYC by the customer, decided by the KYC reviewer; suitability by the reviewer
    current = s.call("cms-operator", "GET", f"/applications/{application}")
    submission = s.call(member, "POST", f"/applications/{application}/kyc-submissions",
                        {"form_version": "m03-kyc-form-v1", "customer_signature_id": signature_id}, etag=current.etag)
    kyc_id = submission.body["id"]
    identity = s.asset(f"{member} identity document", content=f"synthetic identity document {member}",
                       customer_id=customer, classification="customer_confidential")
    upload = s.call(member, "POST", f"/kyc-submissions/{kyc_id}/document-uploads", {
        "document_type": "identity_front", "filename_extension": "png", "media_type": "image/png",
        "size_bytes": 20480, "sha256": identity.sha256,
    }, etag=submission.etag)
    document_id = upload.body["asset_id"]
    s.world.tick()  # the document scan worker marks the upload clean
    declaration = _consent(s, customer, "suitability_declaration", "kyc declaration")
    submitted = s.call(member, "POST", f"/kyc-submissions/{kyc_id}/submit", {
        "form_version": "m03-kyc-form-v1", "document_ids": [document_id], "declaration_consent_id": declaration,
        "answers": [{"question_id": "occupation", "answer_type": "text", "text_value": "工程師"},
                    {"question_id": "identity_basis", "answer_type": "choice", "choice_codes": ["national_id"]}],
    }, etag=upload.etag)
    s.call("kyc-reviewer", "POST", f"/kyc-submissions/{kyc_id}/decision", {
        "decision": "approve", "identity_verification_method": "manual_document_review",
        "verification_evidence_ids": [document_id], "reason_code": "evidence_confirmed",
        "next_review_due_at": iso(s.now + timedelta(days=365)),
    }, etag=submitted.etag)
    current = s.call("cms-operator", "GET", f"/applications/{application}")
    decision["kyc_submission_id"] = kyc_id
    assert decide(422)["code"] == "gate_not_satisfied"
    assessment = s.call("suitability-reviewer", "POST", f"/applications/{application}/suitability-assessments", {
        "kyc_submission_id": kyc_id, "questionnaire_version": "m03-suitability-questionnaire-v1",
        "rule_version": "m03-suitability-rule-v1", "service_codes": [MODEL_SIGNAL_SUBSCRIPTION], "decision": "suitable",
        "answers": [{"question_id": "risk_tolerance", "answer_type": "choice", "choice_codes": ["medium"]},
                    {"question_id": "investment_experience_years", "answer_type": "number", "number_value": "5"}],
        "conditions": [], "reason_code": "rule_pass", "next_review_due_at": iso(s.now + timedelta(days=180)),
    }, etag=current.etag).body["id"]
    decision["suitability_assessment_id"] = assessment
    ready_profile(s.client, s.world, {"customer_id": customer, "suitability_assessment_id": assessment})
    assert decide(422)["code"] == "gate_not_satisfied"

    # AML: customer declaration, officer screening, provider callback
    aml_consent = _consent(s, customer, "aml_declaration", "aml declaration")
    answers = s.asset(f"{member} aml answers", content=f"synthetic aml answers {member}", customer_id=customer,
                      classification="aml_restricted")
    s.call(member, "POST", f"/applications/{application}/aml-declarations", {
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

    decision["business_clearance_id"] = clearance
    # Explicit negative decisions with all three references present.
    directory = s.service("M02", "gates")
    service = s.service("M02", "service")
    for field, value, source, setter in (
        ("decision", "rejected", service.kyc, directory.set_kyc),
        ("state", "not_suitable", service.suitability, directory.set_suitability),
        ("decision", "denied", service.clearance, directory.set_clearance),
    ):
        row = source.current(s.world.tenant_id, application)
        setter(s.world.tenant_id, application, replace(row, **{field: value}))
        assert decide(422)["code"] == "gate_not_satisfied"
        setter(s.world.tenant_id, application, row)

    inputs = s.service("M03", "matching_inputs")
    current = inputs.read(s.world.tenant_id, customer)
    inputs.set_catalog((), ())
    assert decide(409)["code"] == "subscription_terms_unavailable"
    inputs.set_catalog(current.listings, current.offers)
    return decide(200)["contract_id"]


def pay(s, customer, contract_id, application, total):
    services = s.call("contract-operator", "GET", f"/contracts/{contract_id}").body["services"]
    invoice_body = s.call("finance-operator", "POST", "/finance/invoices", {
        "customer_id": customer, "contract_id": contract_id, "invoice_date": s.now.date().isoformat(),
        "due_date": (s.now + timedelta(days=14)).date().isoformat(), "invoice_type": "service",
        "lines": [{"contract_service_id": service_row["contract_service_id"], "service_code": service_row["service_code"],
                   "service_period_start": service_row["service_period_start"][:10],
                   "service_period_end": service_row["service_period_end"][:10], "quantity": 1,
                   "untaxed_service_amount": {"amount": "1142.86", "currency": "TWD"},
                   "tax_amount": {"amount": "57.14", "currency": "TWD"}, "tax_code": TAX_CODE,
                   "tax_mapping_version": TAX_MAPPING_VERSION} for service_row in services],
    }).body
    invoice = invoice_body["id"]
    intent = s.call("finance-operator", "POST", "/finance/payment-intents", {
        "application_id": application, "invoice_id": invoice, "amount": {"amount": total, "currency": "TWD"},
        "method": "card", "return_route": "application_progress",
    }).body["id"]
    receipt = s.asset(f"payment receipt {intent}", content=f"synthetic card payment receipt {intent}")
    notification = {
        "event_id": str(uuid4()), "provider_transaction_ref": f"ptx-{intent[:8]}", "payment_intent_id": intent,
        "status": "paid", "amount": {"amount": total, "currency": "TWD"}, "provider_occurred_at": iso(s.now),
        "evidence_asset_id": receipt.asset_id,
    }
    for _ in range(2):
        s.call("payment-adapter", "POST", "/webhooks/payments", notification, headers=s.webhook_headers("payment-provider-01"))
        s.world.tick()


@pytest.mark.parametrize("delayed", [False, True])
def test_model_signal_payment_and_receipt(platform, delayed):
    s, _, _, active = platform
    refs = ["model-a", "model-b"]
    initial = model_checkout(platform, refs)
    application = initial["application_id"]
    path = f"{APPLICATIONS}/{application}"
    customer = active["customer_id"]
    contract = check_and_accept(s, customer, initial)
    s.world.tick()
    pending = s.call("member-a", "GET", path).body
    assert pending["company_acceptance"] == "accepted" and pending["customer_signature"]["state"] == "verified"
    assert set(pending["checks"].values()) == {"passed"}
    assert pending["payment"]["state"] == "pending" and not pending["entitlement"]["active_ids"]
    def active_model_ids():
        items = s.call("contract-operator", "GET", f"/customers/{customer}/entitlements").body["items"]
        return sorted(row["id"] for row in items if row["contract_id"] == contract and row["state"] == "active")

    assert active_model_ids() == []
    provider = s.service("M02", "legendflow_subscriptions")
    assert not provider.submissions
    if delayed:
        provider.mode = "unknown"
    pay(s, customer, contract, application, "2400.00")
    if delayed:
        unknown = s.call("member-a", "GET", path).body
        assert unknown["legendflow"] == {"state": "unknown", "receipt": None}
        assert len(provider.submissions) == 1
        provider.acknowledge(s.world.tenant_id, application, tuple(unknown["entitlement"]["active_ids"]), tuple(refs))
        s.world.tick()
    result = s.call("member-a", "GET", path).body
    assert result["payment"]["state"] == "confirmed" and result["contract_state"] == "effective"
    assert len(result["entitlement"]["active_ids"]) == 2
    assert active_model_ids() == result["entitlement"]["active_ids"]
    assert result["legendflow"]["receipt"]["portfolio_refs"] == refs
    assert len(provider.submissions) == 1
    assert s.service("M03", "matching_inputs").subscribed_portfolios(
        s.world.tenant_id, initial["handoff_id"]) == frozenset(refs)
    platform[1].rows.clear()
    hidden = s.call("member-a", "GET", path).body
    assert hidden["portfolios"] == [] and hidden["legendflow"]["receipt"]["portfolio_refs"] == []
    assert hidden["entitlement"]["active_ids"] == []


def test_reject_upgrade(platform):
    s, _, _, active = platform
    initial = model_checkout(platform, ["model-b"])
    customer = active["customer_id"]
    path = f"/customers/{customer}/entitlements"
    before = s.call("contract-operator", "GET", path).body["items"]
    signature = sign(s, customer, initial)
    application = initial["application_id"]
    current = s.call("cms-operator", "GET", f"/applications/{application}")
    s.call("company-acceptor", "POST", f"/applications/{application}/company-acceptance", {
        "decision": "reject", "package_version_id": initial["package_version_id"], "customer_signature_id": signature,
        "reason_code": "upgrade_rejected",
    }, etag=current.etag)
    s.world.tick()
    assert s.call("member-a", "GET", f"{APPLICATIONS}/{application}").body["company_acceptance"] == "rejected"
    assert s.call("contract-operator", "GET", path).body["items"] == before


def test_disabled_and_other_tenant(platform):
    s, *_ = platform
    for prefix, status in (("qa-disabled ", 403), ("qa-other-tenant ", 404)):
        response = s.client.get("/api/v1" + PLANS, headers=auth("member-a", prefix))
        assert response.status_code == status
