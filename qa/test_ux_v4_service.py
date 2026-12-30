"""UC-14 through the published M01/M02/M08/M13 HTTP routes with fake providers."""
from contextlib import contextmanager
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import hmac
import json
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
from longhao_platform.synthetic_seed import KNOWLEDGE_VERSION, Seeder, _consent, iso, onboard_customer, publish_research, seed_configuration, service_case
from longhao_platform.synthetic_world import existing_world
from modules.service_cases.fulfillment import COMPLAINT, INVESTMENT, QualifiedHandler

ROOT = Path(__file__).resolve().parents[1]
OTHER_TENANT = uuid4()
AGENT = "service-agent"
SUPERVISOR = "service-supervisor"
ANALYST = "analyst-signer"
REVIEWER = "compliance-reviewer"
MEMBER = "member-a"


class TwoTenantAuthenticator(SyntheticAuthenticator):
    def authenticate(self, request):
        authorization = request.headers.get("authorization", "")
        if authorization.startswith("qa-other-tenant "):
            request = replace(request, headers={
                **request.headers, "authorization": authorization.removeprefix("qa-other-tenant "),
            })
            return replace(super().authenticate(request), tenant_id=OTHER_TENANT)
        return super().authenticate(request)


def auth(persona, *, other_tenant=False):
    marker = PERSONAS_BY_KEY[persona].authorization
    return {"Authorization": f"qa-other-tenant {marker}" if other_tenant else marker}


@contextmanager
def service_seeder():
    runtime = PlatformRuntime.bootstrap(PlatformConfig(environment="test"), authenticator=TwoTenantAuthenticator())
    with TestClient(create_app(runtime)) as client:
        ready = client.get("/health/ready")
        assert ready.status_code == 200 and ready.json()["loaded_modules"] == 14
        yield Seeder(client, existing_world(runtime))


@pytest.fixture
def seeder():
    with service_seeder() as s:
        yield s


@pytest.fixture
def scenario():
    with service_seeder() as s:
        profile = onboard_customer(s, seed_configuration(s), MEMBER, "合成標準會員甲", "+886900000101")
        yield s, profile


@pytest.fixture(scope="module")
def schemas():
    return yaml.safe_load((ROOT / "api/openapi.yaml").read_text())["components"]


def validate(schemas, name, body):
    Draft202012Validator({"$ref": f"#/components/schemas/{name}", "components": schemas}, format_checker=FormatChecker()).validate(body)


def open_case(s, customer_id, category, *, persona=AGENT, **context):
    return s.call(persona, "POST", "/service-cases", {
        "customer_id": customer_id, "intake_channel": "web", "category": category,
        "subject": "合成客服受理", "description": "合成客服來源摘要", "priority": "normal", **context,
    })


def detail(s, case, persona=AGENT):
    return s.call(persona, "GET", f"/service-cases/{case}")


def handoff(s, case, version, queue, evidence, *, target=None, **kwargs):
    return s.call(AGENT, "POST", f"/service-cases/{case}/escalations", {
        "target_queue": queue, "reason_code": "synthetic_route", "due_at": iso(s.now + timedelta(days=1)),
        "minimum_necessary_context_asset_id": evidence,
        **({"target_actor_id": target} if target else {}),
    }, etag=version, **kwargs)


def attended_activity(s, profile, publication_id, consent_id):
    customer = profile["customer_id"]
    activity = s.call(AGENT, "POST", "/service-activities", {
        "title": "合成會員說明會", "scheduled_at": iso(datetime.now(timezone.utc)), "publication_id": publication_id,
        "budget": {"amount": "3000", "currency": "TWD"},
        "participants": [{"customer_id": customer, "contract_id": profile["contract_id"]}],
    })
    activity_id = activity.body["id"]
    s.call(AGENT, "POST", f"/service-activities/{activity_id}/attendance", {
        "customer_id": customer, "attendance": "attended", "follow_up": "granted",
        "contact_consent_id": consent_id, "evidence_asset_id": s.asset("合成簽到").asset_id, "reason": "現場簽到及書面意願",
    }, etag=activity.etag)
    return activity_id


def test_dual_queue_keeps_contract_and_contact_consent_bound(seeder, schemas, monkeypatch):
    from longhao_platform import synthetic_seed
    from modules.crm.synthetic_sources import OFFERS

    s = seeder
    offer = OFFERS["standard"]
    monkeypatch.setattr(synthetic_seed, "SERVICE_CODE", offer.service_code)
    profile = onboard_customer(s, seed_configuration(s), MEMBER, "合成標準會員甲", "+886900000101",
                               annual_fee=offer.amount)
    customer, contract = profile["customer_id"], profile["contract_id"]
    billing = open_case(s, customer, "billing", contract_id=contract)
    contractual = open_case(s, customer, "contract", service_origin="contract_service", contract_id=contract)
    question = open_case(s, customer, "research_question", persona=MEMBER)
    consent_id = _consent(s, customer, "marketing", "synthetic event follow-up consent")
    activity_id = attended_activity(s, profile, publish_research(s)["publication_id"], consent_id)
    event_case = open_case(s, customer, "other", service_origin="consented_event_followup",
                           contact_consent_id=consent_id, activity_id=activity_id)

    # Read both pages at the same time as the S06 delivery.
    inputs = s.service("M10", "service").source_inputs
    signal, = inputs.signals(s.world.tenant_id, "S06")
    assert signal.customer_id == customer and signal.current_contract_id == contract
    monkeypatch.setattr(s.service("M13", "service"), "_clock", lambda: signal.occurred_at)
    receipt = inputs.receive_annual_review_due(s.world.tenant_id, signal, signal.occurred_at, str(uuid4()))
    assert signal.obligation.contract_service_id == profile["contract_service_id"]
    assert receipt["obligation_id"] == signal.obligation.obligation_id
    assert receipt["cycle_id"] == signal.obligation.cycle_id

    page = s.call(AGENT, "GET", "/service-cases?queue=advisory&limit=2").body
    validate(schemas, "ServiceCasePage", page)
    assert page["total_estimate"] == 4
    second = s.call(AGENT, "GET", f"/service-cases?queue=advisory&limit=2&as_of={page['as_of']}&cursor={page['next_cursor']}").body
    assert {row["id"] for row in page["items"] + second["items"]} == {
        receipt["case_id"], contractual.body["id"], question.body["id"], event_case.body["id"],
    }
    assert all(row["work_queue"] == "advisory" for row in page["items"])
    assert question.body["service_origin"] == "professional_request"
    assert [row["id"] for row in s.call(AGENT, "GET", "/service-cases?queue=support").body["items"]] == [billing.body["id"]]
    assert s.client.get("/api/v1/service-cases?queue=advisory", headers=auth(AGENT, other_tenant=True)).json()["items"] == []

    s.call(AGENT, "POST", "/service-cases", {
        "customer_id": customer, "contract_id": str(uuid4()), "intake_channel": "web", "category": "contract",
        "service_origin": "contract_service", "subject": "合成無效契約", "description": "測試拒絕", "priority": "normal",
    }, expect=(409,))
    revoke = s.asset("synthetic event follow-up withdrawal", customer_id=customer, classification="customer_confidential")
    owner = s.call("cms-operator", "GET", f"/customers/{customer}")
    s.call(MEMBER, "POST", f"/customers/{customer}/consents", {
        "purpose": "marketing", "granted": False, "document_version": "synthetic-withdrawal-v1",
        "document_sha256": revoke.sha256, "evidence_asset_id": revoke.asset_id,
    }, etag=owner.etag)
    s.call(AGENT, "POST", "/service-cases", {
        "customer_id": customer, "intake_channel": "web", "category": "other", "service_origin": "consented_event_followup",
        "contact_consent_id": consent_id, "activity_id": activity_id,
        "subject": "合成已撤回同意", "description": "測試拒絕", "priority": "normal",
    }, expect=(409,))
    assert not s.world.failures


def test_qualified_analyst_and_published_standard_member_fulfillment(scenario, schemas):
    s, profile = scenario
    publication = publish_research(s)
    assert publication["stage"] == "published"
    publication_id = publication["publication_id"]
    opened = open_case(s, profile["customer_id"], "research_question",
                       service_origin="contract_service", contract_id=profile["contract_id"], publication_id=publication_id)
    case = opened.body["id"]
    source = s.asset("synthetic research explanation context").asset_id
    qualifications = s.service("M13", "service_qualifications")
    qualifications.register(s.world.tenant_id, QualifiedHandler(
        s.actor("analyst-2"), "合成過期資格", INVESTMENT, "expired-synthetic", datetime.now(timezone.utc) - timedelta(days=1),
    ))
    for actor in ("analyst", "analyst-2"):
        handoff(s, case, opened.etag, "analyst", source, target=s.actor(actor), expect=(403,))
    handoff(s, case, opened.etag, "technical", source, expect=(422,))
    assigned = handoff(s, case, opened.etag, "analyst", source, target=s.actor(ANALYST))
    assert assigned.body["assignee_id"] == s.actor(ANALYST)
    assert assigned.body["first_response_due_at"] == opened.body["first_response_due_at"]
    assert assigned.body["id"] == case
    assert detail(s, case, ANALYST).body["handoff_context_asset_id"] == source
    s.call("analyst-2", "GET", f"/service-cases/{case}", expect=(404,))
    assert s.call("analyst-2", "GET", "/service-cases?queue=advisory").body["items"] == []

    marker = "合成內部筆記不可跨角色"
    s.call(AGENT, "POST", f"/service-cases/{case}/interactions", {
        "channel": "web", "direction": "internal", "occurred_at": iso(s.now), "content_asset_id": source, "summary": marker,
    }, etag=assigned.etag)
    assert marker in str(s.call(AGENT, "GET", f"/service-cases/{case}/interactions").body)
    for persona in (MEMBER, ANALYST):
        timeline = s.call(persona, "GET", f"/service-cases/{case}/interactions").body
        assert timeline["items"] == []
        validate(schemas, "CaseInteractionTimelinePage", timeline)

    staff_view = detail(s, case, ANALYST)
    assert "record_service_fulfillment" in staff_view.body["allowed_actions"]
    reference = f"/service-cases/{case}/fulfillments"
    body = {"occurred_at": iso(datetime.now(timezone.utc)), "minutes_spent": 35, "outcome": "research_explained",
            "outcome_summary": "以已發布研究說明風險與方法，會員已確認理解。", "publication_id": publication_id}
    s.call(AGENT, "POST", reference, body, etag=staff_view.etag, expect=(403,))
    s.call(ANALYST, "POST", reference, {**body, "publication_id": str(uuid4())}, etag=staff_view.etag, expect=(422,))
    s.call(ANALYST, "POST", reference, {**body, "contract_service_id": str(uuid4())}, etag=staff_view.etag, expect=(409,))
    s.call(ANALYST, "POST", reference, {**body, "minutes_spent": True}, etag=staff_view.etag, expect=(422,))
    key = {"Idempotency-Key": "ux4-service-actual-work-001"}
    logged = s.call(ANALYST, "POST", reference, body, etag=staff_view.etag, headers=key)
    validate(schemas, "ServiceFulfillment", logged.body)
    replay = s.client.post(f"/api/v1{reference}", json=body, headers={**auth(ANALYST), **key, "If-Match": staff_view.etag})
    assert replay.headers["Idempotency-Replayed"] == "true" and replay.json() == logged.body
    page = s.call(AGENT, "GET", reference).body
    validate(schemas, "ServiceFulfillmentPage", page)
    assert page["items"] == [{**logged.body, "allowed_actions": []}]
    assert logged.body["contract_service_id"] == profile["contract_service_id"]
    assert logged.body["report_version_id"] == publication["report_version_id"]
    assert logged.body["minutes_spent"] == 35 and logged.body["performed_by"] == s.actor(ANALYST)
    s.call(MEMBER, "GET", reference, expect=(403,))
    assert s.client.get(f"/api/v1{reference}", headers=auth(ANALYST, other_tenant=True)).status_code == 404
    events = [row for row in s.world.events if row["event_type"] == "support.service_fulfilled"]
    assert len(events) == 1 and events[0]["payload"]["minutes_spent"] == 35
    assert "outcome_summary" not in events[0]["payload"]
    assert not s.world.failures


def test_complaint_opener_cannot_assign_self_or_close_before_independent_review(scenario):
    s, profile = scenario
    case = open_case(s, profile["customer_id"], "complaint")
    case_id = case.body["id"]
    evidence = s.asset("synthetic independent review evidence").asset_id
    qualifications = s.service("M13", "service_qualifications")
    qualifications.register(s.world.tenant_id, QualifiedHandler(
        s.actor(AGENT), "合成原承辦同時在資格名單", COMPLAINT, "local-complaint-v1", s.now + timedelta(days=1),
    ))
    handoff(s, case_id, case.etag, "compliance", evidence, target=s.actor(AGENT), expect=(403,))
    s.call(SUPERVISOR, "POST", f"/service-cases/{case_id}/assignment", {
        "assignee_id": s.actor(REVIEWER), "reason_code": "bypass_queue",
    }, etag=case.etag, expect=(409,))
    pending = handoff(s, case_id, case.etag, "compliance", evidence)
    assert pending.body["state"] == "waiting_internal"
    assigned = s.call(SUPERVISOR, "POST", f"/service-cases/{case_id}/assignment", {
        "assignee_id": s.actor(REVIEWER), "reason_code": "independent_handler",
    }, etag=pending.etag)
    assert assigned.body["assignee_id"] == s.actor(REVIEWER)
    assert assigned.body["resolution_due_at"] == case.body["resolution_due_at"]
    route = f"/service-cases/{case_id}"
    self_report = {
        "channel": "email", "direction": "outbound", "occurred_at": iso(datetime.now(timezone.utc)),
        "content_asset_id": evidence, "summary": "尚未聯繫，正在核對",
    }
    assert "add_case_interaction" not in detail(s, case_id, REVIEWER).body["allowed_actions"]
    s.call(REVIEWER, "POST", route + "/interactions", self_report, etag=assigned.etag, expect=(403,))
    s.call(AGENT, "POST", route + "/interactions", self_report, etag=assigned.etag)
    current = detail(s, case_id, REVIEWER)
    assert "resolve_service_case" not in current.body["allowed_actions"]
    resolution = {"resolution_code": "independent_review_done", "resolution_summary": "合成申訴已獨立複查並告知",
                  "customer_notice_evidence_id": evidence}
    repo = s.world.modules["M13"].repository
    before = repo.snapshot()
    s.call(REVIEWER, "POST", route + "/resolution", resolution, etag=current.etag, expect=(409,))
    after = repo.snapshot()
    assert (before.cases, before.case_resolutions, before.outbox) == (after.cases, after.case_resolutions, after.outbox)
    notice = verified_call(s, case_id, current.etag)
    current = detail(s, case_id, REVIEWER)
    assert "resolve_service_case" in current.body["allowed_actions"]
    assert "content_asset_id" not in str(s.call(REVIEWER, "GET", route + "/interactions").body)
    projected = s.client.get("/api/v1" + route, headers=auth(REVIEWER))
    assert projected.headers["X-Service-Notice-Id"] == notice
    for persona in (AGENT, SUPERVISOR, MEMBER, ANALYST):
        assert "X-Service-Notice-Id" not in s.client.get("/api/v1" + route, headers=auth(persona)).headers
    resolution["customer_notice_evidence_id"] = notice
    for actor in (AGENT, SUPERVISOR):
        s.call(actor, "POST", f"/service-cases/{case_id}/resolution", resolution, etag=current.etag, expect=(403,))
    resolved = s.call(REVIEWER, "POST", f"/service-cases/{case_id}/resolution", resolution, etag=current.etag)
    assert resolved.body["state"] == "resolved"
    assert resolved.body["id"] == case_id
    s.call(SUPERVISOR, "POST", f"/service-cases/{case_id}/assignment", {
        "assignee_id": s.actor(REVIEWER), "reason_code": "must_use_reopen",
    }, etag=resolved.etag, expect=(409,))


def test_cross_channel_replay_and_customer_safe_response_receipt(scenario, schemas):
    s, profile = scenario
    source = s.asset("synthetic approved knowledge source").asset_id
    s.service("M13", "knowledge_base").approve(s.world.tenant_id, KNOWLEDGE_VERSION, source)
    response_flow = service_case(s, profile, {"knowledge_source_ref": source}, answer=True)
    case = response_flow["case_id"]
    response = response_flow["response_id"]
    proof = s.asset("synthetic phone consent and conversation evidence").asset_id
    route = f"/service-cases/{case}"
    external = {
        "direction": "inbound", "channel": "phone", "occurred_at": iso(s.now), "content_asset_id": proof,
        "summary": "合成通路摘要", "recording_consent_evidence_id": proof, "external_message_id": "synthetic-phone-17",
    }
    first = detail(s, case)
    captured = s.call(AGENT, "POST", route + "/interactions", external, etag=first.etag)
    replay = s.call(AGENT, "POST", route + "/interactions", external, etag=first.etag)
    assert captured.body["id"] == replay.body["id"]
    after = detail(s, case)
    assert after.body["version"] == first.body["version"] + 1
    marker = "合成內部草擬意見"
    s.call(AGENT, "POST", route + "/interactions", {
        "direction": "internal", "channel": "email", "occurred_at": iso(s.now), "content_asset_id": proof, "summary": marker,
    }, etag=after.etag)
    assert detail(s, case).body["resolution_due_at"] == first.body["resolution_due_at"]
    competing = open_case(s, profile["customer_id"], "billing")
    s.call(AGENT, "POST", f"/service-cases/{competing.body['id']}/interactions", external, etag=competing.etag, expect=(409,))

    page = s.call(AGENT, "GET", route + "/interactions?limit=1").body
    validate(schemas, "CaseInteractionTimelinePage", page)
    next_page = s.call(AGENT, "GET", route + f"/interactions?limit=1&as_of={page['as_of']}&cursor={page['next_cursor']}").body
    assert {row["channel"] for row in page["items"] + next_page["items"]} == {"phone", "email"}
    assert marker in str(page["items"] + next_page["items"])
    safe = s.call(MEMBER, "GET", route + "/interactions").body
    assert [row["summary"] for row in safe["items"]] == ["合成通路摘要"]
    assert "content_asset_id" not in safe["items"][0] and "recorded_by" not in safe["items"][0]
    s.call("member-b", "GET", route + "/interactions", expect=(404,))
    assert s.call(MEMBER, "GET", route + "/responses").body["items"] == []

    records = s.call(AGENT, "GET", route + "/responses").body
    assert {row["record_type"] for row in records["items"]} == {"draft", "approval", "response"}
    validate(schemas, "CaseResponseTimelinePage", records)
    dispatch = s.call(AGENT, "GET", f"/service-responses/{response}").body
    assert dispatch["state"] == "accepted" and dispatch["delivered_at"] is None
    provider_path = "/webhooks/service-response-receipts"
    provider_key = "synthetic-m13-receipt-adapter"
    fake_secret = uuid4().bytes
    s.service("M13", "integration_keys").add(s.world.tenant_id, provider_key, fake_secret)
    payload = {
        "event_id": str(uuid4()), "response_id": response, "provider_message_ref": dispatch["provider_message_ref"],
        "provider_status": "delivered", "provider_occurred_at": iso(datetime.now(timezone.utc)),
        "provider_receipt_asset_id": proof,
    }
    raw = json.dumps(payload).encode()
    timestamp = str(int(datetime.now(timezone.utc).timestamp()))
    nonce = uuid4().hex
    signed = f"{timestamp}\n{nonce}\nPOST\n{provider_path}\n{sha256(raw).hexdigest()}".encode()
    receipt = s.call("service-messaging-adapter", "POST", provider_path, raw=raw, headers={
        "X-Integration-Key-Id": provider_key, "X-Webhook-Timestamp": timestamp,
        "X-Webhook-Nonce": nonce, "X-Webhook-Signature": hmac.new(fake_secret, signed, sha256).hexdigest(),
    })
    assert receipt.body["status"] == "accepted"
    delivered = s.call(AGENT, "GET", f"/service-responses/{response}").body
    assert delivered["state"] == "delivered" and delivered["delivered_at"]
    safe = s.call(MEMBER, "GET", route + "/responses").body
    assert len(safe["items"]) == 1 and safe["items"][0]["state"] == "delivered"
    validate(schemas, "CaseResponseTimelinePage", safe)
    assert set(safe["items"][0]) == {"id", "case_id", "occurred_at", "channel", "state", "text", "sent_at", "delivered_at"}

    original_draft = next(row["draft"] for row in records["items"] if row["record_type"] == "draft")
    original_approval = next(row["approval"] for row in records["items"] if row["record_type"] == "approval")
    current = detail(s, case)
    send_body = {
        "draft_id": original_draft["id"], "draft_content_sha256": original_approval["draft_content_sha256"],
        "approval_id": original_approval["id"], "approval_mode": "human_reviewed", "template_version": "manual",
        "channel": dispatch["channel"], "channel_binding_id": dispatch["channel_binding_id"],
        "publication_reference_ids": [], "valid_until": original_approval["valid_until"],
    }
    repeated = s.call(AGENT, "POST", route + "/responses", send_body, etag=current.etag)
    assert repeated.body["id"] == response

    # Returns create a separate approval record and invalidate older approval IDs.
    draft = s.call(AGENT, "POST", route + "/response-drafts", {
        "knowledge_version": KNOWLEDGE_VERSION, "approved_source_refs": [source], "intent": "status",
        "requested_tone": "professional", "model_policy_version": "synthetic-v1",
    }, etag=current.etag)
    review_path = f"/service-response-drafts/{draft.body['id']}/approval"
    review_body = {
        "draft_content_sha256": sha256(draft.body["text"].encode()).hexdigest(), "decision": "approve",
        "approval_mode": "human_reviewed", "template_version": "manual", "policy_version": "synthetic-v1",
        "reason_code": "reviewed", "publication_reference_ids": [], "valid_until": iso(s.now + timedelta(days=1)),
    }
    approved = s.call("service-agent-2", "POST", review_path, review_body, etag=draft.etag)
    draft_after = s.call(AGENT, "GET", f"/service-response-drafts/{draft.body['id']}")
    s.call("service-agent-2", "POST", review_path, {**review_body, "decision": "reject"}, etag=draft_after.etag)
    blocked = s.call(AGENT, "POST", route + "/responses", {
        **send_body, "draft_id": draft.body["id"], "draft_content_sha256": review_body["draft_content_sha256"],
        "approval_id": approved.body["id"], "valid_until": approved.body["valid_until"],
    }, etag=current.etag, expect=(409,))
    assert blocked.body["code"] == "approval_mismatch"
    assert not s.world.failures


def test_refund_projection_and_resolution_share_one_authority(scenario):
    s, profile = scenario
    feed = s.service("M13", "refund_outcomes")
    assert feed is not None and feed is s.service("M13", "service").refund_outcomes
    assert feed is s.world.modules["M13"].consumer.refund_outcomes

def verified_call(s, case_id, etag):
    notice = s.asset("synthetic independent phone notice").asset_id
    contact = s.call(AGENT, "POST", f"/service-cases/{case_id}/interactions", {
        "channel": "phone", "direction": "outbound", "occurred_at": iso(datetime.now(timezone.utc)),
        "content_asset_id": notice, "summary": "已致電告知客戶處置結果",
        "recording_consent_evidence_id": s.asset("synthetic consent").asset_id,
    }, etag=etag)
    s.service("M13", "contact_evidence").attest(s.world.tenant_id, case_id, contact.body["id"], notice, "notified")
    return notice


def specialist_projection():
    """Build the jsdom input from the actual authorized HTTP routes, without a server."""
    with contextmanager(scenario.__wrapped__)() as (s, profile):
        opened = open_case(s, profile["customer_id"], "complaint")
        case_id = opened.body["id"]
        assigned = handoff(s, case_id, opened.etag, "compliance", s.asset("synthetic handoff").asset_id,
                           target=s.actor(REVIEWER))
        notice = verified_call(s, case_id, assigned.etag)
        path = f"/api/v1/service-cases/{case_id}"
        response = s.client.get(path, headers=auth(REVIEWER))
        return {
            "case": response.json(), "headers": dict(response.headers), "expected": notice,
            "interactions": s.client.get(path + "/interactions", headers=auth(REVIEWER)).json(),
            "responses": s.client.get(path + "/responses", headers=auth(REVIEWER)).json(),
        }
