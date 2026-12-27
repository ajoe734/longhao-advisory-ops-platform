"""UX5-SERVICE through the published HTTP routes: contract shape, who may act, and what others can see.

The behaviour of each UC-14 subflow is asserted in tests/modules/service_cases/test_ux5_case_continuity.py
and test_ux5_service_subflow_behavior.py. Synthetic data and fake providers only.
"""
from dataclasses import replace
from datetime import timedelta
import json
from pathlib import Path
from uuid import uuid4

import pytest

from longhao_platform.synthetic_identities import PERSONAS_BY_KEY
from longhao_platform.synthetic_seed import iso, publish_research
from qa.test_ux_v4_service import (  # noqa: F401
    AGENT, ANALYST, MEMBER, REVIEWER, SUPERVISOR, auth, detail, open_case, scenario, schemas, validate,
)
from tests.modules.service_cases.test_ux5_crm_annual_lifecycle import diagnostic  # noqa: F401
from tests.modules.service_cases.test_ux5_service_subflow_behavior import (  # noqa: F401
    activity_costs, annual, assign, attended_service, current_time, m13,
)

ROOT = Path(__file__).resolve().parents[1]
CATALOG = {row["operation_id"]: row for row in json.loads((ROOT / "api/operation-catalog.json").read_text())}
NEW = (
    "list_service_schedule", "get_annual_review", "update_annual_review", "save_case_progress", "return_service_case",
    "link_original_case", "request_case_research", "correct_fulfillment_time", "get_service_costs", "list_service_activities",
    "create_service_activity", "record_activity_attendance", "cancel_service_activity",
)
OUTSIDERS = ("sales", "finance-operator", "analyst", MEMBER, "member-b", "refund-service")


def request(s, persona, method, path, body=None, *, etag=None, other_tenant=False):
    headers = auth(persona, other_tenant=other_tenant)
    if method == "POST":
        headers |= {"Idempotency-Key": f"qa-{uuid4()}", **({"If-Match": etag} if etag else {})}
    return s.client.request(method, "/api/v1" + path, json=body, headers=headers)


def business(s):
    return replace(m13(s), audit_events=[])


def activity_body(profile, research):
    return {"title": "合成會員投資展望說明會", "scheduled_at": iso(current_time()), "publication_id": research["publication_id"],
            "budget": {"amount": "3000", "currency": "TWD"},
            "participants": [{"customer_id": profile["customer_id"], "contract_id": profile["contract_id"]}]}


def body_for(operation, ids):
    return {
        "update_annual_review": {"action": "scheduled", "appointment_at": iso(current_time() + timedelta(days=1))},
        "save_case_progress": {"note": "合成事實", "next_step": "合成下一步"},
        "return_service_case": {"reason_code": "missing_evidence", "note": "合成缺漏"},
        "link_original_case": {"original_case_id": str(uuid4()), "reason_code": "same_problem"},
        "request_case_research": {"question": "合成問題", "scope": "合成範圍"},
        "correct_fulfillment_time": {"minutes_spent": 5, "reason": "合成理由"},
        "create_service_activity": ids["activity_body"],
        "record_activity_attendance": {"customer_id": ids["customer_id"], "attendance": "attended", "follow_up": "unknown",
                                       "evidence_asset_id": str(uuid4()), "reason": "x"},
        "cancel_service_activity": {"reason": "x"},
    }.get(operation)


def test_published_answers_match_the_contract(annual, schemas):  # noqa: F811
    s, case_id = annual.s, annual.case_id
    slot = annual.now + timedelta(days=1)
    s.service("M13", "service").review_availability.slots.add((s.world.tenant_id, case_id, s.actor(ANALYST), slot))
    page = s.call(AGENT, "GET", "/service-schedule?view=unscheduled")
    validate(schemas, "ServiceSchedulePage", page.body)
    row, = page.body["items"]
    booked = s.call(AGENT, "POST", f"/service-cases/{case_id}/annual-review", {
        "action": "scheduled", "appointment_at": row["open_slots"][0]}, etag=detail(s, case_id).etag)
    validate(schemas, "ServiceAnnualReview", booked.body)
    validate(schemas, "ServiceAnnualReview", s.call(ANALYST, "GET", f"/service-cases/{case_id}/annual-review").body)
    validate(schemas, "ServiceCase", detail(s, case_id).body)
    assert request(s, AGENT, "GET", "/service-schedule?view=everything").status_code == 422


def test_case_activity_and_cost_answers_match_the_contract(scenario, schemas):  # noqa: F811
    s, profile = scenario
    research = publish_research(s)
    made = s.call(AGENT, "POST", "/service-activities", activity_body(profile, research))
    validate(schemas, "ServiceActivity", made.body)
    seen = s.call(AGENT, "POST", f"/service-activities/{made.body['id']}/attendance", {
        "customer_id": profile["customer_id"], "attendance": "attended", "follow_up": "declined",
        "evidence_asset_id": s.asset("合成簽到").asset_id, "reason": "依現場簽到"}, etag=made.etag)
    validate(schemas, "ServiceActivity", seen.body)
    validate(schemas, "ServiceActivityPage", s.call(SUPERVISOR, "GET", "/service-activities").body)

    opened, row = attended_service(s, profile, research["publication_id"])
    activity_costs(s, row, amount=None, complete=False, budget="900", estimate="1100")
    costs = s.call(SUPERVISOR, "GET", f"/service-cases/{opened['id']}/costs").body
    validate(schemas, "ServiceCosts", costs)
    assert (costs["status"], costs["total"], costs["estimate"]) == ("estimated", None, "1160")
    assert s.call(SUPERVISOR, "GET", f"/service-cases/{opened['id']}/costs?revision={costs['revision']}").body == costs
    fixed = s.call(ANALYST, "POST", f"/service-cases/{opened['id']}/fulfillments/{row['id']}/corrections",
                   {"minutes_spent": 25, "reason": "扣除中斷"}, etag=detail(s, opened["id"]).etag)
    validate(schemas, "ServiceFulfillment", fixed.body)

    billing = open_case(s, profile["customer_id"], "billing", persona=MEMBER, contract_id=profile["contract_id"],
                        payment_id=profile["payment_id"]).body
    saved = s.call(AGENT, "POST", f"/service-cases/{billing['id']}/progress", {
        "note": "已核對原帳單", "next_step": "回覆客戶"}, etag=detail(s, billing["id"]).etag)
    validate(schemas, "ServiceCase", saved.body)
    case = detail(s, billing["id"], SUPERVISOR).body
    validate(schemas, "ServiceCase", case)
    assert case["context"]["progress"]["next_step"] == "回覆客戶"


def test_only_the_published_roles_can_use_each_new_operation(scenario):  # noqa: F811
    s, profile = scenario
    research = publish_research(s)
    activity = s.call(AGENT, "POST", "/service-activities", activity_body(profile, research))
    case_id = open_case(s, profile["customer_id"], "billing", contract_id=profile["contract_id"]).body["id"]
    done = s.call(AGENT, "POST", f"/service-cases/{case_id}/fulfillments", {
        "occurred_at": iso(current_time()), "minutes_spent": 10, "outcome": "request_addressed", "outcome_summary": "合成"},
        etag=detail(s, case_id).etag).body
    ids = {"case_id": case_id, "fulfillment_id": done["id"], "activity_id": activity.body["id"],
           "customer_id": profile["customer_id"], "activity_body": activity_body(profile, research)}
    before = business(s)
    checked = 0
    for operation in NEW:
        row = CATALOG[operation]
        path = row["path"].format_map(ids)
        etag = activity.etag if "activities" in path else detail(s, case_id).etag
        for persona in (*OUTSIDERS, AGENT, SUPERVISOR, REVIEWER):
            if PERSONAS_BY_KEY[persona].roles & set(row["roles"]):
                continue
            answer = request(s, persona, row["method"].upper(), path, body_for(operation, ids), etag=etag)
            assert answer.status_code == 403, (operation, persona, answer.status_code, answer.text)
            assert case_id not in answer.text and profile["customer_id"] not in answer.text
            checked += 1
    assert checked > 60 and business(s) == before


def test_an_unassigned_specialist_learns_nothing_about_the_case(scenario):  # noqa: F811
    s, profile = scenario
    case_id = open_case(s, profile["customer_id"], "billing", contract_id=profile["contract_id"]).body["id"]
    for method, suffix, body in (
        ("GET", "/annual-review", None), ("POST", "/progress", body_for("save_case_progress", {"activity_body": None, "customer_id": None})),
        ("POST", "/research-requests", {"question": "合成問題", "scope": "合成範圍"}),
    ):
        answers = [request(s, ANALYST, method, f"/service-cases/{target}{suffix}", body, etag='"1"') for target in (case_id, str(uuid4()))]
        assert answers[0].status_code == answers[1].status_code and answers[0].status_code in {403, 404}
        assert answers[0].json()["code"] == answers[1].json()["code"]


def test_other_tenants_and_members_see_none_of_it(scenario):  # noqa: F811
    s, profile = scenario
    activity = s.call(AGENT, "POST", "/service-activities", activity_body(profile, publish_research(s)))
    case = open_case(s, profile["customer_id"], "billing", persona=MEMBER, contract_id=profile["contract_id"]).body
    assert "context" not in case
    before = business(s)
    assert request(s, AGENT, "GET", "/service-activities", other_tenant=True).json()["items"] == []
    assert request(s, AGENT, "GET", "/service-schedule", other_tenant=True).json()["items"] == []
    for method, path, body, etag in (
        ("GET", f"/service-cases/{case['id']}/costs", None, None),
        ("GET", f"/service-cases/{case['id']}/annual-review", None, None),
        ("POST", f"/service-cases/{case['id']}/progress", {"note": "x", "next_step": "x"}, detail(s, case["id"]).etag),
        ("POST", f"/service-activities/{activity.body['id']}/cancellation", {"reason": "x"}, activity.etag),
    ):
        persona = SUPERVISOR if path.endswith("/costs") else AGENT
        assert request(s, persona, method, path, body, etag=etag, other_tenant=True).status_code == 404, path
    assert request(s, MEMBER, "GET", f"/service-cases/{case['id']}").status_code == 403
    assert business(s) == before


@pytest.mark.parametrize(("headers", "status"), [({}, 422), ({"Idempotency-Key": "qa-service-key"}, 428),
                                                 ({"Idempotency-Key": "qa-service-key", "If-Match": '"99"'}, 412)])
def test_a_command_without_its_key_or_version_changes_nothing(scenario, headers, status):  # noqa: F811
    s, profile = scenario
    case_id = open_case(s, profile["customer_id"], "billing").body["id"]
    before = business(s)
    answer = s.client.post(f"/api/v1/service-cases/{case_id}/progress", json={"note": "x", "next_step": "x"},
                           headers={**auth(AGENT), **headers})
    assert answer.status_code == status, answer.text
    assert business(s) == before


def test_a_lost_answer_is_confirmed_by_repeating_the_same_request(scenario):  # noqa: F811
    s, profile = scenario
    case_id = open_case(s, profile["customer_id"], "billing").body["id"]
    headers = {**auth(AGENT), "Idempotency-Key": f"qa-{uuid4()}", "If-Match": detail(s, case_id).etag}
    path, body = f"/api/v1/service-cases/{case_id}/progress", {"note": "已核對原帳單", "next_step": "回覆客戶"}
    first = s.client.post(path, json=body, headers=headers)
    after = business(s)
    again = s.client.post(path, json=body, headers=headers)
    assert (first.status_code, again.status_code) == (200, 200) and again.json() == first.json()
    assert again.headers["Idempotency-Replayed"] == "true" and business(s) == after
    changed = s.client.post(path, json={**body, "note": "另一個內容"}, headers=headers)
    assert (changed.status_code, changed.json()["code"]) == (409, "idempotency_conflict") and business(s) == after


def test_closing_shows_the_reason_and_the_costs_need_their_own_permission(scenario):  # noqa: F811
    s, profile = scenario
    case_id = open_case(s, profile["customer_id"], "billing", contract_id=profile["contract_id"]).body["id"]
    assign(s, case_id, AGENT, "billing_queue")
    s.call(SUPERVISOR, "POST", f"/service-cases/{case_id}/returns", {
        "reason_code": "missing_customer_answer", "note": "尚未回答客戶原問題"}, etag=detail(s, case_id).etag)
    held = request(s, AGENT, "GET", f"/service-cases/{case_id}")
    assert held.headers["X-Service-Closure-Block"] == "returned_work_pending"
    assert "resolve_service_case" not in held.json()["allowed_actions"]
    for persona in (AGENT, REVIEWER, ANALYST, "finance-operator"):
        assert request(s, persona, "GET", f"/service-cases/{case_id}/costs").status_code == 403
