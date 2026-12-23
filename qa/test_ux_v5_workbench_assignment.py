"""S00.1 take-over and transfer: the worklist view and the module commands behind it.

Everything runs through the composed ASGI app. The worklist only describes the
existing commands, so each case also sends the command the shell would send.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import timedelta
from pathlib import Path
from threading import Barrier

import pytest
import yaml
from fastapi.testclient import TestClient

from longhao_platform import work_items
from longhao_platform.app import PlatformRuntime, SyntheticAuthenticator
from longhao_platform.contracts import PlatformConfig
from longhao_platform.http import create_app
from longhao_platform.synthetic_identities import PERSONAS_BY_KEY
from longhao_platform.synthetic_seed import Seeder, assign_owner, onboard_customer, publish_research, seed_configuration
from longhao_platform.synthetic_world import existing_world, latest_event
from modules.customer_identity_application.ports import VerifiedIdentity
from modules.service_cases.fulfillment import INVESTMENT, QualifiedHandler
from qa.test_ux_v4_people import frozen_report, signing_ready
from qa.test_ux_v4_research import CandidateReady, CandidateSeeder

ROOT = Path(__file__).resolve().parents[1]
OPERATIONS = {"assign_service_case", "assign_review_case", "change_people_work_item", "claim_pool_customer"}


class DualRole(SyntheticAuthenticator):
    """Adds two staff who hold both a supervisor role and the working role."""

    _principals = {
        **SyntheticAuthenticator._principals,
        "Bearer qa-service-lead": replace(PERSONAS_BY_KEY["service-supervisor"].principal(),
                                          roles=frozenset({"service_supervisor", "service_agent"})),
        "Bearer qa-research-lead": replace(PERSONAS_BY_KEY["analyst"].principal(),
                                           roles=frozenset({"research_supervisor", "analyst"})),
    }


@pytest.fixture
def seeder(monkeypatch):
    monkeypatch.setenv("LONGHAO_DECISION_SQLITE_PATH", ":memory:")
    runtime = PlatformRuntime.bootstrap(PlatformConfig(environment="test"), authenticator=DualRole())
    with TestClient(create_app(runtime)) as client:
        yield Seeder(client, existing_world(runtime))


def headers(actor):
    return {"Authorization": f"Bearer {actor}" if actor.startswith("qa-") else PERSONAS_BY_KEY[actor].authorization}


def work(s, actor, prefix):
    response = s.client.get("/api/v1/work-items", headers=headers(actor))
    assert response.status_code == 200, response.text
    return [row for row in response.json()["items"] if row["work_item_id"].startswith(prefix)]


def command(s, actor, path, body, version, key):
    return s.client.post("/api/v1" + path, json=body, headers={
        **headers(actor), "If-Match": f'"{version}"', "Idempotency-Key": key,
    })


def race(s, attempts):
    """Send every attempt at once with the version they all viewed."""
    barrier = Barrier(len(attempts))

    def send(attempt):
        barrier.wait()
        return command(s, *attempt)

    with ThreadPoolExecutor(len(attempts)) as pool:
        return list(pool.map(send, attempts))


def awards(s):
    conversions = s.world.modules["M10"].repository.snapshot().conversions
    entries = s.world.modules["M12"].repository.snapshot().entries
    return dict(conversions), dict(entries)


def test_every_source_states_support_or_a_reason():
    runtime = PlatformRuntime.bootstrap()
    names = {source.name for source in runtime.work_item_sources}
    rules, reasons = set(work_items._ASSIGNMENT_RULES), set(work_items._UNSUPPORTED_ASSIGNMENTS)
    assert rules.isdisjoint(reasons) and rules | reasons == names
    assert all(work_items._UNSUPPORTED_ASSIGNMENTS.values())
    # The shell may only name commands the contract already versions and deduplicates.
    published = {}
    for methods in yaml.safe_load((ROOT / "api/openapi.yaml").read_text())["paths"].values():
        for operation in methods.values():
            published[operation.get("operationId")] = [row.get("$ref", "") for row in operation.get("parameters", [])]
    for operation in OPERATIONS:
        assert any(ref.endswith("/IdempotencyKey") for ref in published[operation])
        assert any(ref.endswith("/IfMatch") for ref in published[operation])


@pytest.mark.parametrize("module, row", [
    ("M14", {"state": "open"}), ("M04", {"state": "open"}), ("M09", {"state": "unknown"}),
])
def test_sources_without_a_command_offer_nothing(module, row):
    source = work_items.DEFAULT_SOURCES[module]
    viewer = PERSONAS_BY_KEY["platform-admin"].principal()
    item, = work_items._assign(source, viewer)({"items": [{"id": "x", "tenant_id": "t", "allowed_actions": ["anything"], **row}]})
    assert item.assignment == work_items.WorkAssignment(work_items._UNSUPPORTED_ASSIGNMENTS[source.name])
    assert item.assignment.operation is None and item.assignment.offers == ()


def open_case(s, category):
    customer = onboard_customer(s, seed_configuration(s), "member-a", "合成標準會員甲", "+886900000101")["customer_id"]
    return s.call("service-agent", "POST", "/service-cases", {
        "customer_id": customer, "intake_channel": "web", "category": category, "subject": "合成客服受理",
        "description": "合成客服來源摘要", "priority": "normal",
    }).body


def hand_off(s, case, queue):
    return s.call("service-agent", "POST", f"/service-cases/{case['id']}/escalations", {
        "target_queue": queue, "reason_code": "synthetic_route", "due_at": (s.now + timedelta(days=1)).isoformat(),
        "minimum_necessary_context_asset_id": s.asset("合成交接案情").asset_id,
    }, etag=f'"{case["version"]}"').body


def test_general_case_take_over_has_one_winner(seeder):
    s = seeder
    case = open_case(s, "billing")
    path, before = f"/service-cases/{case['id']}/assignment", awards(s)
    lead, agent = s.actor("service-supervisor"), s.actor("service-agent")

    row, = work(s, "qa-service-lead", "support:")
    assert row["assignment"] == {
        "operation": "assign_service_case", "object_id": case["id"], "offers": ["take_over"],
        "condition": "一般客服案件的指派命令不核驗接手人資格，未提供轉派",
    }
    # A supervisor without the working role, and an agent without the command, see only the condition.
    for actor in ("service-supervisor", "service-agent"):
        row, = work(s, actor, "support:")
        assert row["assignment"]["operation"] is None and row["assignment"]["offers"] == [] and row["assignment"]["condition"]
    denied = command(s, "service-agent", path, {"assignee_id": agent, "reason_code": "self_assigned"}, case["version"], "agent-self-assign")
    assert denied.status_code == 403

    results = race(s, [
        ("qa-service-lead", path, {"assignee_id": lead, "reason_code": "self_assigned"}, case["version"], "lead-take-over"),
        ("service-supervisor", path, {"assignee_id": agent, "reason_code": "queue"}, case["version"], "supervisor-assign"),
    ])
    assert sorted(result.status_code for result in results) == [200, 412]
    winner = lead if results[0].status_code == 200 else agent
    current = s.call("service-supervisor", "GET", f"/service-cases/{case['id']}").body
    assert current["assignee_id"] == winner and current["version"] == case["version"] + 1

    row, = work(s, "qa-service-lead", "support:")
    assert row["assignee"] == winner and row["assigned_to_other"] is (winner != lead)
    assert row["assignment"]["offers"] == [] and "已有承辦人" in row["assignment"]["condition"]
    assert awards(s) == before


def test_repeated_take_over_is_recorded_once(seeder):
    s = seeder
    case = open_case(s, "billing")
    path = f"/service-cases/{case['id']}/assignment"
    body = {"assignee_id": s.actor("service-supervisor"), "reason_code": "self_assigned"}
    first, second = (command(s, "qa-service-lead", path, body, case["version"], "same-take-over") for _ in range(2))
    assert first.status_code == second.status_code == 200 and first.json() == second.json()
    assert second.headers["Idempotency-Replayed"] == "true"
    assert s.call("service-supervisor", "GET", f"/service-cases/{case['id']}").body["version"] == case["version"] + 1


def test_complaint_transfer_needs_a_qualified_person_and_keeps_the_previous_one(seeder):
    s = seeder
    case = open_case(s, "complaint")
    route = f"/service-cases/{case['id']}"
    reviewer, supervisor, agent = (s.actor(name) for name in ("compliance-reviewer", "service-supervisor", "service-agent"))
    row, = work(s, "service-supervisor", "support:")
    assert row["assignment"]["offers"] == [] and "交接至對應佇列" in row["assignment"]["condition"]
    early = command(s, "service-supervisor", route + "/assignment", {"assignee_id": reviewer, "reason_code": "early"},
                    case["version"], "before-handoff")
    assert early.status_code == 409

    pending = hand_off(s, case, "compliance")
    row, = work(s, "service-supervisor", "support:")
    detail = s.call("service-supervisor", "GET", route).body
    # M13 leaves the viewer out of a complaint's list, so the shell could never confirm their own take-over.
    assert detail["assignee_id"] is None and row["assignment"]["offers"] == ["transfer"]
    assert "投訴案件未提供接手" in row["assignment"]["condition"] and "不列入查看者本人" in row["assignment"]["condition"]
    assert [person["actor_id"] for person in detail["eligible_handlers"]] == [reviewer]
    refused = command(s, "service-supervisor", route + "/assignment", {"assignee_id": agent, "reason_code": "x"},
                      pending["version"], "not-qualified")
    assert refused.status_code == 403 and refused.json()["code"] == "case_assignee_not_eligible"

    moved = command(s, "service-supervisor", route + "/assignment", {"assignee_id": reviewer, "reason_code": "independent"},
                    pending["version"], "first-transfer")
    assert moved.status_code == 200 and moved.json()["first_response_due_at"] == case["first_response_due_at"]
    row, = work(s, "service-supervisor", "support:")
    assert row["assignee"] == reviewer and row["assigned_to_other"] and row["assignment"]["offers"] == ["transfer"]
    again = command(s, "service-supervisor", route + "/assignment", {"assignee_id": supervisor, "reason_code": "handover"},
                    moved.json()["version"], "second-transfer")
    assert again.status_code == 200
    stored = s.world.modules["M13"].repository.snapshot().cases[(s.world.tenant_id, case["id"])]
    assert stored.assignee_id == supervisor and stored.prior_assignees == {reviewer}


def test_investment_take_over_follows_the_original_list(seeder):
    s = seeder
    case = open_case(s, "research_question")
    route, supervisor = f"/service-cases/{case['id']}", s.actor("service-supervisor")
    pending = hand_off(s, case, "analyst")
    body = {"assignee_id": supervisor, "reason_code": "self_assigned"}

    def listed():
        row, = work(s, "service-supervisor", "support:")
        assert row["assignment"]["offers"] == ["take_over", "transfer"]
        return supervisor in [person["actor_id"] for person in s.call("service-supervisor", "GET", route).body["eligible_handlers"]]

    # The list the shell checks and the command agree, both without and with the qualification.
    assert not listed()
    refused = command(s, "service-supervisor", route + "/assignment", body, pending["version"], "unqualified-take-over")
    assert refused.status_code == 403 and refused.json()["code"] == "case_assignee_not_eligible"
    s.service("M13", "service_qualifications").register(s.world.tenant_id, QualifiedHandler(
        supervisor, "合成主管兼具投資資格", INVESTMENT, "synthetic-take-over", s.now + timedelta(days=1),
    ))
    assert listed()
    taken = command(s, "service-supervisor", route + "/assignment", body, pending["version"], "qualified-take-over")
    assert taken.status_code == 200 and taken.json()["assignee_id"] == supervisor
    row, = work(s, "service-supervisor", "support:")
    assert row["assigned_to_other"] is False and row["assignment"]["offers"] == ["transfer"]


@pytest.fixture
def pool(seeder):
    s = seeder
    policies = "/ownership/company-pool-policies"
    proposed = s.call("sales-supervisor", "POST", policies, {"lapse_days": 7, "departure_immediate": True})
    s.call("sales-supervisor-2", "POST", f"{policies}/{proposed.body['id']}/approval", {"decision": "approve"}, etag=proposed.etag)
    proof = s.asset("合成名單")
    s.service("M01", "identity_provider").register(proof.asset_id, VerifiedIdentity(
        "legendflow", "synthetic:pool", "https://legendflow.example.invalid", "longhao-ops",
        s.now, s.now + timedelta(days=30), "aal2", "合成名單", "pool@example.invalid", "+886900000001",
    ))
    customer = s.call("cms-operator", "POST", "/customers", {
        "external_system": "legendflow", "verified_identity_proof_ref": proof.asset_id,
        "display_name": "合成名單", "marketing_source_ref": "campaign:synthetic-2026q4",
    }).body["id"]
    assignment = assign_owner(s, customer, "sales-2")
    s.call("sales-supervisor", "POST", f"/ownership/assignments/{assignment}/release", {"reason_code": "handoff"}, etag='"1"')
    s.world.relay()
    assert not s.world.failures
    entry, = s.call("sales", "GET", "/ownership/company-pool").body["items"]
    return s, customer, entry


def test_pool_claim_race_names_one_owner_and_creates_no_award(pool):
    s, customer, entry = pool
    path, before = f"/ownership/pool-entries/{entry['id']}/claim", awards(s)
    row, = work(s, "sales", "crm:")
    assert row["assignment"]["operation"] == "claim_pool_customer" and row["assignment"]["object_id"] == entry["id"]
    assert row["assignment"]["offers"] == ["take_over"]
    supervisor, = work(s, "sales-supervisor", "crm:")
    assert supervisor["assignment"]["offers"] == [] and "只有業務本人可認領" in supervisor["assignment"]["condition"]
    marketing, = work(s, "marketing", "crm:")
    assert marketing["assignment"] == supervisor["assignment"]

    def body(actor):
        return {"salesperson_id": s.actor(actor), "first_contact_due_at": "2027-01-02T10:30:00+08:00", "reason_code": "pool_claim"}

    assert command(s, "sales-supervisor", path, body("sales-supervisor"), entry["version"], "supervisor-claim").status_code == 403
    actors = ["sales", "sales-2"]
    results = race(s, [(actor, path, body(actor), entry["version"], "claim-by-" + actor) for actor in actors])
    assert sorted(result.status_code for result in results) == [201, 412]
    index = [result.status_code for result in results].index(201)
    winner, loser = actors[index], actors[1 - index]
    assert results[index].json()["commission_entitlement_granted"] is False

    for actor in actors:
        row, = work(s, actor, "crm:")
        assert row["assignee"] == s.actor(winner) and row["assigned_to_other"] is (actor == loser)
        assert row["status"] == "completed" and row["assignment"]["offers"] == []
    again = command(s, winner, path, body(winner), entry["version"], "claim-by-" + winner)
    assert again.status_code == 201 and again.json()["id"] == results[index].json()["id"]
    late = command(s, loser, path, body(loser), entry["version"] + 1, "claim-again-by-" + loser)
    assert late.status_code == 409

    s.world.tick()
    assert not s.world.failures
    history = s.call("sales-supervisor", "GET", f"/customers/{customer}/ownership-history").body["items"]
    assert [row["salesperson_id"] for row in history if row["state"] == "active"] == [s.actor(winner)]
    assert any(row["salesperson_id"] == s.actor("sales-2") and row["valid_until"] for row in history)
    assert awards(s) == before


def test_claimed_customer_shows_its_owner_before_crm_consumes_the_event():
    item, = work_items.DEFAULT_SOURCES["M10"].project({"items": [{
        "id": "x", "tenant_id": "t", "customer_id": "c", "worklist": "company_pool", "state": "open",
        "action_type": "call", "allowed_actions": ["set_next_action"],
    }]})
    old = {"id": "old", "tenant_id": "t", "customer_id": "c", "entered_at": "2026-01-01", "claimed_by": "before"}
    entry = {"id": "new", "tenant_id": "t", "customer_id": "c", "entered_at": "2026-02-01", "claimed_by": "owner"}
    foreign = {**entry, "tenant_id": "other", "entered_at": "2026-03-01", "claimed_by": "foreign"}
    row, = work_items._with_pool_claims([item], {item.work_item_id: "c"}, [foreign, entry, old], "t")
    assert item.status == "in_progress" and row.public_view("viewer")["assigned_to_other"] is True
    assert row.assignee == "owner" and row.assignment.offers == () and "已有人認領" in row.assignment.condition


def test_pool_outage_keeps_crm_work_without_offering_a_claim(pool, monkeypatch):
    s, _customer, _entry = pool
    read_pages = work_items._read_source_pages

    async def outage(client, endpoint, *args, **kwargs):
        if endpoint == "/api/v1/ownership/company-pool":
            raise work_items.PlatformError(503, "WORK_ITEM_SOURCE_UNAVAILABLE")
        return await read_pages(client, endpoint, *args, **kwargs)

    monkeypatch.setattr(work_items, "_read_source_pages", outage)
    row, = work(s, "sales", "crm:")
    assert row["assignment"]["offers"] == [] and "暫時無法核對" in row["assignment"]["condition"]


def test_signing_transfer_requires_eligibility_and_keeps_history(seeder):
    s = seeder
    version, content, _etag = frozen_report(s)
    route, item = f"/people/work-items/{version}/actions", f"people-signing:{version}"
    row, = work(s, "research-supervisor", item)
    assert row["assignment"]["offers"] == [] and "沒有符合資格" in row["assignment"]["condition"]
    evidence = s.asset("合成改派證據").asset_id

    def assign(actor):
        return {"action": "assign", "assignee_id": s.actor(actor), "reason": "原承辦休假", "evidence_id": evidence}

    assert command(s, "research-supervisor", route, assign("analyst-2"), 1, "ineligible-signer").status_code == 409
    signing_ready(s, content["credential_id"])
    row, = work(s, "research-supervisor", item)
    assert row["assignment"]["offers"] == ["transfer"] and row["assignment"]["object_id"] == version
    signer, = work(s, "analyst-signer", item)
    assert signer["assignment"]["offers"] == [] and signer["assignment"]["condition"]
    assert command(s, "analyst-signer", route, assign("analyst-signer"), 1, "signer-self-assign").status_code == 403

    results = race(s, [("research-supervisor", route, assign("analyst-signer"), 1, f"transfer-{n}") for n in range(2)])
    assert sorted(result.status_code for result in results) == [200, 412]
    current, = [row for row in s.call("research-supervisor", "GET", "/people/work-items").body["items"]
                if row["report_version_id"] == version]
    assert [(event["previous_assignee_id"], event["assignee_id"], event["reason"]) for event in current["history"]] == [
        (None, s.actor("analyst-signer"), "原承辦休假")]
    row, = work(s, "research-supervisor", item)
    assert row["assignee"] == s.actor("analyst-signer")


def test_review_take_over_needs_both_roles_and_an_empty_case(seeder):
    s = seeder
    with pytest.raises(CandidateReady):
        publish_research(CandidateSeeder(s.client, s.world), instrument="2330")
    case = latest_event(s.world, "research.candidate_validated")["payload"]["review_case_id"]
    path = f"/review-cases/{case}/assignment"
    row, = work(s, "qa-research-lead", "research:")
    assert row["assignment"]["operation"] == "assign_review_case" and row["assignment"]["object_id"] == case
    assert row["assignment"]["offers"] == ["take_over"] and "不核驗接手人資格" in row["assignment"]["condition"]
    plain, = work(s, "analyst-2", "research:")
    assert plain["assignment"]["offers"] == [] and "只能由研究主管指派" in plain["assignment"]["condition"]
    mine = {"assignee_id": s.actor("analyst"), "reason_code": "self_assigned"}
    assert command(s, "analyst-2", path, mine, 1, "analyst-self-assign").status_code == 403
    assert command(s, "qa-research-lead", path, mine, 1, "lead-take-over").status_code == 200
    stale = command(s, "research-supervisor", path, {**mine, "assignee_id": s.actor("analyst-2")}, 1, "stale-assign")
    assert stale.status_code == 412
    row, = work(s, "qa-research-lead", "research:")
    assert row["assignee"] == s.actor("analyst") and row["assigned_to_other"] is False
    assert row["assignment"]["offers"] == [] and "已有承辦人" in row["assignment"]["condition"]
