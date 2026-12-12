"""UC-17 through the real M01–M04/M14 HTTP routes with synthetic providers."""
import json
from dataclasses import replace
from pathlib import Path
from uuid import uuid4

import pytest
import yaml
from fastapi.testclient import TestClient
from jsonschema import Draft202012Validator, FormatChecker

from longhao_platform.app import PlatformRuntime, SyntheticAuthenticator
from longhao_platform.contracts import PlatformConfig
from longhao_platform.http import create_app
from longhao_platform.synthetic_identities import PERSONAS_BY_KEY
from longhao_platform.synthetic_seed import Seeder, iso, onboard_customer, seed_configuration
from longhao_platform.synthetic_world import existing_world, latest_event
from modules.aml_cft.domain import ActorContext

ROOT = Path(__file__).resolve().parents[1]


class TwoTenantAuthenticator(SyntheticAuthenticator):
    other_tenant = uuid4()

    def authenticate(self, request):
        marker = request.headers.get("authorization", "")
        if marker.startswith("qa-other-tenant "):
            request = replace(request, headers={**request.headers, "authorization": marker.removeprefix("qa-other-tenant ")})
            return replace(super().authenticate(request), tenant_id=self.other_tenant)
        return super().authenticate(request)


def auth(persona, *, other_tenant=False):
    authorization = PERSONAS_BY_KEY[persona].authorization
    return {"Authorization": f"qa-other-tenant {authorization}" if other_tenant else authorization}


@pytest.fixture
def scenario():
    runtime = PlatformRuntime.bootstrap(PlatformConfig(environment="test"), authenticator=TwoTenantAuthenticator())
    with TestClient(create_app(runtime)) as client:
        ready = client.get("/health/ready").json()
        assert ready["status"] == "ready" and ready["loaded_modules"] == 14
        s = Seeder(client, existing_world(runtime))
        yield s, seed_configuration(s)


@pytest.fixture(scope="module")
def response_validator():
    spec = yaml.safe_load((ROOT / "api/openapi.yaml").read_text())
    return Draft202012Validator(spec, format_checker=FormatChecker())


def validate_response(validator, schema, data):
    validator.evolve(schema={"$ref": f"#/components/schemas/{schema}"}).validate(data)


def post_callback(s, screening_id, result):
    asset = s.asset(f"restricted-result-{uuid4()}", content=f"synthetic-restricted-{result}", classification="aml_restricted")
    receipt = s.call("aml-adapter", "POST", "/webhooks/aml-screenings", {
        "event_id": str(uuid4()), "screening_id": screening_id, "provider_ref": "synthetic-watchlist",
        "list_version": "synthetic-list-v17", "screened_at": iso(s.now), "result": result,
        "restricted_result_asset_id": asset.asset_id, "result_sha256": asset.sha256,
    }, headers=s.webhook_headers("synthetic-aml-adapter", epoch=True))
    assert receipt.body["status"] == "accepted"
    return asset


def check_status(s, persona, application_id):
    page = s.call(persona, "GET", f"/aml/check-statuses?application_id={application_id}").body
    assert set(page) == {"items", "next_cursor", "allowed_actions"}
    assert len(page["items"]) == 1
    assert set(page["items"][0]) == {"application_id", "status"}
    return page["items"][0]["status"]


def case_action(s, case_id, etag, action, asset, *, expect=(200,)):
    return s.call("aml-officer", "POST", f"/aml/cases/{case_id}/actions", {
        "action": action, "reason_code": f"synthetic_{action}", "restricted_note_asset_id": asset,
    }, etag=etag, expect=expect)


def decision(s, case_id, etag, action, asset, *, persona="aml-supervisor", expect=(200,)):
    return s.call(persona, "POST", f"/aml/cases/{case_id}/decision", {
        "decision": action, "risk_level": "standard", "reason_code": f"synthetic_{action}",
        "restricted_evidence_ids": [asset],
    }, etag=etag, expect=expect)


def test_clean_then_match_return_and_clear_through_role_handoff(scenario, response_validator):
    s, config = scenario
    normal = onboard_customer(s, config, "member-a", "合成正常甲", "+886900000101")
    review = onboard_customer(s, config, "member-b", "合成調查乙", "+886900000102", stop_after="screening")
    repo = s.world.modules["M04"].repository
    stored = repo.snapshot()
    clean = stored.screenings[(s.world.tenant_id, normal["screening_id"])]
    assert clean.state == "clear" and clean.list_version and clean.result_asset_id and clean.policy_version
    assert any(row.action == "m04.receive_aml_screening" and row.aggregate_id == clean.id for row in stored.audit_events)
    assert s.call("aml-officer", "GET", "/aml/cases").body["items"] == []
    assert check_status(s, "sales", normal["application_id"]) == "approved"
    assert check_status(s, "sales", review["application_id"]) == "pending"

    hit = post_callback(s, review["screening_id"], "possible_match")
    queue = s.call("aml-officer", "GET", f"/aml/cases?reference={review['application_id']}").body
    assert len(queue["items"]) == 1
    case_id = queue["items"][0]["id"]
    path = f"/aml/cases/{case_id}"
    opened = s.call("aml-officer", "GET", path)
    validate_response(response_validator, "AmlCase", opened.body)
    assert opened.body["policy_status"] == "TBD"
    assert opened.body["screenings"][0]["result_asset_id"] == hit.asset_id
    assert opened.body["screenings"][0]["result"] == "possible_match"
    assert opened.body["screenings"][0]["list_version"] == "synthetic-list-v17"
    assert opened.body["evidence_previews"] == [{"asset_id": hit.asset_id, "text": hit.content}]

    for persona in ("sales", "service-agent", "analyst", "platform-admin", "compliance-supervisor"):
        page = s.call(persona, "GET", "/aml/check-statuses").body
        validate_response(response_validator, "AmlCheckStatusList", page)
        assert {row["status"] for row in page["items"]} == {"approved", "pending"}
        assert check_status(s, persona, review["application_id"]) == "pending"
        for route in ("/aml/cases", f"/aml/cases?reference={hit.asset_id}", path, f"/aml/cases/{uuid4()}"):
            denied = s.call(persona, "GET", route, expect=(403,))
            assert denied.body["code"] == "forbidden"
            assert hit.asset_id not in str(denied.body) and hit.content not in str(denied.body)
    assert s.call("worker", "GET", "/aml/check-statuses", expect=(403,)).body["code"] == "forbidden"

    # The synthetic admin also has an auditor role. A time-boxed audit grant must
    # not turn the ordinary admin identity into an AML reader.
    service = s.service("M04", "service")
    service.grant_case_read(
        ActorContext(s.world.tenant_id, s.actor("aml-supervisor"), frozenset({"aml_supervisor"})),
        case_id, s.actor("platform-admin"), reason_code="synthetic_negative_grant", expires_at=s.now.replace(year=s.now.year + 1),
    )
    s.call("platform-admin", "GET", path, expect=(403,))
    diagnostics = s.client.get("/internal/platform/world", headers=auth("platform-admin")).json()
    assert hit.asset_id not in str(diagnostics)
    assert "aml.case_changed" not in str(diagnostics)
    unauthorized_asset = s.client.post(
        "/internal/platform/world/assets", headers=auth("platform-admin"), json={"classification": "aml_restricted"},
    )
    assert unauthorized_asset.status_code == 403
    officer_asset = s.client.post(
        "/internal/platform/world/assets", headers=auth("aml-officer"),
        json={"classification": "aml_restricted", "label": "synthetic investigation proof"},
    )
    assert officer_asset.status_code == 201
    note = officer_asset.json()["asset_id"]

    other = auth("aml-supervisor", other_tenant=True)
    assert s.client.get(f"/api/v1{path}", headers=other).status_code == 404
    assert s.client.get("/api/v1/aml/cases", headers=other).json()["items"] == []
    assert s.client.get(f"/api/v1/aml/check-statuses?application_id={review['application_id']}", headers=other).json()["items"] == []
    assert s.client.post(
        "/internal/platform/world/assets", headers=other, json={"classification": "aml_restricted"},
    ).status_code == 403

    edd = case_action(s, case_id, opened.etag, "request_edd", note)
    assert edd.body["state"] == "under_review"
    escalated = case_action(s, case_id, edd.etag, "escalate", note)
    assert escalated.body["state"] == "escalated"
    decision(s, case_id, escalated.etag, "approve", note, persona="aml-officer", expect=(403,))
    decision(s, case_id, opened.etag, "approve", note, expect=(412,))
    returned = decision(s, case_id, escalated.etag, "request_information", note)
    assert returned.body["decision"] == "pending"
    pending = s.call("aml-officer", "GET", path)
    assert pending.body["next_review_due_at"]
    investigated = case_action(s, case_id, pending.etag, "record_investigation", note)
    ready = case_action(s, case_id, investigated.etag, "escalate", note)
    cleared = decision(s, case_id, ready.etag, "approve", note)
    assert cleared.body["decision"] == "approved"
    closed = s.call("aml-supervisor", "GET", path).body
    assert closed["state"] == "cleared"
    assert closed["next_review_due_at"] is None
    assert [row["action"] for row in closed["actions"]] == [
        "request_edd", "escalate", "decision_request_information", "record_investigation", "escalate", "decision_approve",
    ]
    for persona in ("sales", "platform-admin"):
        assert check_status(s, persona, review["application_id"]) == "approved"
    clearance = latest_event(s.world, "business_clearance.changed", application_id=review["application_id"])
    assert set(clearance["payload"]) == {"clearance_id", "application_id", "decision", "expires_at"}
    assert not s.world.failures


@pytest.mark.parametrize("trigger", ["identity_conflict", "edd_required"])
def test_explicit_screening_exceptions_start_restricted_review(scenario, trigger):
    s, config = scenario
    entry = onboard_customer(s, config, "member-a", "合成例外甲", "+886900000101", stop_after="screening")
    evidence = post_callback(s, entry["screening_id"], trigger)
    case = s.call("aml-officer", "GET", "/aml/cases").body["items"][0]
    detail = s.call("aml-supervisor", "GET", f"/aml/cases/{case['id']}").body
    assert detail["screenings"][0]["result"] == trigger
    assert detail["screenings"][0]["result_asset_id"] == evidence.asset_id
    assert check_status(s, "platform-admin", entry["application_id"]) == "pending"


def test_finance_referral_uses_only_confirmed_original_transaction(scenario, response_validator):
    s, config = scenario
    entry = onboard_customer(s, config, "member-a", "合成交易甲", "+886900000101")
    payment = entry["payment_id"]
    application = entry["application_id"]
    assert check_status(s, "finance-operator", application) == "approved"

    body = {"original_payment_id": payment}
    endpoint = "/aml/payment-referrals"
    s.call("sales", "POST", endpoint, body, expect=(403,))
    s.call("platform-admin", "POST", endpoint, body, expect=(403,))
    s.call("finance-operator", "POST", endpoint, {"original_payment_id": str(uuid4())}, expect=(404,))
    pending_payment = s.call("finance-operator", "POST", "/finance/payment-intents", {
        "application_id": application, "amount": {"amount": "100.00", "currency": "TWD"},
        "method": "card", "return_route": "application_progress",
    }).body["id"]
    s.call("finance-operator", "POST", endpoint, {"original_payment_id": pending_payment}, expect=(404,))
    s.call("finance-operator", "POST", endpoint, {**body, "customer_id": str(uuid4())}, expect=(422,))

    cross_tenant = s.client.post(f"/api/v1{endpoint}", json=body, headers={
        **auth("finance-operator", other_tenant=True), "Idempotency-Key": "ux4-aml-cross-tenant",
    })
    assert cross_tenant.status_code == 404
    key = {"Idempotency-Key": "ux4-aml-finance-referral"}
    receipt = s.call("finance-operator", "POST", endpoint, body, headers=key)
    assert receipt.body == {"status": "received"} and receipt.etag == ""
    validate_response(response_validator, "AmlPaymentReferralReceipt", receipt.body)
    replay = s.client.post(f"/api/v1{endpoint}", json=body, headers={**auth("finance-operator"), **key})
    assert replay.headers["Idempotency-Replayed"] == "true"
    assert s.call("finance-checker", "POST", endpoint, body).body == receipt.body
    assert check_status(s, "finance-operator", application) == "pending"

    cases = s.call("aml-officer", "GET", f"/aml/cases?reference={payment}").body["items"]
    assert len(cases) == 1
    case_id = cases[0]["id"]
    assert cases[0]["screening_ids"] == []
    path = f"/aml/cases/{case_id}"
    detail = s.call("aml-officer", "GET", path)
    validate_response(response_validator, "AmlCase", detail.body)
    assert detail.body["application_id"] == application
    assert detail.body["customer_id"] == entry["customer_id"]
    assert detail.body["policy_status"] == "TBD"
    assert detail.body["third_party_payments"] == [
        {"original_payment_id": payment, "policy_version": "synthetic-payment-referral-v1"},
    ]
    s.call("finance-operator", "GET", path, expect=(403,))
    aml_events = [event for event in s.world.events if event["event_type"] == "aml.case_changed"]
    assert len(aml_events) == 1
    assert aml_events[0]["payload"] == {"case_id": case_id, "restricted_record_version": 1}
    assert aml_events[0]["classification"] == "aml_restricted"
    Draft202012Validator(
        json.loads((ROOT / "events/schemas/aml.case_changed.v1.schema.json").read_text()),
        format_checker=FormatChecker(),
    ).validate(aml_events[0])

    note = s.asset("synthetic payment investigation", classification="aml_restricted").asset_id
    investigation = case_action(s, case_id, detail.etag, "record_investigation", note)
    decision(s, case_id, investigation.etag, "deny", note)
    assert check_status(s, "finance-operator", application) == "denied"
    assert s.call("finance-operator", "POST", endpoint, body).body == receipt.body
    assert check_status(s, "finance-operator", application) == "denied"
    assert not s.world.failures
