"""UC-03 acceptance over HTTP: published contract, tenant isolation and approval for the S03.2 routes.

The step-by-step flows are in tests/modules/matching/test_ux5_matching_subflow_behavior.py, the 1440x900
screen behavior in tests/modules/matching/ux5-clarification-case.test.mjs. All providers are synthetic.
"""
from dataclasses import replace
from datetime import datetime, timezone
from uuid import uuid4

import pytest

from modules.compliance.gate import MODEL_SIGNAL_SUBSCRIPTION
from qa.test_ux_v4_matching import (
    METRICS, OTHER_TENANT, REVIEWER, auth, authority, catalog, command, ready_profile, scenario, schema, staff_path, validated,
)


WORK = "/api/v1/portfolio-matching/work-items"


def judge(client, path, view, body, *, persona=REVIEWER, prefix="", key=None):
    return client.post(path + "/clarification", json=body, headers=auth(persona, prefix) | {
        "If-Match": view.headers["ETag"], "Idempotency-Key": key or str(uuid4())})


@pytest.fixture
def evaluated(scenario):
    """Two evaluations of member-a. The second one has no eligible model left."""
    client, world, summary = scenario
    customer = summary["customers"][0]
    inputs = world.service("M03", "matching_inputs")
    listings, offers = catalog(summary, datetime.now(timezone.utc))
    inputs.set_catalog(listings[:2], offers[:2])
    ready_profile(client, world, customer)
    world.tick()
    path = staff_path(customer)
    first = client.get(path, headers=auth(REVIEWER))
    assert first.json()["state"] == "eligible"
    inputs.set_catalog([replace(row, listing_version=2, risk_level="high") for row in listings[:2]],
                       [replace(row, listing_version=2) for row in offers[:2]])
    world.tick()
    second = client.get(path, headers=auth(REVIEWER))
    assert (second.json()["state"], second.json()["stale"]) == ("no_match", False)
    return client, world, customer, path, first, second


def test_every_new_response_follows_the_published_contract(evaluated, schema):
    client, world, customer, path, first, second = evaluated
    case = client.get(path + "/clarification", headers=auth(REVIEWER))
    record = validated(case, schema, "PortfolioMatchingClarification")
    assert record["customer_profile"]["risk_tolerance"] and len(record["requirements"]) == 2
    assert case.headers["ETag"] == second.headers["ETag"] and case.headers["Cache-Control"] == "no-store"
    versions = {"previous_version": first.json()["evaluation_version"], "current_version": second.json()["evaluation_version"]}
    impact = client.get(path + "/contract-impact", headers=auth(REVIEWER), params=versions)
    known = validated(impact, schema, "PortfolioMatchingContractImpact")
    assert known["status"] == "known"
    contract = known["other_contracts"]["items"][0]["id"]
    for body in ({"action": "explain", "reason": "合成說明"},
                 {"action": "propose_service_handling", "reason": "合成建議", "contract_id": contract,
                  "handling": "restrict_new_advice"},
                 {"action": "confirm_no_match", "reason": "合成確認"}):
        saved = judge(client, path, client.get(path, headers=auth(REVIEWER)), body)
        assert validated(saved, schema, "PortfolioMatchingClarification")["judgements"][0]["reason"] == body["reason"]
        assert saved.headers["Idempotency-Replayed"] == "false"
    metrics = client.get(METRICS, headers=auth(REVIEWER), params={"cohort": second.json()["cohort"]})
    assert validated(metrics, schema, "PortfolioMatchingMetrics")["no_match_reasons"] == [
        {"reason": "risk_outside_profile", "members": 1}]
    services = client.get(f"/api/v1/customers/{customer['customer_id']}/available-services", headers=auth("sales"))
    assert validated(services, schema, "CustomerAvailableServices")["state"] == "none"

    staff_notices = client.get(path + "/overdue-notices", headers=auth(REVIEWER))
    assert validated(staff_notices, schema, "PortfolioMatchingOverdueNotices") == {
        "customer_id": customer["customer_id"], "notices": []}
    member_notices = client.get("/api/v1/member/portfolio-matching/overdue-notices", headers=auth("member-a"))
    assert validated(member_notices, schema, "MemberPortfolioMatchingOverdueNotices") == {"notices": []}

    # An unknown impact follows its own closed schema and carries no list.
    world.service("M03", "matching").contract_links = None
    unknown = validated(client.get(path + "/contract-impact", headers=auth(REVIEWER), params=versions),
                        schema, "PortfolioMatchingContractImpact")
    assert (unknown["status"], unknown["reason"], unknown["affected_contracts"]) == ("unknown", "unavailable", None)


@pytest.mark.parametrize("body", [
    {}, {"action": "explain"}, {"action": "explain", "reason": ""}, {"action": "force_eligible", "reason": "x"},
    {"action": "explain", "reason": "x", "handling": "continue"}, {"action": "propose_service_handling", "reason": "x"},
    {"action": "propose_service_handling", "reason": "x", "contract_id": str(uuid4()), "handling": "sell"},
])
def test_the_published_request_and_the_route_refuse_the_same_bodies(evaluated, schema, body):
    client, world, _, path, _, second = evaluated
    request = schema.evolve(schema={"$ref": "#/components/schemas/PortfolioMatchingJudgementRequest"})
    before = world.modules["M03"].repository.snapshot().matching_workspaces
    assert not request.is_valid(body)
    assert judge(client, path, second, body).status_code == 422
    assert world.modules["M03"].repository.snapshot().matching_workspaces == before


def test_another_tenant_and_a_withdrawn_approval_read_and_write_nothing(evaluated, authority):
    client, world, customer, path, first, second = evaluated
    asked = judge(client, path, second, {"action": "request_correction", "reason": "合成更正理由"})
    item, = client.get(WORK, headers=auth("cms-operator")).json()["items"]
    assert (item["kind"], item["customer_id"], item["reason"]) == ("correction", customer["customer_id"], "合成更正理由")
    for persona in ("sales", "kyc-reviewer", "member-a"):
        assert client.get(WORK, headers=auth(persona)).status_code == 403
    second = client.get(path, headers=auth(REVIEWER))
    assert second.headers["ETag"] == asked.headers["ETag"]
    services = f"/api/v1/customers/{customer['customer_id']}/available-services"
    body = {"action": "confirm_no_match", "reason": "合成確認"}
    first_try = judge(client, path, second, body, key="confirm-once")
    assert first_try.status_code == 200
    before = world.modules["M03"].repository.snapshot().matching_workspaces

    def attempts(prefix=""):
        # The replay asks for a receipt that exists. It must be authorized again all the same.
        return [
            client.get(path + "/clarification", headers=auth(REVIEWER, prefix)),
            judge(client, path, second, body, prefix=prefix, key="confirm-once"),
            client.get(services, headers=auth("sales", prefix)),
            client.get(path + "/overdue-notices", headers=auth(REVIEWER, prefix)),
            client.get(WORK, headers=auth("cms-operator", prefix)),
        ]

    approval = authority.rows[MODEL_SIGNAL_SUBSCRIPTION]
    authority.rows[MODEL_SIGNAL_SUBSCRIPTION] = replace(approval, tenant_id=OTHER_TENANT)
    *refused, work = attempts("qa-other-tenant ")
    assert [row.status_code for row in refused] == [404] * 4
    assert work.status_code == 200 and work.json() == {"tenant_id": str(OTHER_TENANT), "items": []}
    assert [row.json()["code"] for row in attempts()] == ["COMPANY_CAPABILITY_NOT_APPROVED"] * 5
    authority.rows[MODEL_SIGNAL_SUBSCRIPTION] = approval
    assert [row.status_code for row in attempts("qa-disabled ")] == [403] * 5
    assert world.modules["M03"].repository.snapshot().matching_workspaces == before
    replay = judge(client, path, second, body, key="confirm-once")
    assert replay.headers["Idempotency-Replayed"] == "true" and replay.json() == first_try.json()
