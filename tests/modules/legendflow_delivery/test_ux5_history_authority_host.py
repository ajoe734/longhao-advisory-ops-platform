"""History grants must survive the actual plugin, HTTP and service boundaries."""
import csv
from datetime import datetime
import json
from pathlib import Path
from uuid import UUID

import pytest
import yaml

from conftest import NOW, dispatch, seed_publication, set_entitlement
from longhao_platform import synthetic_seed
from longhao_platform.synthetic_seed import assign_owner, onboard_customer, publish_research, seed_business_configuration
from longhao_platform.types import utc_now
from modules.legendflow_delivery.domain import wire_time
from modules.legendflow_delivery.http import ROUTES
from qa import test_ux_v4_member_portfolio as private
from qa.test_ux_v4_decision import CASES, action, event_from, identity, post_event
from qa.test_ux_v4_research import publish_decision
from qa.test_ux_v4_uat import DedicatedSeeder
from test_ux5_delivery_subflow_behavior import _auth, _send_signed_receipt, delivery_host  # noqa: F401
from test_ux5_remaining_delivery_flows import decision
from workers.tasks.legendflow_delivery.consumer import M09EventConsumer

URL = "/api/v1/deliveries"


def test_crm_assignment_required_on_each_request(delivery_host):
    seed, _, _, config = delivery_host
    customer = onboard_customer(seed, config, "member-a", "合成會員甲", "+886900008601")["customer_id"]
    publish_research(seed)
    url = f"{URL}?customer_id={customer}"
    assert seed.client.get(url, headers=_auth("sales")).status_code == 403
    seed_business_configuration(seed)
    assign_owner(seed, customer, "sales")
    # The same GET as DEV-15 G2, now with a real assignment in M10.
    supervisor = seed.client.get(URL, headers=_auth("delivery-supervisor"))
    assert supervisor.status_code == 200 and supervisor.json()["items"][0]["customer_id"] == customer
    response = seed.client.get(url, headers=_auth("sales"))
    assert response.status_code == 200, response.json()
    row = response.json()["items"][0]
    assert row["customer_id"] == customer and row["adoption_status"] == "unknown"
    assert row["allowed_actions"] == [] and "receipts" not in row
    assert seed.client.get(URL, headers=_auth("sales")).status_code == 403
    # After an identity switch on S08.1 even an assigned salesperson needs
    # an explicit customer. Preserve the public refusal and its reference.
    for query in ("?limit=50", "?customer_id=", "?publication_id=" + row["publication_id"]):
        denied = seed.client.get(URL + query, headers=_auth("sales"))
        assert denied.status_code == 403 and denied.json()["code"] == "forbidden"
        assert denied.json()["detail"] == "actor is not authorized for this operation"
        assert denied.json()["correlation_id"] and customer not in denied.text and row["id"] not in denied.text
    assert seed.client.get(url, headers=_auth("sales-2")).status_code == 403
    assert seed.client.get(url + "&check_delivery_id=" + row["id"], headers=_auth("sales")).status_code == 403
    assign_owner(seed, customer, "sales-2")
    assert seed.client.get(url + "&cursor=" + row["id"], headers=_auth("sales")).status_code == 403
    assert seed.client.get(url, headers=_auth("sales-2")).status_code == 200


def test_adoption_comes_only_from_the_recipient_and_exact_published_version(delivery_host, monkeypatch):
    seed, _, _, config = delivery_host
    onboard_customer(seed, config, "member-a", "合成會員甲", "+886900008601")
    # Maintenance changes the customer version. Bind the portfolio only
    # after assignment, so authorization covers the current profile.
    seed_business_configuration(seed)
    demo = DedicatedSeeder(seed.client, seed.world)
    with monkeypatch.context() as patch:
        patch.setattr(synthetic_seed, "SERVICE_CODE", private.SYNTHETIC_MEMBER_SERVICE_CODE)
        entry = onboard_customer(demo, synthetic_seed.seed_configuration(demo), "member-b", "合成會員乙", "+886900008602")
        assign_owner(seed, entry["customer_id"], "sales")
        route = private.workspace(entry)
        patch.setattr(private, "MEMBER", "member-b")
        consent = private.consent(seed, route, seed.call("member-b", "GET", route).etag)
    private.bind(seed, route, consent.etag, private.source_for(seed, entry))
    ref = seed.call("member-b", "GET", route).body["member_portfolio_ref"]
    binding = private.get_binding(seed, ref)
    event = event_from(seed.client, "member")
    event["portfolio"].update(portfolio_ref=ref, owner_ref=entry["customer_id"],
                              agent_ref=binding.agent_ref, agent_ref_version="1")
    proof = seed.asset("member decision", classification="customer_confidential", customer_id=entry["customer_id"])
    event.update(decided_at=wire_time(utc_now()), evidence=[{"asset_id": proof.asset_id, "sha256": proof.sha256}])
    accepted = post_event(seed.client, event)
    assert accepted.status_code == 202, accepted.json()
    case = seed.client.get(f"{CASES}/{accepted.json()['decision_case_id']}", headers=identity())
    assigned = action(seed.client, action(seed.client, action(seed.client, case, "take"), "supplement"),
                      "assign_research", actor="research-supervisor", analyst_id=seed.actor("analyst"))
    formal = publish_decision(seed.client, seed.world, assigned.json(), private.SYNTHETIC_MEMBER_SERVICE_CODE)
    publication, = (row for row in seed.call("service-agent", "GET", "/publications").body["items"]
                    if row["report_version_id"] == formal["id"])
    if seed.world.service("M02", "member_portfolio_consumer") is None:
        # Same external decision-input boundary as the M02 member subflow suite.
        private.decision_for(seed, binding, id=UUID(event["event_id"]),
                             decision_at=datetime.fromisoformat(event["decided_at"]), research_kind="supplemental",
                             report_version_id=UUID(formal["id"]), publication_id=UUID(publication["id"]),
                             published_at=datetime.fromisoformat(publication["published_at"]))
    url = f"/deliveries?customer_id={binding.customer_id}&publication_id={publication['id']}"

    def read():
        row, = seed.call("sales", "GET", url).body["items"]
        assert row["report_version_id"] == formal["id"]
        assert row["provider_message_ref"] is None and "receipts" not in row
        return row

    original, = seed.call("delivery-operator", "GET", url).body["items"]
    _send_signed_receipt(seed, original, provider_status="read")
    seen = read()
    assert seen["read_at"] and seen["adoption_status"] == "unknown"
    path = f"{route}/decisions/{event['event_id']}/adoption-reports"
    version = seed.call("member-b", "GET", route).etag
    seed.call("member-a", "POST", path, {"adoption": "adopted"}, etag=version, expect=(404,))
    assert read()["adoption_status"] == "unknown"
    for status in ("adopted", "not_adopted"):
        version = seed.call("member-b", "POST", path, {"adoption": status}, etag=version).etag
        assert read()["adoption_status"] == status


def test_service_receipt_and_scoped_original_are_distinct(m09, service_agent, operator):
    set_entitlement(m09)
    publication = seed_publication(m09)
    dispatch(m09)
    service = m09["service"]
    receipt, = service.list_deliveries(service_agent).data["items"]
    fields = {"purpose", "report_version_id", "link_check_available", "publication_state", "correction_publication_id"}
    assert fields.isdisjoint(receipt)
    assert "receipts" in receipt and "entitlement_id" in receipt
    for actor, scope in ((service_agent, {"customer_id": receipt["customer_id"]}),
                         (service_agent, {"publication_id": receipt["publication_id"]}), (operator, {})):
        scoped, = service.list_deliveries(actor, **scope).data["items"]
        actions = ["reconcile_delivery"] if actor == operator else []
        assert {key: value for key, value in scoped.items() if key not in fields} == {**receipt, "allowed_actions": actions}
        assert fields <= scoped.keys() and scoped["link_check_available"] is True
        assert scoped["report_version_id"] == publication.report_version_id
    checked, = service.list_deliveries(service_agent, check_delivery_id=receipt["id"]).data["items"]
    assert checked["link_status"] == "readable" and checked["link_checked_at"] == wire_time(NOW)
    assert checked["report_version_id"] == publication.report_version_id


def test_history_contract_roles_and_query():
    spec = yaml.safe_load(Path("api/openapi.yaml").read_text(encoding="utf-8"))
    operation = spec["paths"]["/deliveries"]["get"]
    catalog, = (row for row in json.loads(Path("api/operation-catalog.json").read_text(encoding="utf-8"))
                if row["operation_id"] == "list_deliveries")
    with Path("config/rbac-matrix.csv").open(encoding="utf-8") as stream:
        matrix, = (row for row in csv.DictReader(stream) if row["operation_id"] == "list_deliveries")
    assert ("GET", "/deliveries", operation["operationId"]) in ROUTES
    assert operation["operationId"] == matrix["operation_id"] == catalog["operation_id"]
    assert matrix["roles"].split("|") == catalog["roles"] == operation["x-allowed-roles"] == [
        "service_agent", "delivery_operator", "delivery_supervisor", "sales",
    ]
    assert {p["name"] for p in operation["parameters"] if p.get("in") == "query"} == {
        "state", "publication_id", "customer_id", "check_delivery_id",
    }


@pytest.mark.parametrize("kind", ["withdrawn", "corrected"])
def test_original_check_is_dated_and_audited(m09, operator, kind):
    set_entitlement(m09)
    seed_publication(m09)
    dispatch(m09)
    service = m09["service"]
    original, = service.list_deliveries(operator).data["items"]
    assert original["link_check_available"]
    m09["clock"].advance(15)
    assert M09EventConsumer(service.repository, service).consume(decision(kind)).status == "applied"
    row, = service.list_deliveries(operator, check_delivery_id=original["id"], as_of=NOW).data["items"]
    assert row["link_status"] == kind and row["link_checked_at"] == wire_time(m09["clock"]())
    audit = service.repository.snapshot().audit_events[-1]
    assert (audit.aggregate_id, audit.reason_code) == (original["id"], kind)


def test_entitlement_check_dates_rejection_not_the_list(m09, operator):
    set_entitlement(m09, state="terminated")
    seed_publication(m09)
    dispatch(m09)
    m09["clock"].advance(120)
    page = m09["service"].list_deliveries(operator).data
    row, = page["items"]
    assert row["state"] == "suppressed" and row["last_error_code"].startswith("entitlement_")
    assert row["entitlement_checked_at"] == wire_time(NOW) != page["as_of"]
