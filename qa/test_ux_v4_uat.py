"""UX4-UAT: one tenant, two members, three contracts, no network providers."""
from datetime import datetime, timezone

from longhao_platform import synthetic_seed as seed
from qa import test_ux_v4_member_portfolio as private
from qa import test_ux_v4_service as service
from qa import test_ux_v4_subscriptions as subscription
from qa.test_ux_v4_analytics import auth, index, live_period, read
from qa.test_ux_v4_subscriptions import platform as subscription_world


def fulfill_standard(s, customer):
    publication = seed.publish_research(s)
    ref = publication["publication_id"]
    case = service.open_case(s, customer["customer_id"], "research_question",
                             service_origin="contract_service", contract_id=customer["contract_id"],
                             publication_id=ref)
    case_id = case.body["id"]
    assigned = service.handoff(s, case_id, case.etag, "analyst", s.asset("UAT context").asset_id,
                               target=s.actor(service.ANALYST))
    receipt = s.call(service.ANALYST, "POST", f"/service-cases/{case_id}/fulfillments", {
        "occurred_at": seed.iso(datetime.now(timezone.utc)), "minutes_spent": 35,
        "outcome": "research_explained", "outcome_summary": "合成研究說明", "publication_id": ref,
    }, etag=assigned.etag).body
    assert receipt["report_version_id"] == publication["report_version_id"]
    assert receipt["contract_service_id"] == customer["contract_service_id"]
    signal, = s.call("member-a", "GET", "/member/feed").body["items"]
    delivery, = s.call("delivery-operator", "GET", "/deliveries").body["items"]
    assert signal["publication_id"] == delivery["publication_id"] == ref
    assert signal["body_sha256"] == delivery["content_sha256"]
    assert delivery["customer_id"] == customer["customer_id"]
    return delivery["id"]


def subscribe_model(world):
    s, _, _, customer = world
    refs = ["model-a", "model-b"]
    initial = subscription.model_checkout(world, refs)
    contract = subscription.check_and_accept(s, customer["customer_id"], initial)
    s.world.tick()
    application = initial["application_id"]
    path = f"{subscription.APPLICATIONS}/{application}"
    assert not s.call("member-a", "GET", path).body["entitlement"]["active_ids"]
    subscription.pay(s, customer["customer_id"], contract, application, "2400.00")
    result = s.call("member-a", "GET", path).body
    assert result["contract_state"] == "effective"
    assert result["legendflow"]["receipt"]["portfolio_refs"] == refs
    return contract


class DedicatedSeeder(seed.Seeder):
    """Use a distinct package code in the same synthetic tenant."""

    def call(self, persona, method, path, body=None, **kwargs):
        if method == "POST" and path == "/contract-packages":
            body = {**body, "package_code": "ADVISORY-PRIVATE"}
        return super().call(persona, method, path, body, **kwargs)


def bind_dedicated(s, monkeypatch):
    demo = DedicatedSeeder(s.client, s.world)
    with monkeypatch.context() as patch:
        patch.setattr(seed, "SERVICE_CODE", private.SYNTHETIC_MEMBER_SERVICE_CODE)
        entry = seed.onboard_customer(demo, seed.seed_configuration(demo), "member-b", "合成會員乙", "+886900008602")
        route = private.workspace(entry)
        initial = demo.call("member-b", "GET", route)
        patch.setattr(private, "MEMBER", "member-b")
        authorized = private.consent(demo, route, initial.etag)
    bound = private.bind(demo, route, authorized.etag, private.source_for(demo, entry))
    ref = demo.call("member-b", "GET", route).body["member_portfolio_ref"]
    binding = private.get_binding(demo, ref)
    # Synthetic decision input at the workspace boundary, not a delivery receipt.
    decision = private.decision_for(demo, binding, research_kind="supplemental")
    path = f"{route}/decisions/{decision.id}/adoption-reports"
    demo.call("member-a", "POST", path, {"adoption": "adopted"}, etag=bound.etag, expect=(404,))
    demo.call("member-b", "POST", path, {"adoption": "not_adopted"}, etag=bound.etag)
    result = demo.call("member-b", "GET", route).body
    assert result["adoption_reports"][0]["execution_evidence"] is None
    assert result["decisions"][0]["adoption_status"] == "not_adopted"
    return entry["contract_id"]


def test_three_contracts_and_scoped_drills(subscription_world, monkeypatch):
    s, _, _, customer = subscription_world
    delivery_id = fulfill_standard(s, customer)
    model = subscribe_model(subscription_world)
    dedicated = bind_dedicated(s, monkeypatch)
    assert len({customer["contract_id"], model, dedicated}) == 3
    s.world.tick()
    assert not s.world.failures

    actors = {
        "suitability-reviewer": ("eligible_match_rate", "recommendation_acceptance_rate"),
        "research-supervisor": ("signal_processing_time", "research_basis_completeness"),
        "delivery-operator": ("valid_delivery_rate", "unknown_resolution_time"),
        "sales-supervisor": ("same_source_upgrade_rate", "rule_conversion_rate", "renewal_rate"),
        "finance-operator": ("automatic_reconciliation_rate", "refund_completion_time"),
        "service-supervisor": ("service_cost_per_customer",),
        "internal-auditor": ("audit_evidence_time",),
    }
    query = live_period()
    records = {}
    for actor, names in actors.items():
        overview = read(s.client, "/metrics", actor, **query)
        query["as_of"] = overview["period"]["as_of"]
        for name in names:
            metric = index(overview)[name]
            assert metric["can_drill"]
            detail = read(s.client, f"/metrics/{name}/records", actor, **query)
            assert detail["source_version"] == metric["source_version"]
            assert detail["period"] == overview["period"]
            records[name] = detail["records"]
            print(name, metric["state"], len(records[name]))
            for row in records[name]:
                assert row["sources"] and all(ref["module"] != "MOCK" for ref in row["sources"])
    assert len(records) == 13
    assert any(ref["id"] == delivery_id for row in records["valid_delivery_rate"] for ref in row["sources"])
    assert any(ref["resource"] == "service_fulfillment"
               for row in records["service_cost_per_customer"] for ref in row["sources"])
    assert s.client.get("/api/v1/analytics/metrics/refund_completion_time/records",
                        headers=auth("marketing"), params=query).status_code == 403
