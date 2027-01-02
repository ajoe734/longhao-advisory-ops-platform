"""History grants must survive the actual plugin, HTTP and service boundaries."""
from dataclasses import replace
from datetime import timedelta
import csv
import json
from pathlib import Path

from fastapi.testclient import TestClient
from longhao_platform.synthetic_seed import assign_owner, onboard_customer, publish_research, seed_business_configuration
from modules.legendflow_delivery import plugin
from modules.legendflow_delivery.ports import HistoryGrant
from test_ux5_delivery_subflow_behavior import _auth, delivery_host
from test_ux5_host_composition import _Upstream, _configured, _deliver, _as, create_app
from test_ux5_persistent_composition import cluster, pg
from conftest import MEMBER_A, NOW, OPERATOR, PUBLICATION_X, REPORT_VERSION_X, TENANT

URL = "/api/v1/deliveries"


def test_crm_assignment_required_on_each_request(delivery_host):
    seed, _, _, config = delivery_host
    customer = onboard_customer(seed, config, "member-a", "合成會員甲", "+886900008601")["customer_id"]
    publish_research(seed)
    url = f"{URL}?customer_id={customer}"
    assert seed.client.get(url, headers=_auth("sales")).status_code == 403
    seed_business_configuration(seed)
    assign_owner(seed, customer, "sales")
    response = seed.client.get(url, headers=_auth("sales"))
    assert response.status_code == 200, response.json()
    row = response.json()["items"][0]
    assert row["customer_id"] == customer and row["adoption_status"] == "unknown"
    assert row["allowed_actions"] == [] and "receipts" not in row
    assert seed.client.get(URL, headers=_auth("sales")).status_code == 403
    assert seed.client.get(url, headers=_auth("sales-2")).status_code == 403
    assert seed.client.get(url + "&check_delivery_id=" + row["id"], headers=_auth("sales")).status_code == 403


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
