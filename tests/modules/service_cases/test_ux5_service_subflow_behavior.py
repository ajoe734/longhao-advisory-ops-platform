"""UC-14-A to E through the composed HTTP app: finished, refused and recovered.

Repository snapshots are only read, to count side effects and compare stored originals.
Cases already asserted elsewhere are cited in ux5-service-subflow-behavior.md, which also
reproduces each product gap. Where a case meets a gap, only what holds before and after the
fix is asserted here.

Annual scheduling and cost evidence go through M13Controller, the module's own dispatch. Their
published routes are asserted in qa/test_ux_v5_service.py. External providers are the registered fakes.
"""
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from hashlib import sha256
import hmac
import json
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

import pytest

from longhao_platform.synthetic_seed import (
    SERVICE_CODE, TAX_CODE, TAX_MAPPING_VERSION, _consent, iso, onboard_customer, publish_research, seed_configuration,
)
from modules.contracts_entitlements.domain import wire_time
from modules.service_cases.fulfillment import INVESTMENT, QualifiedHandler
from modules.service_cases.http import M13Controller
from modules.service_cases.ports import ActivityCost, AllocationWeight, FinanceCosts, LaborRate
from qa.test_ux_v4_crm import generate
from qa.test_ux_v4_finance import confirmed_callback, refund_body, send_callback
from qa.test_ux_v4_service import AGENT, ANALYST, MEMBER, REVIEWER, SUPERVISOR, attended_activity, detail, handoff, open_case, scenario, service_seeder  # noqa: F401
from tests.modules.service_cases.test_ux5_annual_review import Availability, completion
from tests.modules.service_cases.test_ux5_cost_composition import staff_context
from tests.modules.service_cases.test_ux5_crm_annual_lifecycle import diagnostic  # noqa: F401

PROMISES = ("id", "created_at", "first_response_due_at", "resolution_due_at", "customer_id", "linked_contract_id")


def current_time():
    return datetime.now(timezone.utc)


def m13(s):
    return s.world.modules["M13"].repository.snapshot()


def stored(s, case_id):
    return m13(s).cases[s.world.tenant_id, case_id]


def promises(body):
    return {name: body[name] for name in PROMISES}


def unmoved(s, persona, method, path, body, etag, status, code=None):
    """The refusal is answered and no business record moves. Returns any audit entries it left."""
    before = m13(s)
    answer = s.call(persona, method, path, body, etag=etag, expect=(status,))
    assert code is None or answer.body["code"] == code
    after = m13(s)
    assert replace(after, audit_events=[]) == replace(before, audit_events=[])
    return answer, after.audit_events[len(before.audit_events):]


def refused(s, persona, method, path, body, etag, status, code=None):
    """As above, and audited once to its actor. No code is given where a gap disputes the reason."""
    answer, (entry,) = unmoved(s, persona, method, path, body, etag, status, code)
    assert (entry.actor_id, entry.result, entry.reason_code) == (s.actor(persona), "rejected", answer.body["code"])
    assert entry.correlation_id == answer.body["correlation_id"]
    return answer


def finance_denies(s, persona, path, body, code, etag=None):
    """M14 leaves no audit entry for a role refusal (gap G13), so only its records are compared."""
    before = s.world.modules["M14"].repository.snapshot()
    assert s.call(persona, "POST", path, body, etag=etag, expect=(403,)).body["code"] == code
    after = s.world.modules["M14"].repository.snapshot()
    assert (after.payments, after.refunds, after.outbox) == (before.payments, before.refunds, before.outbox)


def interaction(s, case_id, summary, *, persona=AGENT, channel="web", direction="inbound", at=None, **extra):
    body = {"channel": channel, "direction": direction, "occurred_at": iso(at or current_time()),
            "content_asset_id": s.asset(f"合成往來 {uuid4()}").asset_id, "summary": summary, **extra}
    if channel in {"phone", "onsite"}:
        body["recording_consent_evidence_id"] = s.asset("合成錄音同意").asset_id
    return body, s.call(persona, "POST", f"/service-cases/{case_id}/interactions", body, etag=detail(s, case_id).etag)


def attest(s, case_id, body, recorded, result):
    s.service("M13", "contact_evidence").attest(
        s.world.tenant_id, case_id, recorded.body["id"], body["content_asset_id"], result)


def phone_notice(s, case_id, at=None):
    """An outbound call the synthetic contact provider confirms."""
    body, recorded = interaction(s, case_id, "已致電告知處置結果", channel="phone", direction="outbound", at=at)
    attest(s, case_id, body, recorded, "notified")
    return body["content_asset_id"]


def send_reply(s, case_id, intent):
    """Draft, second-person approval and dispatch. The provider has only accepted it."""
    source = s.asset("合成核准知識").asset_id
    s.service("M13", "knowledge_base").approve(s.world.tenant_id, "kb-dev20", source)
    route = f"/service-cases/{case_id}"
    draft = s.call(AGENT, "POST", route + "/response-drafts", {
        "knowledge_version": "kb-dev20", "approved_source_refs": [source], "intent": intent,
        "requested_tone": "professional", "model_policy_version": "policy-v1",
    }, etag=detail(s, case_id).etag)
    common = {
        "draft_content_sha256": sha256(draft.body["text"].encode()).hexdigest(), "approval_mode": "human_reviewed",
        "template_version": "manual", "publication_reference_ids": [], "valid_until": iso(s.now + timedelta(days=2)),
    }
    approval = s.call("service-agent-2", "POST", f"/service-response-drafts/{draft.body['id']}/approval", {
        **common, "decision": "approve", "policy_version": "policy-v1", "reason_code": "facts_checked",
    }, etag=draft.etag)
    case, binding = detail(s, case_id), str(uuid4())
    s.service("M13", "channel_bindings").add(s.world.tenant_id, binding, case.body["customer_id"], "email")
    sent = s.call(AGENT, "POST", route + "/responses", {
        **common, "draft_id": draft.body["id"], "approval_id": approval.body["id"],
        "channel_binding_id": binding, "channel": "email",
    }, etag=case.etag)
    s.world.tick()
    reply = s.call(AGENT, "GET", f"/service-responses/{sent.body['id']}").body
    assert reply["state"] == "accepted" and reply["delivered_at"] is None
    return reply


def delivery_receipt(s, reply):
    """The signed provider callback. Returns the receipt asset that proves delivery."""
    secret, key, path = b"synthetic-dev20-secret", "synthetic-dev20", "/webhooks/service-response-receipts"
    s.service("M13", "integration_keys").add(s.world.tenant_id, key, secret)
    proof = s.asset(f"合成送達回執 {reply['id']}").asset_id
    raw = json.dumps({
        "event_id": str(uuid4()), "response_id": reply["id"], "provider_message_ref": reply["provider_message_ref"],
        "provider_status": "delivered", "provider_occurred_at": iso(current_time()), "provider_receipt_asset_id": proof,
    }).encode()
    stamp, nonce = str(int(current_time().timestamp())), uuid4().hex
    signed = f"{stamp}\n{nonce}\nPOST\n{path}\n{sha256(raw).hexdigest()}".encode()
    receipt = s.call("service-messaging-adapter", "POST", path, raw=raw, headers={
        "X-Integration-Key-Id": key, "X-Webhook-Timestamp": stamp, "X-Webhook-Nonce": nonce,
        "X-Webhook-Signature": hmac.new(secret, signed, sha256).hexdigest(),
    })
    assert receipt.body["status"] == "accepted"
    return proof


def closing(notice, code="resolved_for_customer", **extra):
    return {"resolution_code": code, "resolution_summary": "合成處置結果已告知客戶",
            "customer_notice_evidence_id": notice, **extra}


def resolve(s, case_id, notice, *, persona=AGENT, code="resolved_for_customer", **extra):
    done = s.call(persona, "POST", f"/service-cases/{case_id}/resolution", closing(notice, code, **extra),
                  etag=detail(s, case_id).etag)
    assert done.body["state"] == "resolved"
    return done.body


def qualify(s, persona, *, until=None):
    """The synthetic directory's current word on this adviser. A past date withdraws them."""
    s.service("M13", "service_qualifications").register(s.world.tenant_id, QualifiedHandler(
        s.actor(persona), "合成合格顧問", INVESTMENT, f"synthetic-{persona}", until or s.now + timedelta(days=1)))


def assign(s, case_id, persona, reason, **kwargs):
    return s.call(SUPERVISOR, "POST", f"/service-cases/{case_id}/assignment",
                  {"assignee_id": s.actor(persona), "reason_code": reason}, etag=detail(s, case_id).etag, **kwargs)


def to_adviser(s, case_id):
    return handoff(s, case_id, detail(s, case_id).etag, "analyst", s.asset("合成交接資料").asset_id, target=s.actor(ANALYST))


def explained(publication_id, minutes=35):
    return {"occurred_at": iso(current_time()), "minutes_spent": minutes, "outcome": "research_explained",
            "outcome_summary": "以正式研究說明風險，客戶確認理解。", "publication_id": publication_id}


def technical_result(s, case_id):
    """The owning team's answer for the newest technical handoff on this case."""
    newest = [row for row in m13(s).sla_events.values()
              if row.case_id == case_id and row.action == "escalated" and row.target_queue == "technical"][-1]
    s.service("M13", "technical_results").set_result(s.world.tenant_id, case_id, newest.id, "completed")


def sales_effects(s):
    state = s.world.modules["M10"].repository.snapshot()
    return state.opportunities, state.source_assignments, state.conversions


def cost_reader(s):
    return staff_context(s.client.app.state.runtime, SUPERVISOR)


def costs(s, case_id, **query):
    result = M13Controller(s.service("M13", "service")).handle(
        "get_service_costs", cost_reader(s), path={"case_id": case_id}, query=query)
    assert result.status == 200, result.body
    return result.body


# ---- UC-14-A -----------------------------------------------------------------


@pytest.fixture
def annual(diagnostic):  # noqa: F811
    """One S06 obligation received over HTTP and assigned to a qualified adviser."""
    with diagnostic["scenario"]() as (s, subject):
        now = datetime.fromisoformat(subject["as_of"])
        service = s.service("M13", "service")
        service._clock = lambda: now
        service.review_availability = Availability()
        s.now = now
        qualify(s, ANALYST, until=now + timedelta(days=5))
        sales = sales_effects(s)
        decision, = generate(s, "S06").body["decisions"]
        assert decision["reason"] == "annual_review_received" and decision["opportunity_id"] is None
        case, = s.call(AGENT, "GET", "/service-cases?queue=advisory").body["items"]
        case_id = case["id"]
        assert case["service_origin"] == "annual_review" and case["linked_contract_id"] == subject["contract_id"]
        to_adviser(s, case_id)

        def move_to(at):
            service._clock = lambda: at

        def act(operation, *, etag=None, **body):
            return M13Controller(service).handle(
                operation, staff_context(s.client.app.state.runtime, AGENT), path={"case_id": case_id},
                body=body, headers={"Idempotency-Key": f"annual-{uuid4()}", **({"If-Match": etag} if etag else {})})

        def book(action, at, persona=ANALYST, **body):
            service.review_availability.slots.add((s.world.tenant_id, case_id, s.actor(persona), at))
            result = act("update_annual_review", etag=detail(s, case_id).etag, action=action, appointment_at=iso(at), **body)
            assert result.status == 200, result.body
            return result.body

        yield SimpleNamespace(s=s, now=now, case_id=case_id, opened=case, move_to=move_to, book=book, act=act,
                              review=lambda: act("get_annual_review").body)
        # Whatever happened, the obligation still has one case and never became a sale.
        generate(s, "S06")
        s.world.tick()
        state = m13(s)
        assert len(state.cases) == len(state.annual_review_cases) == 1
        assert sales_effects(s) == sales
        assert not s.world.failures


def test_a_n01_due_review_is_booked_held_and_closed_on_one_obligation(annual):
    s, case_id = annual.s, annual.case_id
    due, slot = annual.review()["initial_due_at"], annual.now + timedelta(days=1)
    annual.book("scheduled", slot)
    annual.move_to(slot)
    done = s.call(ANALYST, "POST", f"/service-cases/{case_id}/fulfillments", completion(slot), etag=detail(s, case_id).etag)
    assert done.body["minutes_spent"] == 30 and done.body["contract_id"] == annual.opened["linked_contract_id"]
    interaction(s, case_id, "合成內部判斷", direction="internal", at=slot)
    notice = phone_notice(s, case_id, at=slot)
    closed = resolve(s, case_id, notice, persona=ANALYST)
    assert promises(closed) == promises(annual.opened)
    review = annual.review()
    assert (review["status"], review["case_state"], review["initial_due_at"]) == ("completed", "resolved", due)
    assert [(step["action"], step["fulfillment_id"]) for step in review["history"]] == [
        ("scheduled", None), ("completed", done.body["id"])]
    assert s.call(AGENT, "GET", f"/service-cases/{case_id}/fulfillments").body["items"] == [{**done.body, "allowed_actions": []}]
    timeline = s.call(MEMBER, "GET", f"/service-cases/{case_id}/interactions").body["items"]
    assert [row["summary"] for row in timeline] == ["已致電告知處置結果"]


def test_a_e01_no_show_then_refusal_stays_on_the_original_obligation(annual):
    s, case_id = annual.s, annual.case_id
    due, first, second = annual.review()["initial_due_at"], annual.now + timedelta(days=1), annual.now + timedelta(days=2)
    annual.book("scheduled", first)
    annual.move_to(first + timedelta(hours=2))
    late = first + timedelta(hours=2)
    refused(s, ANALYST, "POST", f"/service-cases/{case_id}/resolution", closing(str(uuid4())),
            detail(s, case_id).etag, 422, "evidence_not_found")
    notice = phone_notice(s, case_id, at=late)
    refused(s, ANALYST, "POST", f"/service-cases/{case_id}/resolution", closing(notice),
            detail(s, case_id).etag, 409, "annual_review_pending")
    moved = annual.book("rescheduled", second, reason="客戶未出席")
    assert moved["initial_due_at"] == due and not m13(s).fulfillments

    annual.move_to(second)
    body, reply = interaction(s, case_id, "合成客戶表示今年不需要回顧", persona=MEMBER, at=second)
    attest(s, case_id, body, reply, "customer_rejected")
    closed = resolve(s, case_id, phone_notice(s, case_id, at=second), persona=ANALYST, code="customer_rejected")
    assert promises(closed) == promises(annual.opened)
    review = annual.review()
    assert (review["status"], review["initial_due_at"]) == ("declined", due)
    assert [step["action"] for step in review["history"]] == ["scheduled", "rescheduled", "declined"]
    assert [step["appointment_at"] for step in review["history"][:2]] == [
        moved["history"][0]["appointment_at"], moved["history"][1]["appointment_at"]]
    assert review["history"][1]["reason"] == "客戶未出席"
    assert not m13(s).fulfillments  # A refusal is an outcome, not a delivered review.


def test_a_e02_unqualified_adviser_is_replaced_on_the_same_obligation(annual):
    s, case_id = annual.s, annual.case_id
    route, due = f"/service-cases/{case_id}/fulfillments", annual.review()["initial_due_at"]
    slot, later = annual.now + timedelta(days=1), annual.now + timedelta(days=1, hours=1)
    annual.book("scheduled", slot)
    annual.move_to(slot)
    qualify(s, ANALYST, until=slot)
    refused(s, ANALYST, "POST", route, completion(slot), detail(s, case_id).etag, 403, "case_fulfillment_not_authorized")
    refused(s, SUPERVISOR, "POST", f"/service-cases/{case_id}/assignment",
            {"assignee_id": s.actor("analyst"), "reason_code": "adviser_unavailable"},
            detail(s, case_id).etag, 403, "case_assignee_not_eligible")

    qualify(s, "analyst-2", until=later + timedelta(days=1))
    replaced = assign(s, case_id, "analyst-2", "qualification_lapsed")
    assert replaced.body["assignee_id"] == s.actor("analyst-2")
    s.call(ANALYST, "GET", f"/service-cases/{case_id}", expect=(404,))
    annual.book("rescheduled", later, persona="analyst-2", reason="原顧問資格失效")
    annual.move_to(later)
    done = s.call("analyst-2", "POST", route, completion(later), etag=detail(s, case_id).etag).body
    assert done["performed_by"] == s.actor("analyst-2")
    closed = resolve(s, case_id, phone_notice(s, case_id, at=later), persona="analyst-2")
    assert promises(closed) == promises(annual.opened)
    review = annual.review()
    assert (review["status"], review["initial_due_at"]) == ("completed", due)
    visits = [(step["action"], step["assignee_id"]) for step in review["history"]
              if step["action"] in {"scheduled", "rescheduled", "completed"}]
    assert visits == [
        ("scheduled", s.actor(ANALYST)), ("rescheduled", s.actor("analyst-2")), ("completed", s.actor("analyst-2"))]


def test_a_e03_new_advice_waits_for_signed_research_then_returns_to_the_case(scenario):  # noqa: F811
    s, profile = scenario
    opened = open_case(s, profile["customer_id"], "research_question", service_origin="contract_service",
                       contract_id=profile["contract_id"]).body
    case_id, route = opened["id"], f"/service-cases/{opened['id']}/fulfillments"
    to_adviser(s, case_id)
    refused(s, ANALYST, "POST", route, {key: value for key, value in explained(None).items() if key != "publication_id"},
            detail(s, case_id).etag, 422, "validation_failed")
    refused(s, ANALYST, "POST", route, explained(str(uuid4())), detail(s, case_id).etag, 422, "validation_failed")
    source = s.asset("合成核准知識").asset_id
    s.service("M13", "knowledge_base").approve(s.world.tenant_id, "kb-dev20", source)
    draft = s.call(AGENT, "POST", f"/service-cases/{case_id}/response-drafts", {
        "knowledge_version": "kb-dev20", "approved_source_refs": [source], "intent": "approved_report_explanation",
        "requested_tone": "professional", "model_policy_version": "policy-v1",
    }, etag=detail(s, case_id).etag)
    assert draft.body["state"] == "requires_human" and draft.body["contains_new_investment_judgment"]
    refused(s, "service-agent-2", "POST", f"/service-response-drafts/{draft.body['id']}/approval", {
        "draft_content_sha256": "0" * 64, "decision": "approve", "approval_mode": "human_reviewed",
        "template_version": "manual", "policy_version": "policy-v1", "reason_code": "urgent",
        "publication_reference_ids": [], "valid_until": iso(s.now + timedelta(days=1)),
    }, draft.etag, 409, "draft_not_ready")

    research = publish_research(s)  # UC-06 and UC-07: independent review, signature and publication.
    done = s.call(ANALYST, "POST", route, explained(research["publication_id"]), etag=detail(s, case_id).etag).body
    assert done["report_version_id"] == research["report_version_id"]
    closed = resolve(s, case_id, phone_notice(s, case_id), persona=ANALYST)
    assert promises(closed) == promises(opened)
    state = m13(s)
    assert len(state.cases) == len(state.fulfillments) == 1 and not state.response_dispatches
    assert not s.world.failures


# ---- UC-14-B -----------------------------------------------------------------


def test_b_n01_member_question_is_explained_from_research_without_a_sale(scenario):  # noqa: F811
    s, profile = scenario
    research, sales = publish_research(s), sales_effects(s)
    opened = open_case(s, profile["customer_id"], "research_question", persona=MEMBER,
                       contract_id=profile["contract_id"], publication_id=research["publication_id"]).body
    case_id, route = opened["id"], f"/service-cases/{opened['id']}/fulfillments"
    assert (opened["work_queue"], opened["service_origin"]) == ("advisory", "professional_request")
    refused(s, AGENT, "POST", route, explained(research["publication_id"]), detail(s, case_id).etag,
            403, "case_fulfillment_not_authorized")
    to_adviser(s, case_id)
    assert detail(s, case_id, ANALYST).body["linked_publication_id"] == research["publication_id"]
    done = s.call(ANALYST, "POST", route, explained(research["publication_id"]), etag=detail(s, case_id).etag).body
    assert (done["report_version_id"], done["performed_by"]) == (research["report_version_id"], s.actor(ANALYST))
    notice = phone_notice(s, case_id)
    refused(s, AGENT, "POST", f"/service-cases/{case_id}/resolution", closing(notice), detail(s, case_id).etag,
            403, "case_resolution_not_authorized")
    closed = resolve(s, case_id, notice, persona=ANALYST)
    assert promises(closed) == promises(opened)
    assert s.call(SUPERVISOR, "GET", route).body["items"] == [{**done, "allowed_actions": []}]
    assert sales_effects(s) == sales and not s.world.failures


def test_b_e01_withdrawn_research_is_refused_until_valid_research_replaces_it(scenario):  # noqa: F811
    s, profile = scenario
    old = publish_research(s)
    opened = open_case(s, profile["customer_id"], "research_question", service_origin="contract_service",
                       contract_id=profile["contract_id"], publication_id=old["publication_id"]).body
    case_id, route = opened["id"], f"/service-cases/{opened['id']}/fulfillments"
    to_adviser(s, case_id)
    first = s.call(ANALYST, "POST", route, explained(old["publication_id"], 10), etag=detail(s, case_id).etag).body
    path = f"/publications/{old['publication_id']}"
    s.call("compliance-supervisor", "POST", path + "/withdrawal", {
        "reason_code": "source_data_error", "evidence_asset_id": s.asset("合成撤回決定").asset_id,
        "notify_recipients": False, "notice_template_version": "synthetic-v1",
    }, etag=s.call("analyst", "GET", path).etag)
    s.world.tick()
    refused(s, ANALYST, "POST", route, explained(old["publication_id"]), detail(s, case_id).etag, 422)

    valid = publish_research(s, instrument="2317", title="合成替代研究")
    second = s.call(ANALYST, "POST", route, explained(valid["publication_id"], 20), etag=detail(s, case_id).etag).body
    assert second["report_version_id"] == valid["report_version_id"] != first["report_version_id"]
    assert s.call(ANALYST, "GET", route).body["items"] == [first, second]
    closed = resolve(s, case_id, phone_notice(s, case_id), persona=ANALYST)
    assert promises(closed) == promises(opened) and closed["linked_publication_id"] == old["publication_id"]
    assert not s.world.failures


def test_b_e02_boundary_is_answered_and_only_a_real_request_reaches_sales(scenario, monkeypatch):  # noqa: F811
    s, profile = scenario
    customer, sales = profile["customer_id"], sales_effects(s)
    outside = {"customer_id": customer, "contract_id": profile["contract_id"], "contract_service_id": str(uuid4()),
               "service_origin": "contract_service", "intake_channel": "web", "category": "contract",
               "subject": "合成專屬投組需求", "description": "合成超出契約的服務", "priority": "normal"}
    unmoved(s, AGENT, "POST", "/service-cases", outside, None, 409, "contract_service_unavailable")  # Unaudited: gap G13.

    opened = open_case(s, customer, "contract", persona=MEMBER, contract_id=profile["contract_id"]).body
    case_id = opened["id"]
    proof = delivery_receipt(s, send_reply(s, case_id, "procedure"))
    closed = resolve(s, case_id, proof, code="boundary_explained")
    assert promises(closed) == promises(opened)
    assert sales_effects(s) == sales  # Answering the boundary never depended on an upgrade.
    answered = detail(s, case_id).body

    inputs = s.service("M10", "service").source_inputs
    request = replace(next(row for row in inputs.signals(s.world.tenant_id, "S07") if row.condition != "support_question"),
                      id=str(uuid4()), customer_id=customer)
    monkeypatch.setattr(inputs, "signals", lambda tenant, source: (request,) if source == "S07" else ())
    decision, = generate(s, "S07").body["decisions"]
    assert decision["reason"] == "assigned"
    assert [row.customer_id for row in sales_effects(s)[0].values()] == [customer]
    assert answered["state"] == "resolved" and detail(s, case_id).body == answered


def test_b_e03_same_question_on_another_channel_joins_the_original(scenario):  # noqa: F811
    s, profile = scenario
    opened = open_case(s, profile["customer_id"], "contract", persona=MEMBER, contract_id=profile["contract_id"]).body
    case_id, original = opened["id"], stored(s, opened["id"])
    body, first = interaction(s, case_id, "客戶來電重問同一問題", channel="phone", external_message_id="synthetic-call-1")
    # The same message delivered again under a new command key is still one message.
    again = s.call(AGENT, "POST", f"/service-cases/{case_id}/interactions", body, etag=detail(s, case_id).etag)
    assert again.body["id"] == first.body["id"]

    stranger = open_case(s, None, "contract").body  # Same words from someone not yet identified.
    refused(s, AGENT, "POST", f"/service-cases/{stranger['id']}/interactions", body, detail(s, stranger["id"]).etag,
            409, "inbound_message_conflict")
    assert len(m13(s).cases) == 2 and detail(s, stranger["id"]).body["customer_id"] is None

    closed = resolve(s, case_id, delivery_receipt(s, send_reply(s, case_id, "status")))
    assert promises(closed) == promises(opened) and closed["intake_channel"] == "web"
    kept = stored(s, case_id)
    assert (kept.case_number, kept.created_at, kept.description) == (
        original.case_number, original.created_at, original.description)
    timeline = s.call(MEMBER, "GET", f"/service-cases/{case_id}/interactions").body["items"]
    assert [(row["id"], row["channel"]) for row in timeline] == [(first.body["id"], "phone")]
    assert not s.world.failures


# ---- UC-14-C -----------------------------------------------------------------


def repaired_login(s, profile):
    """A login problem owned by one agent, repaired by the technical team and answered."""
    opened = open_case(s, profile["customer_id"], "access", persona=MEMBER, contract_id=profile["contract_id"]).body
    case_id = opened["id"]
    assign(s, case_id, AGENT, "access_queue")
    moved = handoff(s, case_id, detail(s, case_id).etag, "technical", s.asset("合成登入錯誤").asset_id).body
    assert (moved["state"], moved["handoff_queue"], moved["assignee_id"]) == ("waiting_internal", "technical", s.actor(AGENT))
    proof = delivery_receipt(s, send_reply(s, case_id, "status"))
    refused(s, AGENT, "POST", f"/service-cases/{case_id}/resolution", closing(proof), detail(s, case_id).etag,
            409, "technical_result_pending")
    technical_result(s, case_id)
    closed = resolve(s, case_id, proof)
    assert promises(closed) == promises(opened) and closed["assignee_id"] == s.actor(AGENT)
    return opened, proof


def test_c_n01_login_repair_stays_with_one_owner_until_it_is_confirmed(scenario):  # noqa: F811
    s, profile = scenario
    sales = sales_effects(s)
    opened, _proof = repaired_login(s, profile)
    state = m13(s)
    assert len(state.cases) == len(state.case_resolutions) == 1
    lifecycle = ["support.case_opened", "support.case_escalated", "support.case_resolved"]
    assert [row.event_type for row in state.outbox.values()
            if row.aggregate_id == opened["id"] and row.event_type in lifecycle] == lifecycle
    assert sales_effects(s) == sales and not s.world.failures


def test_c_e01_unknown_payment_is_confirmed_on_the_original_transaction():
    with service_seeder() as s:
        entry = onboard_customer(s, seed_configuration(s), MEMBER, "合成付款待查", "+886900000101", stop_after="accepted")
        line, = s.call("contract-operator", "GET", f"/contracts/{entry['contract_id']}").body["services"]
        invoice = s.call("finance-operator", "POST", "/finance/invoices", {
            "customer_id": entry["customer_id"], "contract_id": entry["contract_id"], "invoice_type": "service",
            "invoice_date": s.now.date().isoformat(), "due_date": (s.now + timedelta(days=14)).date().isoformat(),
            "lines": [{"contract_service_id": line["contract_service_id"], "service_code": SERVICE_CODE, "quantity": 1,
                       "service_period_start": line["service_period_start"][:10], "service_period_end": line["service_period_end"][:10],
                       "untaxed_service_amount": {"amount": "34285.71", "currency": "TWD"},
                       "tax_amount": {"amount": "1714.29", "currency": "TWD"}, "tax_code": TAX_CODE,
                       "tax_mapping_version": TAX_MAPPING_VERSION}],
        }).body["id"]
        checkout = {"application_id": entry["application_id"], "invoice_id": invoice, "method": "card",
                    "amount": {"amount": "36000.00", "currency": "TWD"}, "return_route": "application_progress"}
        payment = s.call("finance-operator", "POST", "/finance/payment-intents", checkout).body["id"]

        def payments():
            return s.world.modules["M14"].repository.snapshot().payments

        opened = open_case(s, entry["customer_id"], "billing", persona=MEMBER, contract_id=entry["contract_id"],
                           payment_id=payment).body
        case_id = opened["id"]
        waiting = handoff(s, case_id, detail(s, case_id).etag, "finance", s.asset("合成扣款畫面").asset_id).body
        assert (waiting["state"], waiting["handoff_queue"]) == ("waiting_internal", "finance")
        proof = delivery_receipt(s, send_reply(s, case_id, "status"))
        refused(s, AGENT, "POST", f"/service-cases/{case_id}/resolution", closing(proof), detail(s, case_id).etag, 409)
        unanswered = payments()
        for persona, code in ((AGENT, "forbidden"), (MEMBER, "PRINCIPAL_NOT_ALLOWED")):
            finance_denies(s, persona, "/finance/payment-intents", checkout, code)
        assert payments() == unanswered and [row.status for row in unanswered.values()] == ["pending"]

        s.call("payment-adapter", "POST", "/webhooks/payments", {
            "event_id": str(uuid4()), "provider_transaction_ref": "synthetic-original-charge", "payment_intent_id": payment,
            "status": "paid", "amount": checkout["amount"], "provider_occurred_at": iso(s.now),
            "evidence_asset_id": s.asset("合成原款查明").asset_id,
        }, headers=s.webhook_headers("payment-provider-01"))
        s.world.tick()
        assert [(row.id, row.status) for row in payments().values()] == [(payment, "paid")]
        rights, = s.call("contract-operator", "GET", f"/customers/{entry['customer_id']}/entitlements").body["items"]
        assert (rights["state"], rights["contract_id"]) == ("active", entry["contract_id"])
        assert promises(detail(s, case_id).body) == promises(opened)
        assert stored(s, case_id).payment_id == payment and not s.world.failures


def test_c_e02_unreadable_report_is_readable_again_without_a_second_delivery(scenario):  # noqa: F811
    s, profile = scenario
    research = publish_research(s)
    access = f"/member/reports/{research['report_version_id']}/access"
    assert s.call(MEMBER, "GET", access).body["report_version_id"] == research["report_version_id"]

    def sent():
        return [(row["id"], row["created_at"], row["attempt_count"]) for row in s.call(AGENT, "GET", "/deliveries").body["items"]]

    original, = sent()
    # Simulated fault: M09's stored content no longer matches the signed report. Ending the patch is the repair.
    with patch.object(s.service("M09", "report_access"), "content_sha256", return_value="0" * 64):
        s.call(MEMBER, "GET", access, expect=(403,))
        opened = open_case(s, profile["customer_id"], "access", persona=MEMBER, contract_id=profile["contract_id"],
                           publication_id=research["publication_id"]).body
        case_id = opened["id"]
        handoff(s, case_id, detail(s, case_id).etag, "technical", s.asset("合成失效連結").asset_id)
        proof = delivery_receipt(s, send_reply(s, case_id, "status"))
        refused(s, AGENT, "POST", f"/service-cases/{case_id}/resolution", closing(proof), detail(s, case_id).etag,
                409, "technical_result_pending")
    assert s.call(MEMBER, "GET", access).body["report_version_id"] == research["report_version_id"]
    technical_result(s, case_id)
    closed = resolve(s, case_id, proof)
    assert promises(closed) == promises(opened) and closed["linked_publication_id"] == research["publication_id"]
    assert sent() == [original]  # Not sent again. The case itself does not name this delivery (gap G19).
    assert not s.world.failures


def test_c_e03_recurrence_reopens_the_original_case_and_needs_a_new_repair(scenario):  # noqa: F811
    s, profile = scenario
    opened, old_proof = repaired_login(s, profile)
    case_id, route = opened["id"], f"/service-cases/{opened['id']}"
    before = m13(s)
    original, = before.case_resolutions.values()
    number = stored(s, case_id).case_number
    again = s.call(MEMBER, "POST", route + "/reopen", {"reason_code": "same_problem", "note": "仍無法登入"},
                   etag=detail(s, case_id).etag)
    assert again.body["state"] == "reopened" and promises(again.body) == promises(opened)
    refused(s, AGENT, "POST", route + "/resolution", closing(old_proof), detail(s, case_id).etag,
            409, "technical_result_pending")
    handoff(s, case_id, detail(s, case_id).etag, "technical", s.asset("合成再次失敗").asset_id)
    technical_result(s, case_id)
    refused(s, AGENT, "POST", route + "/resolution", closing(old_proof), detail(s, case_id).etag,
            409, "customer_notice_stale")
    closed = resolve(s, case_id, delivery_receipt(s, send_reply(s, case_id, "status")))
    assert promises(closed) == promises(opened)
    after = m13(s)
    assert len(after.cases) == 1 and stored(s, case_id).case_number == number
    assert len(after.case_resolutions) == 2 and after.case_resolutions[s.world.tenant_id, original.id] == original
    clock = [row.action for row in after.sla_events.values() if row.action in {"started", "escalated", "met", "reopened"}]
    assert clock == ["started", "escalated", "met", "reopened", "escalated", "met"]
    assert not s.world.failures


# ---- UC-14-D -----------------------------------------------------------------


def complain(s, profile, **context):
    return open_case(s, profile["customer_id"], "complaint", persona=MEMBER, contract_id=profile["contract_id"], **context).body


def refund_in_doubt(s, profile, case_id):
    """The original refund, approved and submitted once, whose provider answer is unknown."""
    body = {**refund_body(s, profile, "36000.00", unearned="34285.71", tax="1714.29"), "case_id": case_id}
    body["preview_sha256"] = s.call(AGENT, "POST", "/finance/refunds/preview", body).body["preview_sha256"]
    refund = s.call(AGENT, "POST", "/finance/refunds", body)
    path, key = f"/finance/refunds/{refund.body['id']}", f"dev20-{refund.body['id']}"
    review = {"decision": "approve", "reason_code": "synthetic_review", "evidence_asset_ids": [s.asset("合成覆核").asset_id]}
    execution = {"approval_record_id": refund.body["id"], "original_payment_id": profile["payment_id"],
                 "provider_idempotency_key": key, "last_provider_status": "not_submitted"}
    provider = s.service("M14", "refund_provider")
    provider.register(key, "timeout")
    # Customer service may ask for the refund but can neither approve nor pay it.
    finance_denies(s, AGENT, path + "/approval", review, "forbidden", refund.etag)
    approved = s.call("finance-checker", "POST", path + "/approval", review, etag=refund.etag)
    finance_denies(s, AGENT, path + "/execution", execution, "service_identity_required", approved.etag)
    assert key not in provider.submit_calls
    pending = s.call("refund-service", "POST", path + "/execution", execution, etag=approved.etag)
    checked = s.call("refund-service", "POST", path + "/execution",
                     {**execution, "last_provider_status": "confirmed_absent"}, etag=pending.etag)
    assert checked.body["state"] == "reconciliation_required" and provider.submit_calls.count(key) == 1
    return refund.body["id"], lambda: provider.submit_calls.count(key)


def finance_confirms(s, profile, case_id, refund_id):
    callback, _receipt = confirmed_callback(s, refund_id, "36000.00")
    assert send_callback(s, callback)["status"] == "accepted"
    s.world.tick()
    status = s.call(AGENT, "GET", f"/finance/refunds/{refund_id}").body["state"]
    if detail(s, case_id).body["linked_refund_id"] == refund_id:
        return status
    # The composed app does not carry M14 results to M13's refund port (gap G11). This copies
    # the finance readback into that port, then the already published event is retried.
    feed = s.service("M13", "refund_outcomes")
    feed.link(s.world.tenant_id, refund_id, profile["customer_id"], profile["contract_id"], profile["payment_id"], case_id=case_id)
    feed.set_status(s.world.tenant_id, refund_id, status)
    s.world.tick()
    return status


def test_d_n01_complaint_closes_by_independent_review_after_the_refund_lands(scenario):  # noqa: F811
    s, profile = scenario
    opened = complain(s, profile, payment_id=profile["payment_id"])
    case_id, route = opened["id"], f"/service-cases/{opened['id']}/resolution"
    assert stored(s, case_id).description == "合成客服來源摘要"
    handoff(s, case_id, detail(s, case_id).etag, "compliance", s.asset("合成申訴證據").asset_id, target=s.actor(REVIEWER))
    refund_id, submissions = refund_in_doubt(s, profile, case_id)
    notice = phone_notice(s, case_id)
    refused(s, AGENT, "POST", route, closing(notice), detail(s, case_id).etag, 403, "case_resolution_not_authorized")
    refused(s, REVIEWER, "POST", route, closing(notice, linked_refund_id=refund_id), detail(s, case_id).etag,
            409, "refund_outcome_pending")
    finance_confirms(s, profile, case_id, refund_id)
    assert detail(s, case_id).body["linked_refund_id"] == refund_id
    closed = resolve(s, case_id, notice, persona=REVIEWER, code="refund_completed")
    assert promises(closed) == promises(opened) and submissions() == 1

    # The customer disagrees: same case, and the first decision stays on record.
    again = s.call(MEMBER, "POST", f"/service-cases/{case_id}/reopen", {"reason_code": "disagree", "note": "不同意處置說明"},
                   etag=detail(s, case_id).etag)
    assert again.body["state"] == "reopened" and promises(again.body) == promises(opened)
    state = m13(s)
    assert len(state.cases) == len(state.case_resolutions) == 1 and submissions() == 1
    assert not s.world.failures


def test_d_e01_unproven_delivery_blocks_the_claim_until_evidence_arrives(scenario):  # noqa: F811
    s, profile = scenario
    opened = complain(s, profile)
    case_id, route = opened["id"], f"/service-cases/{opened['id']}/resolution"
    handoff(s, case_id, detail(s, case_id).etag, "service_supervisor", s.asset("合成申訴證據").asset_id, target=s.actor(SUPERVISOR))
    reply = send_reply(s, case_id, "status")
    claimed = s.asset("合成未經通路證實的截圖").asset_id
    etag = detail(s, case_id).etag
    refused(s, SUPERVISOR, "POST", route, closing(str(uuid4())), etag, 422, "evidence_not_found")
    gap = refused(s, SUPERVISOR, "POST", route, closing(claimed), etag, 409, "customer_notice_mismatch")
    assert "resolve_service_case" not in detail(s, case_id, SUPERVISOR).body["allowed_actions"]

    closed = resolve(s, case_id, delivery_receipt(s, reply), persona=SUPERVISOR)
    assert promises(closed) == promises(opened)
    # Late evidence completes the case without erasing that it was once missing.
    assert [row.reason_code for row in m13(s).audit_events
            if row.correlation_id == gap.body["correlation_id"]] == ["customer_notice_mismatch"]
    assert not s.world.failures


def test_d_e02_conflicted_handler_is_replaced_and_cannot_decide(scenario):  # noqa: F811
    s, profile = scenario
    opened = complain(s, profile)
    case_id, route = opened["id"], f"/service-cases/{opened['id']}"
    handoff(s, case_id, detail(s, case_id).etag, "compliance", s.asset("合成申訴證據").asset_id, target=s.actor(REVIEWER))
    _body, note = interaction(s, case_id, "合成原處理內容", direction="internal")
    assert assign(s, case_id, SUPERVISOR, "conflict_of_interest").body["assignee_id"] == s.actor(SUPERVISOR)
    notice = phone_notice(s, case_id)
    etag = detail(s, case_id).etag
    refused(s, REVIEWER, "POST", route + "/resolution", closing(notice), etag, 403, "case_resolution_not_authorized")
    refused(s, SUPERVISOR, "POST", route + "/assignment",
            {"assignee_id": s.actor(REVIEWER), "reason_code": "hand_back"}, etag, 403, "case_assignee_not_eligible")
    closed = resolve(s, case_id, notice, persona=SUPERVISOR)
    assert promises(closed) == promises(opened)
    assert note.body["id"] in [row["id"] for row in s.call(AGENT, "GET", route + "/interactions").body["items"]]
    assert not s.world.failures


def termination_request(s, profile):
    """The customer's own notice, naming this contract, the times, the reason and the refund review it asks for."""
    at = wire_time(s.now)
    terms = {"requested_at": at, "effective_at": at, "reason_code": "complaint_termination", "refund_evaluation_required": True}
    notice = s.asset(
        f"synthetic termination {uuid4()}", customer_id=profile["customer_id"], classification="customer_confidential",
        content=json.dumps({"purpose": "contract_termination", "contract_id": profile["contract_id"], **terms},
                           ensure_ascii=False, sort_keys=True, separators=(",", ":")))
    return {**terms, "customer_request_evidence_id": notice.asset_id}


def test_d_e03_termination_takes_effect_while_the_refund_is_still_unknown(scenario):  # noqa: F811
    s, profile = scenario
    opened = complain(s, profile, payment_id=profile["payment_id"])
    case_id, route = opened["id"], f"/service-cases/{opened['id']}/resolution"
    contract_path, rights_path = f"/contracts/{profile['contract_id']}", f"/customers/{profile['customer_id']}/entitlements"
    handoff(s, case_id, detail(s, case_id).etag, "compliance", s.asset("合成申訴證據").asset_id, target=s.actor(REVIEWER))
    unknown = {**termination_request(s, profile), "customer_request_evidence_id": str(uuid4())}
    unmoved(s, "contract-operator", "POST", contract_path + "/termination", unknown,
            s.call("contract-operator", "GET", contract_path).etag, 422, "evidence_not_found")
    assert s.call("contract-operator", "GET", contract_path).body["state"] == "effective"
    ended = s.call("contract-operator", "POST", contract_path + "/termination", termination_request(s, profile),
                   etag=s.call("contract-operator", "GET", contract_path).etag).body
    refund_id, submissions = refund_in_doubt(s, profile, case_id)

    def axes():
        rights, = s.call("contract-operator", "GET", rights_path).body["items"]
        return (s.call("contract-operator", "GET", contract_path).body["state"], rights["state"],
                s.call(AGENT, "GET", f"/finance/refunds/{refund_id}").body["state"])

    assert ended["state"] == "terminated" and axes() == ("terminated", "revoked", "reconciliation_required")
    notice = phone_notice(s, case_id)
    refused(s, REVIEWER, "POST", route, closing(notice, linked_refund_id=refund_id), detail(s, case_id).etag,
            409, "refund_outcome_pending")
    status = finance_confirms(s, profile, case_id, refund_id)
    assert axes() == ("terminated", "revoked", status) and status in {"confirmed", "accounting_adjusted"}
    assert s.call("contract-operator", "GET", contract_path).body["terminated_at"] == ended["terminated_at"]
    closed = resolve(s, case_id, notice, persona=REVIEWER, code="refund_completed")
    assert promises(closed) == promises(opened) and closed["linked_refund_id"] == refund_id
    assert submissions() == 1 and len(s.world.modules["M14"].repository.snapshot().refunds) == 1
    assert not s.world.failures


# ---- UC-14-E -----------------------------------------------------------------


def activity_costs(s, *rows, version=1, amount="1000", complete=True, budget=None, estimate=None):
    """Finance's single answer for one member activity and everyone who worked on it."""
    refs = {row["id"]: m13(s).fulfillments[s.world.tenant_id, row["id"]].cost_ref() for row in rows}
    weights = tuple(AllocationWeight(ref.fulfillment_id, ref.version, 1) for ref in refs.values())
    pool = ActivityCost("synthetic-briefing", "synthetic-venue-and-speaker", version, "synthetic-policy-v1",
                        None if amount is None else Decimal(amount), weights, False, amount is not None,
                        **{name: Decimal(value) for name, value in (("budget", budget), ("estimate", estimate)) if value})
    for row in rows:
        ref = refs[row["id"]]
        rate = LaborRate("synthetic-rate", 1, ref.actor_id, s.now - timedelta(days=1), s.now + timedelta(days=1), Decimal("2"), True)
        s.service("M13", "finance_costs").register(FinanceCosts(
            s.world.tenant_id, version, (ref,), "TWD", (rate,), (pool,), complete))


def attended_service(s, profile, publication_id):
    """One contracted member's place in a briefing, served from published research."""
    opened = open_case(s, profile["customer_id"], "research_question", service_origin="contract_service",
                       contract_id=profile["contract_id"]).body
    to_adviser(s, opened["id"])
    row = s.call(ANALYST, "POST", f"/service-cases/{opened['id']}/fulfillments", explained(publication_id, 30),
                 etag=detail(s, opened["id"]).etag).body
    return opened, row


def follow_up(s, customer, consent_id):
    return {
        "customer_id": customer, "intake_channel": "web", "category": "other", "service_origin": "consented_event_followup",
        "contact_consent_id": consent_id, "original_content_asset_id": s.asset("合成出席證明").asset_id,
        "subject": "合成活動後聯絡", "description": "合成活動後續", "priority": "normal",
    }


def follow_up_needs_consent(s, customer, consent_id):
    unmoved(s, AGENT, "POST", "/service-cases", follow_up(s, customer, consent_id), None,
            409, "service_contact_consent_required")  # Unaudited: gap G13.


def test_e_n01_activity_service_cost_and_consented_follow_up_stay_separate():
    with service_seeder() as s:
        config = seed_configuration(s)
        willing = onboard_customer(s, config, MEMBER, "合成活動會員甲", "+886900000101")
        silent = onboard_customer(s, config, "member-b", "合成活動會員乙", "+886900000102")
        research, sales = publish_research(s), sales_effects(s)
        served = [attended_service(s, profile, research["publication_id"]) for profile in (willing, silent)]
        activity_costs(s, *(row for _case, row in served))
        shares = []
        for opened, row in served:
            cost = costs(s, opened["id"])
            item, = cost["items"]
            assert (cost["status"], item["fulfillment_id"], item["labor"]) == ("actual", row["id"], "60")
            shares.append(Decimal(item["allocations"][0]["share"]))
            closed = resolve(s, opened["id"], phone_notice(s, opened["id"]), persona=ANALYST)
            assert promises(closed) == promises(opened)
        assert shares == [500, 500]  # One venue and speaker bill, shared once.
        assert sales_effects(s) == sales  # Attending is neither an opportunity nor a conversion.

        consent = _consent(s, willing["customer_id"], "marketing", "synthetic activity follow-up")
        activity_id = attended_activity(s, willing, research["publication_id"], consent)
        allowed = s.call(AGENT, "POST", "/service-cases",
                         {**follow_up(s, willing["customer_id"], consent), "activity_id": activity_id}, expect=(201,))
        assert allowed.body["work_queue"] == "advisory"
        follow_up_needs_consent(s, silent["customer_id"], consent)
        assert [row.customer_id for row in m13(s).cases.values()].count(silent["customer_id"]) == 1
        assert sales_effects(s) == sales and not s.world.failures


def test_e_e02_no_consent_closes_normally_and_a_later_request_stands_alone(scenario, monkeypatch):  # noqa: F811
    s, profile = scenario
    customer, research, sales = profile["customer_id"], publish_research(s), sales_effects(s)
    opened, row = attended_service(s, profile, research["publication_id"])
    follow_up_needs_consent(s, customer, str(uuid4()))
    closed = resolve(s, opened["id"], phone_notice(s, opened["id"]), persona=ANALYST)

    inputs = s.service("M10", "service").source_inputs
    attended = next(signal for signal in inputs.signals(s.world.tenant_id, "S02") if not signal.consent_granted)
    asked = next(signal for signal in inputs.signals(s.world.tenant_id, "S07") if signal.condition != "support_question")
    feed = [replace(signal, id=str(uuid4()), customer_id=customer) for signal in (attended, asked)]
    monkeypatch.setattr(inputs, "signals", lambda tenant, source: tuple(row for row in feed if row.source == source))
    declined, = generate(s, "S02").body["decisions"]
    assert (declined["reason"], declined["opportunity_id"]) == ("contact_consent_required", None)
    assert sales_effects(s) == sales
    later, = generate(s, "S07").body["decisions"]
    assert later["reason"] == "assigned" and len(sales_effects(s)[0]) == len(sales[0]) + 1
    # The request months later does not retroactively grant the activity's consent.
    assert s.call("sales-supervisor", "GET", "/crm/sources/S02").body["decisions"] == [declined]
    assert promises(closed) == promises(opened) and len(m13(s).cases) == 1
    assert s.call(AGENT, "GET", f"/service-cases/{opened['id']}/fulfillments").body["items"] == [{**row, "allowed_actions": []}]


def not_yet_actual(cost):
    """Unsettled cost is named as such. Any figure shown is an estimate (gap G16), never the actual."""
    assert cost["status"] != "actual" and cost["gaps"]
    assert cost["total"] is None or cost["status"] == "estimated"


def test_e_e03_unsettled_cost_is_never_actual_until_finance_settles_the_same_activity(scenario):  # noqa: F811
    s, profile = scenario
    research = publish_research(s)
    opened, row = attended_service(s, profile, research["publication_id"])
    case_id = opened["id"]
    not_yet_actual(costs(s, case_id))
    activity_costs(s, row, amount=None, complete=False)
    not_yet_actual(costs(s, case_id))
    activity_costs(s, row, version=2, amount="1000")
    first = costs(s, case_id)
    assert (first["status"], first["total"], first["finance_version"]) == ("actual", "1060", 2)
    activity_costs(s, row, version=3, amount="1200")
    revised = costs(s, case_id)
    assert (revised["total"], revised["finance_version"]) == ("1260", 3)
    assert costs(s, case_id, revision=first["revision"]) == first
    for cost in (first, revised):
        allocation, = cost["items"][0]["allocations"]
        assert allocation["activity_id"] == "synthetic-briefing"
    assert s.call(AGENT, "GET", f"/service-cases/{case_id}/fulfillments").body["items"] == [{**row, "allowed_actions": []}]
    closed = resolve(s, case_id, phone_notice(s, case_id), persona=ANALYST)
    assert promises(closed) == promises(opened)
