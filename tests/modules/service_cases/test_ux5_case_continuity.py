"""UC-14 gaps left open by ux5-service-subflow-behavior.md, through the composed application.

Everything a case needs to be handled without asking the customer again is read back from the
case itself. Owner modules stay the authority: M02 for the contract, M07/M08 for research, M09
for the delivery, M14 for the payment and refund. Synthetic data and fake providers only.
"""
from dataclasses import replace
from datetime import timedelta
from hashlib import sha256
from uuid import uuid4

import pytest

from longhao_platform.synthetic_seed import _consent, iso, publish_research
from modules.service_cases.http import M13Controller
from qa.test_ux_v4_crm import generate
from qa.test_ux_v4_finance import confirmed_callback, send_callback
from qa.test_ux_v4_service import schemas, validate  # noqa: F401
from tests.modules.service_cases.test_ux5_annual_review import completion
from tests.modules.service_cases.test_ux5_cost_composition import staff_context
from tests.modules.service_cases.test_ux5_crm_annual_lifecycle import diagnostic  # noqa: F401
from tests.modules.service_cases.test_ux5_service_subflow_behavior import (  # noqa: F401
    AGENT, ANALYST, MEMBER, REVIEWER, SUPERVISOR, activity_costs, annual, assign, attended_service, closing, complain,
    current_time, delivery_receipt, detail, explained, handoff, interaction, m13, open_case, phone_notice, promises,
    qualify, refund_in_doubt, refused, resolve, sales_effects, scenario, send_reply, stored,
    termination_request, to_adviser,
)


def run(s, persona, operation, *, case_id=None, etag=None, key=None, path=None, query=None, expect=None, **body):
    """One module command or query as this member of staff."""
    headers = {"Idempotency-Key": key or f"continuity-{uuid4()}", **({"If-Match": etag} if etag else {})}
    result = M13Controller(s.service("M13", "service")).handle(
        operation, staff_context(s.client.app.state.runtime, persona),
        path={**({"case_id": case_id} if case_id else {}), **(path or {})}, query=query, body=body, headers=headers)
    assert result.status in (expect or (200, 201, 202)), result.body
    return result


def denied(s, persona, operation, status, code, **kwargs):
    """Refused, audited once, and nothing else in M13 moved."""
    before = m13(s)
    answer = run(s, persona, operation, expect=(status,), **kwargs)
    assert answer.body["code"] == code, answer.body
    after = m13(s)
    assert replace(after, audit_events=[]) == replace(before, audit_events=[])
    entry, = after.audit_events[len(before.audit_events):]
    assert (entry.actor_id, entry.result, entry.reason_code) == (s.actor(persona), "rejected", code)
    return answer


def context(s, case_id, persona=AGENT):
    return detail(s, case_id, persona).body["context"]


def withdraw(s, publication_id):
    path = f"/publications/{publication_id}"
    s.call("compliance-supervisor", "POST", path + "/withdrawal", {
        "reason_code": "source_data_error", "evidence_asset_id": s.asset("合成撤回決定").asset_id,
        "notify_recipients": False, "notice_template_version": "synthetic-v1",
    }, etag=s.call("analyst", "GET", path).etag)
    s.world.tick()


def knowledge(s):
    source = s.asset("合成核准知識").asset_id
    s.service("M13", "knowledge_base").approve(s.world.tenant_id, "kb-v5", source)
    return {"knowledge_version": "kb-v5", "approved_source_refs": [source], "intent": "approved_report_explanation",
            "requested_tone": "professional", "model_policy_version": "policy-v1"}


def approval(s, draft, publications=()):
    return {"draft_content_sha256": sha256(draft["text"].encode()).hexdigest(), "approval_mode": "human_reviewed",
            "template_version": "manual", "publication_reference_ids": list(publications),
            "valid_until": iso(s.now + timedelta(days=1))}


# ---- the case keeps what the customer said, received and was told --------------------


def test_reasons_for_each_handover_stay_readable(scenario):  # noqa: F811
    s, profile = scenario
    case_id = complain(s, profile)["id"]
    handoff(s, case_id, detail(s, case_id).etag, "compliance", s.asset("合成申訴證據").asset_id, target=s.actor(REVIEWER))
    assign(s, case_id, SUPERVISOR, "conflict_of_interest_declared")
    trail = [(row["action"], row["reason_code"], row["target_queue"]) for row in context(s, case_id)["events"]]
    assert trail == [("started", "case_opened", None), ("escalated", "synthetic_route", "compliance"),
                     ("assigned", "conflict_of_interest_declared", None)]


def test_restricted_review_shows_only_a_neutral_status_to_the_service_desk(scenario):  # noqa: F811
    s, profile = scenario
    case_id = open_case(s, profile["customer_id"], "billing").body["id"]
    s.call(AGENT, "POST", f"/service-cases/{case_id}/escalations", {
        "target_queue": "compliance", "reason_code": "synthetic_sensitive_reason", "due_at": iso(s.now + timedelta(days=1)),
        "minimum_necessary_context_asset_id": s.asset("合成受限事證").asset_id}, etag=detail(s, case_id).etag)
    row = context(s, case_id, SUPERVISOR)["events"][-1]
    assert (row["action"], row["restricted"], row["reason_code"], row["target_queue"]) == ("escalated", True, None, "compliance")
    assert "synthetic_sensitive_reason" not in str(detail(s, case_id).body)


def test_original_words_and_first_result_survive_a_reopen(scenario):  # noqa: F811
    s, profile = scenario
    opened = open_case(s, profile["customer_id"], "contract", persona=MEMBER, contract_id=profile["contract_id"]).body
    case_id = opened["id"]
    resolve(s, case_id, delivery_receipt(s, send_reply(s, case_id, "status")))
    s.call(MEMBER, "POST", f"/service-cases/{case_id}/reopen", {"reason_code": "same_problem", "note": "仍未解決"},
           etag=detail(s, case_id).etag)
    seen = context(s, case_id)
    assert seen["description"] == "合成客服來源摘要"
    first, = seen["resolutions"]
    assert (first["resolution_code"], first["resolution_summary"]) == ("resolved_for_customer", "合成處置結果已告知客戶")
    assert [(row["reason_code"], row["note"]) for row in seen["events"] if row["action"] == "reopened"] == [("same_problem", "仍未解決")]
    # The member's own copy never carries the staff context.
    again = s.call(MEMBER, "GET", f"/service-cases/{case_id}/interactions").body
    assert "context" not in str(again)


def test_correction_keeps_the_version_the_customer_received(scenario):  # noqa: F811
    s, profile = scenario
    old = publish_research(s)
    case_id = complain(s, profile, publication_id=old["publication_id"])["id"]
    new = publish_research(s, instrument="2317", title="合成更正研究")
    path = f"/publications/{old['publication_id']}"
    s.call("analyst-reviewer", "POST", path + "/correction-links", {
        "replacement_publication_id": new["publication_id"], "replacement_report_version_id": new["report_version_id"],
        "reason_code": "synthetic_correction"}, etag=s.call("analyst", "GET", path).etag)
    s.world.tick()
    case = detail(s, case_id).body
    assert case["linked_publication_id"] == old["publication_id"]
    research = case["context"]["research"]
    assert (research["state"], research["publication_id"], research["replacement_publication_id"]) == (
        "replaced", old["publication_id"], new["publication_id"])
    assert research["report_version_id"] == old["report_version_id"]


def test_withdrawn_research_is_explained_and_cannot_support_a_reply(scenario):  # noqa: F811
    s, profile = scenario
    old = publish_research(s)
    case_id = open_case(s, profile["customer_id"], "contract", contract_id=profile["contract_id"],
                        publication_id=old["publication_id"]).body["id"]
    route = f"/service-cases/{case_id}"
    draft = s.call(AGENT, "POST", route + "/response-drafts", knowledge(s), etag=detail(s, case_id).etag)
    decision = {**approval(s, draft.body, [old["publication_id"]]), "decision": "approve", "policy_version": "p1", "reason_code": "checked"}
    approve = f"/service-response-drafts/{draft.body['id']}/approval"
    given = s.call("service-agent-2", "POST", approve, decision, etag=draft.etag)
    withdraw(s, old["publication_id"])

    research = context(s, case_id)["research"]
    assert (research["state"], research["withdrawal_reason"]) == ("withdrawn", "source_data_error")
    binding = str(uuid4())
    s.service("M13", "channel_bindings").add(s.world.tenant_id, binding, profile["customer_id"], "email")
    refused(s, AGENT, "POST", route + "/responses", {
        **approval(s, draft.body, [old["publication_id"]]), "draft_id": draft.body["id"], "approval_id": given.body["id"],
        "channel_binding_id": binding, "channel": "email"}, detail(s, case_id).etag, 409, "publication_not_usable")
    current = s.call(AGENT, "GET", f"/service-response-drafts/{draft.body['id']}")
    refused(s, "service-agent-2", "POST", approve, decision, current.etag, 409, "publication_not_usable")
    assert not m13(s).response_dispatches


def test_contract_end_and_unknown_refund_are_two_separate_facts(scenario):  # noqa: F811
    s, profile = scenario
    case_id = complain(s, profile, payment_id=profile["payment_id"])["id"]
    assert context(s, case_id)["contract"] == {"id": profile["contract_id"], "state": "effective", "ended_at": None}
    path = f"/contracts/{profile['contract_id']}"
    ended = s.call("contract-operator", "POST", path + "/termination", termination_request(s, profile),
                   etag=s.call("contract-operator", "GET", path).etag).body
    refund_id, submissions = refund_in_doubt(s, profile, case_id)
    seen = context(s, case_id)
    assert (seen["contract"]["state"], seen["contract"]["ended_at"]) == ("terminated", ended["terminated_at"])
    assert seen["refund"] == {"id": refund_id, "state": "reconciliation_required"}
    assert submissions() == 1


# ---- finance results ----------------------------------------------------------------


def test_confirmed_refund_reaches_the_case_without_manual_wiring(scenario):  # noqa: F811
    s, profile = scenario
    case_id = complain(s, profile, payment_id=profile["payment_id"])["id"]
    handoff(s, case_id, detail(s, case_id).etag, "compliance", s.asset("合成申訴證據").asset_id, target=s.actor(REVIEWER))
    refund_id, submissions = refund_in_doubt(s, profile, case_id)
    notice = phone_notice(s, case_id)
    refused(s, REVIEWER, "POST", f"/service-cases/{case_id}/resolution", closing(notice), detail(s, case_id).etag,
            409, "refund_outcome_pending")
    callback, _receipt = confirmed_callback(s, refund_id, "36000.00")
    assert send_callback(s, callback)["status"] == "accepted"
    s.world.tick()
    assert detail(s, case_id).body["linked_refund_id"] == refund_id
    resolve(s, case_id, notice, persona=REVIEWER, code="refund_completed")
    assert submissions() == 1 and not s.world.failures


def test_refund_blocks_only_the_case_it_was_requested_for(scenario):  # noqa: F811
    """The member did not name a contract or payment. Staff can add them, so the case never gets stuck."""
    s, profile = scenario
    customer, contract, payment = (profile[key] for key in ("customer_id", "contract_id", "payment_id"))
    case_id = open_case(s, customer, "billing", persona=MEMBER).body["id"]
    other_id = open_case(s, customer, "billing", contract_id=contract).body["id"]
    refund_id, submissions = refund_in_doubt(s, profile, case_id)

    # Same customer and contract, but finance has no refund for this one.
    assert context(s, other_id)["refund"] is None
    resolve(s, other_id, delivery_receipt(s, send_reply(s, other_id, "billing_explanation")))

    proof = delivery_receipt(s, send_reply(s, case_id, "billing_explanation"))
    path = f"/service-cases/{case_id}"
    assert context(s, case_id)["refund"] == {"id": refund_id, "state": "reconciliation_required"}
    refused(s, AGENT, "POST", path + "/resolution", closing(proof), detail(s, case_id).etag, 409, "refund_outcome_pending")
    callback, _receipt = confirmed_callback(s, refund_id, "36000.00")
    assert send_callback(s, callback)["status"] == "accepted"
    s.world.tick()
    refused(s, AGENT, "POST", path + "/resolution", closing(proof), detail(s, case_id).etag, 409, "refund_ownership_mismatch")

    step = {"note": "已核對客戶的契約與原付款", "next_step": "說明退款結果"}
    denied(s, AGENT, "save_case_progress", 409, "contract_reference_mismatch", case_id=case_id,
           etag=detail(s, case_id).etag, contract_id=str(uuid4()), payment_id=payment, **step)
    s.call(AGENT, "POST", path + "/progress", {**step, "contract_id": contract, "payment_id": payment}, etag=detail(s, case_id).etag)
    assert detail(s, case_id).body["linked_contract_id"] == contract
    denied(s, AGENT, "save_case_progress", 409, "contract_reference_mismatch", case_id=case_id,
           etag=detail(s, case_id).etag, contract_id=str(uuid4()), **step)
    resolve(s, case_id, proof, code="refund_completed")
    assert detail(s, case_id).body["linked_refund_id"] == refund_id
    assert stored(s, other_id).linked_refund_id is None and submissions() == 1


def test_payment_inquiry_waits_for_the_original_payment_not_for_a_refund(scenario):  # noqa: F811
    s, profile = scenario
    case_id = open_case(s, profile["customer_id"], "billing", contract_id=profile["contract_id"],
                        payment_id=profile["payment_id"]).body["id"]
    s.call(AGENT, "POST", f"/service-cases/{case_id}/escalations", {
        "target_queue": "finance", "reason_code": "payment_outcome_inquiry", "due_at": iso(s.now + timedelta(days=1)),
        "minimum_necessary_context_asset_id": s.asset("合成扣款畫面").asset_id}, etag=detail(s, case_id).etag)
    proof = delivery_receipt(s, send_reply(s, case_id, "billing_explanation"))
    payment = s.world.modules["M14"].repository._state.payments[s.world.tenant_id, profile["payment_id"]]
    payment.status = "pending"  # The provider has not answered for the original payment.
    refused(s, AGENT, "POST", f"/service-cases/{case_id}/resolution", closing(proof), detail(s, case_id).etag,
            409, "payment_outcome_pending")
    assert context(s, case_id)["payment"] == {"id": profile["payment_id"], "state": "pending"}
    payment.status = "paid"
    resolve(s, case_id, proof)
    assert not m13(s).jobs and stored(s, case_id).linked_refund_id is None


def test_customer_refund_request_still_waits_for_a_refund_when_the_payment_is_settled(scenario):  # noqa: F811
    s, profile = scenario
    case_id = open_case(s, profile["customer_id"], "billing", contract_id=profile["contract_id"],
                        payment_id=profile["payment_id"]).body["id"]
    s.call(AGENT, "POST", f"/service-cases/{case_id}/escalations", {
        "target_queue": "finance", "reason_code": "customer_requested_refund", "due_at": iso(s.now + timedelta(days=1)),
        "minimum_necessary_context_asset_id": s.asset("合成退款請求").asset_id}, etag=detail(s, case_id).etag)
    proof = delivery_receipt(s, send_reply(s, case_id, "billing_explanation"))
    refused(s, AGENT, "POST", f"/service-cases/{case_id}/resolution", closing(proof), detail(s, case_id).etag,
            409, "refund_outcome_pending")


# ---- professional answers -------------------------------------------------------------


def test_adviser_answers_in_writing_from_the_formal_version(scenario):  # noqa: F811
    s, profile = scenario
    research, sales = publish_research(s), sales_effects(s)
    case_id = open_case(s, profile["customer_id"], "research_question", persona=MEMBER, contract_id=profile["contract_id"],
                        publication_id=research["publication_id"]).body["id"]
    path = f"/service-cases/{case_id}/response-drafts"
    body = {**knowledge(s), "text": "這份研究的風險假設是利率不變，請留意下修可能。", "publication_id": research["publication_id"]}
    refused(s, ANALYST, "POST", path, body, detail(s, case_id).etag, 403, "case_draft_not_authorized")
    to_adviser(s, case_id)
    assert "draft_service_response" in detail(s, case_id, ANALYST).body["allowed_actions"]
    refused(s, AGENT, "POST", path, body, detail(s, case_id).etag, 403, "case_draft_not_authorized")
    refused(s, ANALYST, "POST", path, {**body, "publication_id": str(uuid4())}, detail(s, case_id).etag, 409, "publication_not_usable")
    draft = s.call(ANALYST, "POST", path, body, etag=detail(s, case_id).etag)
    assert (draft.body["state"], draft.body["text"], draft.body["publication_id"]) == ("drafted", body["text"], research["publication_id"])
    decision = {**approval(s, draft.body, [research["publication_id"]]), "decision": "approve", "policy_version": "p1", "reason_code": "checked"}
    given = s.call(AGENT, "POST", f"/service-response-drafts/{draft.body['id']}/approval", decision, etag=draft.etag)
    binding = str(uuid4())
    s.service("M13", "channel_bindings").add(s.world.tenant_id, binding, profile["customer_id"], "email")
    send = {**approval(s, draft.body, []), "draft_id": draft.body["id"], "approval_id": given.body["id"],
            "channel_binding_id": binding, "channel": "email"}
    # The reply cannot drop the research it rests on.
    refused(s, AGENT, "POST", f"/service-cases/{case_id}/responses", send, detail(s, case_id).etag, 409, "approval_mismatch")
    s.call(AGENT, "POST", f"/service-cases/{case_id}/responses", {**send, "publication_reference_ids": [research["publication_id"]]},
           etag=detail(s, case_id).etag)
    s.world.tick()
    assert sales_effects(s) == sales and not s.world.failures


def test_new_advice_is_sent_to_research_and_blocks_closure_until_signed(scenario):  # noqa: F811
    s, profile = scenario
    earlier = publish_research(s, instrument="2454", title="合成先前研究")
    opened = open_case(s, profile["customer_id"], "research_question", service_origin="contract_service",
                       contract_id=profile["contract_id"]).body
    case_id = opened["id"]
    to_adviser(s, case_id)
    drafted = s.call(ANALYST, "POST", f"/service-cases/{case_id}/response-drafts", {
        **knowledge(s), "text": "建議加碼", "publication_id": earlier["publication_id"], "contains_new_advice": True,
    }, etag=detail(s, case_id).etag).body
    assert drafted["state"] == "requires_human" and drafted["contains_new_investment_judgment"]
    ask = {"question": "客戶詢問是否調整持股比重", "scope": "既有標準投組，單一標的"}
    denied(s, AGENT, "request_case_research", 403, "case_research_not_authorized", case_id=case_id, etag=detail(s, case_id).etag, **ask)
    denied(s, ANALYST, "request_case_research", 412, "stale_version", case_id=case_id, etag='"1"', **ask)
    etag = detail(s, case_id).etag
    first = run(s, ANALYST, "request_case_research", case_id=case_id, etag=etag, key="research-request", **ask)
    replay = run(s, ANALYST, "request_case_research", case_id=case_id, etag=etag, key="research-request", **ask)
    assert replay.headers["Idempotency-Replayed"] == "true" and replay.body["version"] == first.body["version"]
    pending = context(s, case_id)["research"]
    assert (pending["request"]["question"], pending["request"]["state"]) == (ask["question"], "pending")
    assert run(s, ANALYST, "get_service_case", case_id=case_id).headers["X-Service-Closure-Block"] == "research_pending"
    notice = phone_notice(s, case_id)
    refused(s, ANALYST, "POST", f"/service-cases/{case_id}/resolution", closing(notice), detail(s, case_id).etag, 409, "research_pending")
    # Research published before the question was asked cannot answer it.
    refused(s, ANALYST, "POST", f"/service-cases/{case_id}/fulfillments", explained(earlier["publication_id"]),
            detail(s, case_id).etag, 409, "research_pending")

    signed = publish_research(s)
    s.call(ANALYST, "POST", f"/service-cases/{case_id}/fulfillments", explained(signed["publication_id"]), etag=detail(s, case_id).etag)
    case = detail(s, case_id).body
    answered = case["context"]["research"]
    assert case["linked_publication_id"] == signed["publication_id"] == answered["publication_id"]
    assert (answered["request"]["state"], answered["review_case_id"]) == ("answered", signed["review_case_id"])
    assert promises(resolve(s, case_id, notice, persona=ANALYST)) == promises(opened)


# ---- one problem, one case ------------------------------------------------------------


def test_second_report_is_pointed_out_and_joined_by_staff(scenario):  # noqa: F811
    s, profile = scenario
    first = open_case(s, profile["customer_id"], "contract", persona=MEMBER, contract_id=profile["contract_id"]).body
    second = open_case(s, profile["customer_id"], "contract", contract_id=profile["contract_id"], intake_channel="phone").body
    stranger = open_case(s, None, "contract").body
    row, = context(s, second["id"])["related_cases"]
    assert (row["id"], row["relation"]) == (first["id"], "possible_duplicate")
    assert context(s, stranger["id"])["related_cases"] == []  # Never suggested across unidentified people.

    join = {"original_case_id": first["id"], "reason_code": "same_problem_other_channel"}
    denied(s, SUPERVISOR, "link_original_case", 403, "forbidden", case_id=second["id"], etag=detail(s, second["id"]).etag, **join)
    denied(s, AGENT, "link_original_case", 409, "original_case_mismatch", case_id=stranger["id"],
           etag=detail(s, stranger["id"]).etag, **join)
    denied(s, AGENT, "link_original_case", 409, "original_case_mismatch", case_id=first["id"], etag=detail(s, first["id"]).etag,
           original_case_id=second["id"], reason_code="wrong_direction")
    etag = detail(s, second["id"]).etag
    joined = run(s, AGENT, "link_original_case", case_id=second["id"], etag=etag, key="join-original", **join)
    replayed = run(s, AGENT, "link_original_case", case_id=second["id"], etag=etag, key="join-original", **join)
    assert replayed.body == joined.body and joined.body["state"] == "closed"
    assert [(row["id"], row["relation"]) for row in context(s, second["id"])["related_cases"]] == [(first["id"], "original")]
    assert [(row["id"], row["relation"]) for row in context(s, first["id"])["related_cases"]] == [(second["id"], "joined")]
    assert promises(detail(s, first["id"]).body) == promises(first)
    kept = stored(s, second["id"])
    assert (kept.description, iso(kept.created_at)) == ("合成客服來源摘要", second["created_at"])
    refused(s, AGENT, "POST", f"/service-cases/{second['id']}/reopen", {"reason_code": "again"}, detail(s, second["id"]).etag,
            409, "case_joined_to_original")
    assert not [row for row in m13(s).outbox.values() if row.event_type == "support.case_resolved"]


def test_joining_a_case_that_others_joined_keeps_every_report_on_the_first_one(scenario):  # noqa: F811
    s, profile = scenario
    contract = {"contract_id": profile["contract_id"]}
    first, second, third = (open_case(s, profile["customer_id"], "contract", **contract).body["id"] for _ in range(3))
    for case_id, original in ((third, second), (second, first)):
        run(s, AGENT, "link_original_case", case_id=case_id, etag=detail(s, case_id).etag, original_case_id=original,
            reason_code="same_problem")
    assert {(row["id"], row["relation"]) for row in context(s, first)["related_cases"]} == {(second, "joined"), (third, "joined")}
    for case_id in (second, third):
        assert [(row["id"], row["relation"]) for row in context(s, case_id)["related_cases"]] == [(first, "original")]
    assert [row["action"] for row in context(s, third)["events"]] == ["started", "joined", "joined"]
    assert stored(s, third).status == "closed"


def test_a_chain_of_reports_through_the_api_ends_on_one_original_and_never_loops(scenario):  # noqa: F811
    s, profile = scenario
    contract = {"contract_id": profile["contract_id"]}
    first, second, third, fourth = (open_case(s, profile["customer_id"], "contract", **contract).body["id"] for _ in range(4))

    def join(case_id, original):
        body = {"original_case_id": original, "reason_code": "same_problem_confirmed"}
        return f"/service-cases/{case_id}/original-case", body, detail(s, case_id).etag

    def rejoin(case_id, original, code):
        path, body, etag = join(case_id, original)
        refused(s, AGENT, "POST", path, body, etag, 409, code)

    def lineage():
        return {case_id: {(row["id"], row["relation"]) for row in context(s, case_id)["related_cases"]}
                for case_id in (first, second, third, fourth)}

    for case_id, original in ((fourth, third), (third, second)):
        path, body, etag = join(case_id, original)
        s.call(AGENT, "POST", path, body, etag=etag)
    # Neither itself, a later report, nor a report that already joined another can be the original.
    for case_id, original in ((second, second), (second, third), (first, second), (first, fourth)):
        rejoin(case_id, original, "original_case_mismatch")
    path, body, etag = join(second, first)
    s.call(AGENT, "POST", path, body, etag=etag)
    joined = {(first, "original")}
    assert lineage() == {first: {(second, "joined"), (third, "joined"), (fourth, "joined")},
                         second: joined, third: joined, fourth: joined}
    assert {stored(s, case_id).joined_to_case_id for case_id in (second, third, fourth)} == {first}
    assert stored(s, first).joined_to_case_id is None and stored(s, first).status != "closed"
    for case_id in (second, third, fourth):
        rejoin(first, case_id, "original_case_mismatch")
    assert not s.world.failures


def test_every_confirmed_report_is_listed_however_many_there_are(scenario, schemas):  # noqa: F811
    s, profile = scenario
    first = open_case(s, profile["customer_id"], "contract", contract_id=profile["contract_id"]).body["id"]
    joined = set()
    for number in range(21):
        case_id = open_case(s, profile["customer_id"], "contract", contract_id=profile["contract_id"]).body["id"]
        run(s, AGENT, "link_original_case", case_id=case_id, etag=detail(s, case_id).etag, original_case_id=first, reason_code="same_problem")
        joined.add(case_id)
    # A later separate report may be suggested, but never in place of a confirmed one.
    open_case(s, profile["customer_id"], "contract", contract_id=profile["contract_id"])
    seen = detail(s, first).body
    validate(schemas, "ServiceCase", seen)
    assert {row["id"] for row in seen["context"]["related_cases"] if row["relation"] == "joined"} == joined
    assert len(seen["context"]["related_cases"]) == 21


def test_case_follows_the_original_delivery_and_when_it_broke(scenario):  # noqa: F811
    s, profile = scenario
    research = publish_research(s)
    delivery, = s.call(AGENT, "GET", "/deliveries").body["items"]
    body = {"publication_id": research["publication_id"], "contract_id": profile["contract_id"]}
    found = open_case(s, profile["customer_id"], "access", persona=MEMBER, **body).body
    named = open_case(s, profile["customer_id"], "access", delivery_id=delivery["id"], **body).body
    for case in (found, named):
        seen = context(s, case["id"])["delivery"]
        assert (seen["id"], seen["state"], seen["affected_at"], seen["recovered_at"]) == (
            delivery["id"], delivery["state"], case["created_at"], None)
    before = m13(s)
    s.call(AGENT, "POST", "/service-cases", {
        "customer_id": profile["customer_id"], "intake_channel": "web", "category": "access", "subject": "x",
        "description": "x", "priority": "normal", "delivery_id": str(uuid4())}, expect=(422,))
    assert m13(s).cases == before.cases

    consumer = s.world.modules["M13"].consumer
    envelope = next(row for row in (event.envelope() for event in s.world.modules["M09"].repository.snapshot().outbox.values())
                    if row["event_type"] == "delivery.status_changed")
    from modules.service_cases.domain import canonical_hash
    last = max(row.sequence_no for row in m13(s).inbox.values() if row.aggregate_id == delivery["id"])
    for step, state in enumerate(("failed", "delivered"), 1):
        payload = {**envelope["payload"], "state": state}
        consumer.consume({**envelope, "event_id": str(uuid4()), "sequence_no": last + step, "payload": payload,
                          "payload_sha256": canonical_hash(payload), "occurred_at": iso(s.now + timedelta(minutes=step))})
    seen = context(s, named["id"])["delivery"]
    assert seen["affected_at"] == named["created_at"] and seen["recovered_at"] == iso(s.now + timedelta(minutes=2))
    assert len(s.call(AGENT, "GET", "/deliveries").body["items"]) == 1


# ---- actual working time ---------------------------------------------------------------


def minutes(at, spent, **extra):
    return {"occurred_at": iso(at), "minutes_spent": spent, "outcome": "request_addressed", "outcome_summary": "合成行政處理", **extra}


def test_administrative_work_is_costed_without_using_up_a_contract_service(scenario):  # noqa: F811
    s, profile = scenario
    for contract in ({"contract_id": profile["contract_id"]}, {}):
        case_id = open_case(s, profile["customer_id"], "billing", **contract).body["id"]
        done = s.call(AGENT, "POST", f"/service-cases/{case_id}/fulfillments", minutes(current_time(), 12), etag=detail(s, case_id).etag).body
        assert (done["contract_id"], done["contract_service_id"], done["entitlement_id"]) == (contract.get("contract_id"), None, None)
    assert not [row for row in m13(s).outbox.values() if row.event_type == "support.service_fulfilled"]
    refused(s, ANALYST, "POST", f"/service-cases/{case_id}/fulfillments", minutes(current_time(), 5), detail(s, case_id).etag,
            403, "case_fulfillment_not_authorized")


def test_time_comes_from_the_work_record_and_a_correction_keeps_the_original(scenario):  # noqa: F811
    from modules.service_cases.ports import WorkSession

    s, profile = scenario
    case_id = open_case(s, profile["customer_id"], "contract", service_origin="contract_service", contract_id=profile["contract_id"]).body["id"]
    route, at = f"/service-cases/{case_id}/fulfillments", current_time()
    times = s.service("M13", "work_times")
    times.register(s.world.tenant_id, case_id, WorkSession("synthetic-call-1", s.actor(AGENT), at, 18))
    offered, = context(s, case_id)["work_sessions"]
    assert (offered["source_id"], offered["minutes"], offered["recorded"]) == ("synthetic-call-1", 18, False)
    refused(s, AGENT, "POST", route, minutes(at, 25, work_source_id="synthetic-call-1"), detail(s, case_id).etag, 422, "time_correction_reason_required")
    refused(s, AGENT, "POST", route, minutes(at, 18, work_source_id="synthetic-other"), detail(s, case_id).etag, 422, "work_source_unknown")
    done = s.call(AGENT, "POST", route, minutes(at, 18, work_source_id="synthetic-call-1"), etag=detail(s, case_id).etag).body
    assert (done["minutes_spent"], done["source_minutes"], done["correction_reason"]) == (18, 18, None)
    refused(s, AGENT, "POST", route, minutes(at, 18, work_source_id="synthetic-call-1"), detail(s, case_id).etag, 409, "work_time_already_recorded")

    fix = {"minutes_spent": 15, "reason": "扣除等待轉接三分鐘"}
    path = {"fulfillment_id": done["id"]}
    denied(s, "service-agent-2", "correct_fulfillment_time", 403, "case_fulfillment_not_authorized", case_id=case_id, path=path,
           etag=detail(s, case_id).etag, **fix)
    corrected = run(s, AGENT, "correct_fulfillment_time", case_id=case_id, path=path, etag=detail(s, case_id).etag, **fix).body
    assert (corrected["minutes_spent"], corrected["source_minutes"], corrected["corrects_id"]) == (15, 18, done["id"])
    denied(s, AGENT, "correct_fulfillment_time", 409, "fulfillment_superseded", case_id=case_id, path=path,
           etag=detail(s, case_id).etag, **{**fix, "minutes_spent": 10})
    rows = s.call(AGENT, "GET", route).body["items"]
    assert [(row["id"], row["minutes_spent"], row["superseded_by"]) for row in rows] == [
        (done["id"], 18, corrected["id"]), (corrected["id"], 15, None)]
    cost = run(s, SUPERVISOR, "get_service_costs", case_id=case_id).body
    assert [row["fulfillment_id"] for row in cost["items"]] == [corrected["id"]]


def test_only_the_performer_is_offered_a_correction_and_only_on_the_current_entry(scenario):  # noqa: F811
    s, profile = scenario
    offer, other = ["correct_fulfillment_time"], "service-agent-2"
    case_id = open_case(s, profile["customer_id"], "billing", contract_id=profile["contract_id"]).body["id"]
    route = f"/service-cases/{case_id}/fulfillments"
    work = {}
    for persona, spent in ((AGENT, 12), (other, 20)):
        assign(s, case_id, persona, "billing_queue")
        done = s.call(persona, "POST", route, minutes(current_time(), spent), etag=detail(s, case_id).etag).body
        assert done["allowed_actions"] == offer
        work[persona] = done["id"]

    def offered(persona, query=""):
        return {row["id"]: row["allowed_actions"] for row in s.call(persona, "GET", route + query).body["items"]}

    assert offered(AGENT) == {work[AGENT]: offer, work[other]: []}
    assert offered(other) == {work[AGENT]: [], work[other]: offer}
    assert offered(SUPERVISOR) == {work[AGENT]: [], work[other]: []}
    # The permission belongs to one entry, so the case as a whole never carries it.
    assert "correct_fulfillment_time" not in detail(s, case_id).body["allowed_actions"]
    fix = {"minutes_spent": 10, "reason": "扣除等待"}
    for persona, target in ((AGENT, work[other]), (other, work[AGENT]), (SUPERVISOR, work[AGENT])):
        refused(s, persona, "POST", f"{route}/{target}/corrections", fix, detail(s, case_id).etag, 403, "case_fulfillment_not_authorized")

    earlier = s.call(AGENT, "GET", route).body["as_of"]
    fixed = s.call(AGENT, "POST", f"{route}/{work[AGENT]}/corrections", fix, etag=detail(s, case_id).etag).body
    assert (fixed["corrects_id"], fixed["allowed_actions"]) == (work[AGENT], offer)
    assert offered(AGENT) == {work[AGENT]: [], work[other]: [], fixed["id"]: offer}
    # A page kept from before the correction must not offer the replaced entry again.
    assert offered(AGENT, "?as_of=" + earlier) == {work[AGENT]: [], work[other]: []}


def test_the_service_desk_reads_an_advisers_time_without_being_able_to_correct_it(scenario):  # noqa: F811
    s, profile = scenario
    opened, done = attended_service(s, profile, publish_research(s)["publication_id"])
    route = f"/service-cases/{opened['id']}/fulfillments"
    assert done["allowed_actions"] == ["correct_fulfillment_time"]
    assert s.call(AGENT, "GET", route).body["items"] == [{**done, "allowed_actions": []}]
    fix = {"minutes_spent": 25, "reason": "扣除等待"}
    refused(s, AGENT, "POST", f"{route}/{done['id']}/corrections", fix, detail(s, opened["id"]).etag, 403, "case_fulfillment_not_authorized")
    fixed = s.call(ANALYST, "POST", f"{route}/{done['id']}/corrections", fix, etag=detail(s, opened["id"]).etag).body
    assert (fixed["corrects_id"], fixed["minutes_spent"], fixed["performed_by"]) == (done["id"], 25, s.actor(ANALYST))
    rows = {row["id"]: row for row in s.call(AGENT, "GET", route).body["items"]}
    assert rows == {done["id"]: {**done, "allowed_actions": [], "superseded_by": fixed["id"]}, fixed["id"]: {**fixed, "allowed_actions": []}}


@pytest.mark.parametrize("category", ["billing", "research_question"])
def test_work_recorded_before_the_contract_was_linked_is_still_costed(scenario, category):  # noqa: F811
    s, profile = scenario
    case_id = open_case(s, profile["customer_id"], "billing", persona=MEMBER).body["id"]
    route = f"/service-cases/{case_id}"
    before = s.call(AGENT, "POST", route + "/fulfillments", minutes(current_time(), 12), etag=detail(s, case_id).etag).body
    assert (before["contract_id"], before["contract_service_id"]) == (None, None)
    assert [row["fulfillment_id"] for row in s.call(SUPERVISOR, "GET", route + "/costs").body["items"]] == [before["id"]]
    s.call(AGENT, "POST", route + "/progress", {"note": "已核對原契約", "next_step": "回覆客戶", "category": category,
                                                "contract_id": profile["contract_id"]}, etag=detail(s, case_id).etag)
    expected = [(before["id"], None)]
    if category == "billing":
        after = s.call(AGENT, "POST", route + "/fulfillments", minutes(current_time(), 5), etag=detail(s, case_id).etag).body
        expected.append((after["id"], profile["contract_id"]))
    costs = s.call(SUPERVISOR, "GET", route + "/costs").body
    assert sorted((row["fulfillment_id"], row["contract_id"]) for row in costs["items"]) == sorted(expected)
    # The stored entry still says what was known when the work was done.
    assert m13(s).fulfillments[s.world.tenant_id, before["id"]].contract_id is None


def test_estimate_budget_and_actual_are_kept_apart(scenario):  # noqa: F811
    s, profile = scenario
    opened, row = attended_service(s, profile, publish_research(s)["publication_id"])
    activity_costs(s, row, amount=None, complete=False, budget="900", estimate="1100")
    waiting = run(s, SUPERVISOR, "get_service_costs", case_id=opened["id"]).body
    assert (waiting["status"], waiting["total"], waiting["budget"], waiting["estimate"]) == ("estimated", None, "900", "1160")
    activity_costs(s, row, version=2, amount="1000", budget="900", estimate="1100")
    settled = run(s, SUPERVISOR, "get_service_costs", case_id=opened["id"]).body
    assert (settled["status"], settled["total"], settled["budget"], settled["estimate"]) == ("actual", "1060", "900", "1160")
    history = run(s, SUPERVISOR, "get_service_costs", case_id=opened["id"], query={"revision": waiting["revision"]}).body
    assert history == waiting


# ---- handling and review ----------------------------------------------------------------


def test_progress_and_returned_work_never_close_the_case(scenario):  # noqa: F811
    s, profile = scenario
    opened = open_case(s, profile["customer_id"], "billing", persona=MEMBER, contract_id=profile["contract_id"]).body
    case_id = opened["id"]
    assign(s, case_id, AGENT, "billing_queue")
    step = {"note": "已核對原帳單與付款編號", "next_step": "等待財會回覆原筆結果", "next_step_due_at": iso(s.now + timedelta(days=1)),
            "category": "billing", "priority": "high"}
    denied(s, "service-agent-2", "save_case_progress", 403, "case_not_assigned_to_actor", case_id=case_id, etag=detail(s, case_id).etag, **step)
    saved = run(s, AGENT, "save_case_progress", case_id=case_id, etag=detail(s, case_id).etag, **step).body
    assert (saved["state"], saved["priority"]) == ("assigned", "high") and promises(saved) == promises(opened)
    progress = context(s, case_id)["progress"]
    assert (progress["next_step"], progress["next_step_due_at"]) == (step["next_step"], step["next_step_due_at"])
    lacking = {"reason_code": "missing_customer_answer", "note": "尚未回答客戶原問題"}
    denied(s, AGENT, "return_service_case", 403, "forbidden", case_id=case_id, etag=detail(s, case_id).etag, **lacking)
    back = run(s, SUPERVISOR, "return_service_case", case_id=case_id, etag=detail(s, case_id).etag, **lacking).body
    assert (back["state"], back["assignee_id"]) == ("assigned", s.actor(AGENT))
    notice = phone_notice(s, case_id)
    # The reviewer's point must be answered before the case can close.
    refused(s, AGENT, "POST", f"/service-cases/{case_id}/resolution", closing(notice), detail(s, case_id).etag, 409, "returned_work_pending")
    run(s, AGENT, "save_case_progress", case_id=case_id, etag=detail(s, case_id).etag, note="已補充原問題答覆", next_step="確認結案")
    resolve(s, case_id, notice)
    assert [row["action"] for row in context(s, case_id)["events"]] == ["started", "assigned", "progress", "returned", "progress", "met"]


def test_reclassifying_into_a_complaint_needs_an_independent_handler_again(scenario):  # noqa: F811
    s, profile = scenario
    case_id = open_case(s, profile["customer_id"], "billing", persona=MEMBER, contract_id=profile["contract_id"]).body["id"]
    assign(s, case_id, AGENT, "billing_queue")
    changed = run(s, AGENT, "save_case_progress", case_id=case_id, etag=detail(s, case_id).etag,
                  note="客戶表示不服處置", next_step="轉獨立處理", category="complaint").body
    assert (changed["category"], changed["assignee_id"], changed["state"]) == ("complaint", None, "triaged")
    refused(s, AGENT, "POST", f"/service-cases/{case_id}/resolution", closing(phone_notice(s, case_id)), detail(s, case_id).etag,
            403, "case_resolution_not_authorized")


def test_changing_the_category_or_joining_cannot_drop_an_unconfirmed_result(scenario):  # noqa: F811
    s, profile = scenario
    customer, contract = profile["customer_id"], {"contract_id": profile["contract_id"]}
    first = open_case(s, customer, "billing", persona=MEMBER, **contract).body
    for category, code in (("refund", "refund_outcome_pending"), ("technical", "technical_result_pending")):
        case_id = open_case(s, customer, category, **contract).body["id"]
        denied(s, AGENT, "save_case_progress", 409, code, case_id=case_id, etag=detail(s, case_id).etag,
               note="改列一般帳務", next_step="結案", category="billing")
    refund = open_case(s, customer, "refund", **contract).body["id"]
    denied(s, AGENT, "link_original_case", 409, "original_case_mismatch", case_id=refund, etag=detail(s, refund).etag,
           original_case_id=first["id"], reason_code="same_problem")
    complaint = open_case(s, customer, "complaint", **contract).body["id"]
    denied(s, AGENT, "save_case_progress", 403, "case_reclassification_not_authorized", case_id=complaint,
           etag=detail(s, complaint).etag, note="降為一般詢問", next_step="結案", category="other")
    assert stored(s, complaint).category == "complaint"


# ---- S14.1 ----------------------------------------------------------------------------


def test_replacement_adviser_takes_over_the_agreed_time(annual):  # noqa: F811
    s, slot = annual.s, annual.now + timedelta(days=1)
    annual.book("scheduled", slot)
    qualify(s, ANALYST, until=annual.now)
    qualify(s, "analyst-2", until=slot + timedelta(days=1))
    assign(s, annual.case_id, "analyst-2", "qualification_lapsed")
    annual.book("rescheduled", slot, persona="analyst-2", reason="原顧問資格失效")
    annual.move_to(slot)
    done = s.call("analyst-2", "POST", f"/service-cases/{annual.case_id}/fulfillments", completion(slot), etag=detail(s, annual.case_id).etag)
    assert done.body["performed_by"] == s.actor("analyst-2")
    assert annual.review()["history"][1]["appointment_at"] == annual.review()["history"][0]["appointment_at"]


def test_schedule_shows_the_duty_capacity_and_the_original_due_date(annual):  # noqa: F811
    s, case_id, slot = annual.s, annual.case_id, annual.now + timedelta(days=1)
    availability = s.service("M13", "service").review_availability

    def only(persona=AGENT, **query):
        page = run(s, persona, "list_service_schedule", query=query).body
        assert page["source_state"] == "complete" and page["missing_obligations"] == 0
        row, = page["items"]
        return row

    full = only(view="unscheduled")
    assert (full["case_id"], full["capacity"], full["open_slots"]) == (case_id, "exceeded", [])
    availability.slots.add((s.world.tenant_id, case_id, s.actor(ANALYST), slot))
    row = only(view="unscheduled")
    due = annual.review()["initial_due_at"]
    assert (row["capacity"], row["open_slots"], row["initial_due_at"], row["assignee_qualified"]) == ("open", [iso(slot)], due, True)
    assert row["contract_id"] and row["obligation_id"] and row["entitlement"]["used_count"] == 0
    annual.book("scheduled", slot)
    assert run(s, AGENT, "list_service_schedule", query={"view": "unscheduled"}).body["items"] == []
    booked = only()
    assert (booked["review_status"], booked["appointment_at"], booked["initial_due_at"]) == ("scheduled", iso(slot), due)
    assert only(ANALYST)["case_id"] == case_id  # The assigned adviser sees their own duty only.
    assert run(s, "analyst-2", "list_service_schedule").body["items"] == []
    denied_page = run(s, "sales", "list_service_schedule", expect=(403,))
    assert denied_page.body["code"] == "forbidden"


def test_schedule_never_reports_zero_when_the_source_is_down_or_behind(annual, monkeypatch):  # noqa: F811
    s = annual.s
    source = s.service("M13", "service").annual_review_source
    known = source.due(s.world.tenant_id, annual.now)
    assert len(known) == 1
    extra = (s.world.tenant_id, str(uuid4()), str(uuid4()), str(uuid4()))
    monkeypatch.setattr(source, "due", lambda tenant, at: (*known, extra))
    page = run(s, AGENT, "list_service_schedule").body
    assert (page["source_state"], page["missing_obligations"], len(page["items"])) == ("incomplete", 1, 1)

    def offline(tenant, at):
        raise OSError("synthetic outage")

    monkeypatch.setattr(source, "due", offline)
    page = run(s, AGENT, "list_service_schedule").body
    assert (page["source_state"], page["missing_obligations"], len(page["items"])) == ("unavailable", None, 1)


def test_one_adviser_cannot_hold_two_reviews_at_the_same_time(annual):  # noqa: F811
    s, slot = annual.s, annual.now + timedelta(days=1)
    state = s.world.modules["M13"].repository
    annual.book("scheduled", slot)
    other = replace(stored(s, annual.case_id), id=str(uuid4()), case_number="SC-OTHER")
    service = s.service("M13", "service")
    service.review_availability.slots.add((s.world.tenant_id, other.id, s.actor(ANALYST), slot))
    snapshot = state.snapshot()
    from modules.service_cases.domain import ConflictError
    with pytest.raises(ConflictError) as error:
        service._check_review_slot(snapshot, other, slot)
    assert error.value.code == "annual_slot_unavailable"


# ---- UC-14-E ----------------------------------------------------------------------------


def briefing(s, profile, research, **extra):
    return {"title": "合成會員投資展望說明會", "scheduled_at": iso(current_time()), "publication_id": research["publication_id"],
            "budget": {"amount": "3000", "currency": "TWD"},
            "participants": [{"customer_id": profile["customer_id"], "contract_id": profile["contract_id"]}], **extra}


def test_source_asset_cannot_replace_verified_activity_attendance(scenario):  # noqa: F811
    s, profile = scenario
    customer = profile["customer_id"]
    consent = _consent(s, customer, "marketing", "synthetic activity follow-up")
    body = {"customer_id": customer, "intake_channel": "web", "category": "other",
            "service_origin": "consented_event_followup", "contact_consent_id": consent,
            "original_content_asset_id": s.asset("合成來源附件").asset_id,
            "subject": "合成活動後聯絡", "description": "缺少活動識別", "priority": "normal"}
    refused(s, AGENT, "POST", "/service-cases", body, None, 409, "activity_attendance_unconfirmed")


def test_attendance_absence_and_willingness_are_three_separate_facts(scenario):  # noqa: F811
    s, profile = scenario
    customer, research, sales = profile["customer_id"], publish_research(s), sales_effects(s)
    plan = briefing(s, profile, research)
    denied(s, ANALYST, "create_service_activity", 403, "forbidden", **plan)
    denied(s, AGENT, "create_service_activity", 409, "activity_participant_not_entitled",
           **{**plan, "participants": [{"customer_id": str(uuid4()), "contract_id": profile["contract_id"]}]})
    denied(s, AGENT, "create_service_activity", 409, "publication_not_usable", **{**plan, "publication_id": str(uuid4())})
    made = run(s, AGENT, "create_service_activity", **plan)
    activity = made.body
    row, = activity["participants"]
    assert (row["attendance"], row["follow_up"], activity["attended_count"], activity["unknown_count"]) == ("unknown", "unknown", 0, 1)

    consent = _consent(s, customer, "marketing", "synthetic activity follow-up")
    follow = {"customer_id": customer, "intake_channel": "web", "category": "other", "service_origin": "consented_event_followup",
              "contact_consent_id": consent, "activity_id": activity["id"], "subject": "合成活動後聯絡", "description": "合成活動後續",
              "priority": "normal"}
    refused(s, AGENT, "POST", "/service-cases", follow, None, 409, "activity_attendance_unconfirmed")  # An invitation is not attendance.

    path = {"activity_id": activity["id"]}
    seen = {"customer_id": customer, "attendance": "attended", "follow_up": "declined", "evidence_asset_id": s.asset("合成簽到").asset_id,
            "reason": "依現場簽到"}
    denied(s, AGENT, "record_activity_attendance", 422, "evidence_not_found", path=path, etag=made.headers["ETag"],
           **{**seen, "evidence_asset_id": str(uuid4())})
    came = run(s, AGENT, "record_activity_attendance", path=path, etag=made.headers["ETag"], **seen)
    assert came.body["attended_count"] == 1
    refused(s, AGENT, "POST", "/service-cases", follow, None, 409, "service_contact_consent_required")  # Attending is not agreeing.
    assert sales_effects(s) == sales
    denied(s, AGENT, "record_activity_attendance", 412, "stale_version", path=path, etag=made.headers["ETag"], **seen)
    fixed = run(s, AGENT, "record_activity_attendance", path=path, etag=came.headers["ETag"],
                **{**seen, "follow_up": "granted", "contact_consent_id": consent, "reason": "補登客戶現場書面意願"})
    row, = fixed.body["participants"]
    assert [(old["attendance"], old["follow_up"], old["reason"]) for old in row["revisions"]] == [
        ("attended", "declined", "依現場簽到"), ("attended", "granted", "補登客戶現場書面意願")]
    case = s.call(AGENT, "POST", "/service-cases", follow).body
    assert context(s, case["id"])["activity"]["id"] == activity["id"]
    assert sales_effects(s) == sales
    listed = run(s, SUPERVISOR, "list_service_activities").body
    assert [row["id"] for row in listed["items"]] == [activity["id"]]


def test_unsuitable_activity_can_be_stopped_but_not_after_it_was_attended(scenario):  # noqa: F811
    s, profile = scenario
    research = publish_research(s)
    made = run(s, AGENT, "create_service_activity", **briefing(s, profile, research))
    path = {"activity_id": made.body["id"]}
    stopped = run(s, AGENT, "cancel_service_activity", path=path, etag=made.headers["ETag"], reason="素材引用錯誤")
    assert (stopped.body["state"], stopped.body["cancel_reason"]) == ("cancelled", "素材引用錯誤")
    seen = {"customer_id": profile["customer_id"], "attendance": "attended", "follow_up": "unknown",
            "evidence_asset_id": s.asset("合成簽到").asset_id, "reason": "x"}
    denied(s, AGENT, "record_activity_attendance", 409, "activity_cancelled", path=path, etag=stopped.headers["ETag"], **seen)
    held = run(s, AGENT, "create_service_activity", **briefing(s, profile, research))
    path = {"activity_id": held.body["id"]}
    came = run(s, AGENT, "record_activity_attendance", path=path, etag=held.headers["ETag"], **seen)
    denied(s, AGENT, "cancel_service_activity", 409, "activity_already_attended", path=path, etag=came.headers["ETag"], reason="x")


# ---- access ------------------------------------------------------------------------------


def test_only_the_supervisor_identity_carries_cost_access(scenario):  # noqa: F811
    s, _profile = scenario
    runtime = s.client.app.state.runtime
    assert staff_context(runtime, SUPERVISOR).scopes == {"service_cost:read"}
    assert not any(staff_context(runtime, persona).scopes for persona in (AGENT, ANALYST, REVIEWER, "finance-operator"))


def test_annual_booking_works_with_the_default_composition(diagnostic):  # noqa: F811
    from datetime import datetime
    with diagnostic["scenario"]() as (s, subject):
        now = datetime.fromisoformat(subject["as_of"])
        service = s.service("M13", "service")
        service._clock = lambda: now
        s.now = now
        qualify(s, ANALYST, until=now + timedelta(days=20))
        generate(s, "S06")
        row, = run(s, AGENT, "list_service_schedule").body["items"]
        to_adviser(s, row["case_id"])
        row, = run(s, AGENT, "list_service_schedule").body["items"]
        booked = run(s, AGENT, "update_annual_review", case_id=row["case_id"], etag=detail(s, row["case_id"]).etag,
                     action="scheduled", appointment_at=row["open_slots"][0])
        assert booked.body["status"] == "scheduled"
