"""History grants must survive the actual plugin, HTTP and service boundaries."""
from dataclasses import replace
from datetime import datetime, timedelta
from uuid import UUID
import csv
import json
from pathlib import Path

import pytest
import yaml
from fastapi.testclient import TestClient
from longhao_platform.synthetic_seed import assign_owner, onboard_customer, publish_research, seed_business_configuration
from modules.legendflow_delivery import plugin
from modules.legendflow_delivery.domain import wire_time
from modules.legendflow_delivery.http import ROUTES
from qa import test_ux_v4_member_portfolio as private
from qa.test_ux_v4_decision import CASES, action, identity, post_event
from qa.test_ux_v4_research import publish_decision
from tests.e2e.ux4_uat.test_bound_receipts import bound_event
from modules.legendflow_delivery.ports import HistoryGrant
from test_ux5_delivery_subflow_behavior import _auth, _send_signed_receipt, delivery_host
from test_ux5_host_composition import _Upstream, _configured, _deliver, _as, create_app
from test_ux5_persistent_composition import cluster, pg
from conftest import MEMBER_A, NOW, OPERATOR, PUBLICATION_X, REPORT_VERSION_X, TENANT, dispatch, seed_publication, set_entitlement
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
    assert seed.client.get(URL, headers=_auth("delivery-supervisor")).status_code == 200
    response = seed.client.get(url, headers=_auth("sales"))
    assert response.status_code == 200, response.json()
    row = response.json()["items"][0]
    assert row["customer_id"] == customer and row["adoption_status"] == "unknown"
    assert row["allowed_actions"] == [] and "receipts" not in row
    assert seed.client.get(URL, headers=_auth("sales")).status_code == 403
    assert seed.client.get(url, headers=_auth("sales-2")).status_code == 403
    assert seed.client.get(url + "&check_delivery_id=" + row["id"], headers=_auth("sales")).status_code == 403
    assign_owner(seed, customer, "sales-2")
    assert seed.client.get(url + "&cursor=" + row["id"], headers=_auth("sales")).status_code == 403
    assert seed.client.get(url, headers=_auth("sales-2")).status_code == 200


def test_adoption_comes_only_from_the_recipient_and_exact_published_version(delivery_host, monkeypatch):
    seed, _, _, config = delivery_host
    onboard_customer(seed, config, "member-a", "合成會員甲", "+886900008601")
    route, binding, event = bound_event(seed, monkeypatch)
    seed_business_configuration(seed)
    assign_owner(seed, str(binding.customer_id), "sales")
    accepted = post_event(seed.client, event)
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
    assert read()["read_at"] and read()["adoption_status"] == "unknown"
    path = f"{route}/decisions/{event['event_id']}/adoption-reports"
    version = seed.call("member-b", "GET", route).etag
    seed.call("member-a", "POST", path, {"adoption": "adopted"}, etag=version, expect=(404,))
    assert read()["adoption_status"] == "unknown"
    for status in ("adopted", "not_adopted"):
        version = seed.call("member-b", "POST", path, {"adoption": status}, etag=version).etag
        assert read()["adoption_status"] == status


def test_configured_history_scope(pg):
    upstream = _Upstream()
    for role in ("sales", "delivery_supervisor"):
        upstream.principals[role] = replace(upstream.principals["operator"], roles=frozenset({role}))
    runtime = _configured(pg.dsn, upstream)
    grant = HistoryGrant(tenant_id=TENANT, actor_id=OPERATOR, customer_id=MEMBER_A, role="sales",
                         valid_until=NOW + timedelta(minutes=1),
                         publications=((PUBLICATION_X, REPORT_VERSION_X, "adopted"),))

    class Source:
        is_fake = False
        current = grant

        def resolve(self, context, customer_id):
            return self.current

    source = Source()
    runtime.m09_host = replace(runtime.m09_host, history_authority=source)
    plugin.register(runtime)
    with TestClient(create_app(runtime)) as client:
        delivery_id, _ = _deliver(runtime.m09_host, client)
        params = {"customer_id": MEMBER_A}
        def read(role="sales", **query):
            return client.get(URL, headers=_as(role), params={**params, **query})

        assert read().json()["items"][0]["adoption_status"] == "adopted"
        for source.current in (None, replace(grant, actor_id=MEMBER_A), replace(grant, tenant_id=MEMBER_A),
                               replace(grant, valid_until=NOW), replace(grant, customer_id=OPERATOR)):
            assert read(cursor=delivery_id).status_code == 403
        source.current = replace(grant, role="delivery_supervisor", publications=())
        assert read("delivery_supervisor").json()["items"] == []
        source.current = replace(grant, role="delivery_supervisor")
        assert read("delivery_supervisor").json()["items"][0]["id"] == delivery_id
        assert read("delivery_supervisor", check_delivery_id=delivery_id).status_code == 403


def test_history_contract_roles_and_query():
    spec = yaml.safe_load(Path("api/openapi.yaml").read_text())
    operation = spec["paths"]["/deliveries"]["get"]
    catalog, = (row for row in json.loads(Path("api/operation-catalog.json").read_text())
                if row["operation_id"] == "list_deliveries")
    with Path("config/rbac-matrix.csv").open() as stream:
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
