"""UX4-UAT: one tenant, two members, three contracts, no network providers."""
from datetime import datetime, timezone
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from longhao_platform import synthetic_seed as seed
from longhao_platform.app import PlatformRuntime
from longhao_platform.contracts import PlatformConfig
from longhao_platform.http import create_app
from longhao_platform.synthetic_world import existing_world
from qa import test_ux_v4_audit as audit
from qa import test_ux_v4_member_portfolio as private
from qa import test_ux_v4_recovery as recovery
from qa import test_ux_v4_service as service
from qa import test_ux_v4_subscriptions as subscription
from qa.test_ux_v4_analytics import auth, index, live_period, read
from qa.test_ux_v4_compliance import CompanyAuthorityFixture


@pytest.fixture
def tenant():
    authority = CompanyAuthorityFixture()
    runtime = PlatformRuntime.bootstrap(PlatformConfig(environment="test"), company_approvals=authority)
    with TestClient(create_app(runtime)) as client:
        s = subscription.SubscriptionSeeder(client, existing_world(runtime))
        config = seed.seed_configuration(s)
        business = seed.seed_business_configuration(s)
        customer = seed.onboard_customer(s, config, "member-a", "合成會員甲", "+886900008601", salesperson="sales")
        seed.assign_owner(s, customer["customer_id"], "sales")
        yield (s, authority, config, customer), business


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


def recover_refund(s, refund_id, payment_id):
    path = f"/finance/refunds/{refund_id}"
    original = s.call("finance-operator", "GET", path)
    assert original.body["original_payment_id"] == payment_id
    approval = s.call("finance-checker", "POST", path + "/approval", {
        "decision": "approve", "reason_code": "synthetic_approval",
    }, etag=original.etag)
    provider = s.service("M14", "refund_provider")
    key = f"synthetic-uat:{refund_id}"
    provider.register(key, "timeout")
    attempt = s.call("refund-service", "POST", path + "/execution", {
        "approval_record_id": refund_id, "original_payment_id": payment_id,
        "provider_idempotency_key": key, "last_provider_status": "not_submitted",
    }, etag=approval.etag)
    assert attempt.body["state"] == "reconciliation_required"
    pending = recovery.get(s.client, "refund", refund_id, "finance-operator")
    assert pending.json()["related_id"] == payment_id
    lookup = recovery.act(s.client, "refund", pending, "finance-operator")
    assert lookup.json()["last_lookup"]["state"] == "unknown"
    callback = {
        "event_id": str(uuid4()), "refund_id": refund_id, "provider_refund_ref": "synthetic-uat-confirmed",
        "status": "confirmed", "amount": approval.body["approved_amount"],
        "provider_occurred_at": seed.iso(datetime.now(timezone.utc)),
        "evidence_asset_id": s.asset("synthetic UAT refund callback").asset_id,
    }
    for _ in range(2):
        s.call("payment-adapter", "POST", "/webhooks/refunds", callback,
               headers=s.webhook_headers("payment-provider-01"), expect=(202,))
    assert recovery.get(s.client, "refund", refund_id, "finance-operator").json()["state"] == "succeeded"
    assert provider.submit_calls == [key]


def seal_audit_sample(client):
    source = audit.source_event(client)
    plan = audit.post(client, "/plans", audit.plan_body(client, source))
    assert plan.status_code == 201
    path = "/plans/" + plan.json()["id"]
    approval = audit.post(client, path + "/approval", {"note": "合成範圍覆核"}, audit.REVIEWER, version=1)
    assert approval.status_code == 200
    sample = audit.post(client, path + "/samples", {
        "source_event_id": source["id"], "selection_reason": "合成控制抽樣", "collection_minutes": 32,
    }, version=2)
    assert sample.status_code == 201
    pack = audit.post(client, path + "/evidence-pack", {"note": "合成證據已封存"}, version=3)
    assert pack.status_code == 200
    return plan.json()["id"]


def test_three_contracts_and_scoped_drills(tenant, monkeypatch):
    subscription_world, business = tenant
    s, _, _, customer = subscription_world
    delivery_id = fulfill_standard(s, customer)
    month = seed.close_month(s, business)
    case = seed.service_case(s, customer, business, answer=True)
    finance = seed.finance_operations(s, customer, month, case)
    recover_refund(s, finance["refund_id"], customer["payment_id"])
    plan_id = seal_audit_sample(s.client)
    model = subscribe_model(subscription_world)
    dedicated = bind_dedicated(s, monkeypatch)
    assert len({customer["contract_id"], model, dedicated}) == 3
    s.world.tick()
    assert not s.world.failures

    actors = {
        "suitability-reviewer": ("eligible_match_rate", "recommendation_acceptance_rate"),
        "research-supervisor": ("signal_processing_time", "research_basis_completeness"),
        "delivery-operator": ("valid_delivery_rate",),
        "sales-supervisor": ("same_source_upgrade_rate", "rule_conversion_rate", "renewal_rate"),
        "finance-operator": ("automatic_reconciliation_rate", "refund_completion_time", "unknown_resolution_time"),
        "service-supervisor": ("service_cost_per_customer",),
        "internal-auditor": ("audit_evidence_time",),
    }
    query = live_period()
    records = {}
    complete = {"eligible_match_rate", "automatic_reconciliation_rate", "refund_completion_time",
                "unknown_resolution_time", "audit_evidence_time"}
    for actor, names in actors.items():
        overview = read(s.client, "/metrics", actor, **query)
        cutoff = query.setdefault("as_of", overview["period"]["as_of"])
        assert cutoff == overview["period"]["as_of"]
        for name in names:
            metric = index(overview)[name]
            assert metric["can_drill"]
            detail = read(s.client, f"/metrics/{name}/records", actor, **query)
            assert detail["source_version"] == metric["source_version"]
            assert detail["period"] == overview["period"]
            records[name] = detail["records"]
            if name in complete:
                assert metric["state"] == "complete" and records[name], name
            if name == "valid_delivery_rate":
                assert metric["pending"] == 1 and metric["numerator"] == "0"
            if name == "recommendation_acceptance_rate":
                assert metric["state"] == "segmented" and records[name]
            print(name, metric["state"], len(records[name]))
            for row in records[name]:
                assert row["sources"] and all(ref["module"] != "MOCK" for ref in row["sources"])
    assert len(records) == 13
    assert [r["id"] for r in records["audit_evidence_time"]] == [plan_id]
    assert len(records["unknown_resolution_time"]) == 1
    assert [r["id"] for r in records["automatic_reconciliation_rate"]] == [finance["settlement_import_id"]]
    assert [r["id"] for r in records["refund_completion_time"]] == [finance["refund_id"]]
    assert any(ref["module"] == "M10" for row in records["rule_conversion_rate"] for ref in row["sources"])
    assert any(ref["id"] == delivery_id for row in records["valid_delivery_rate"] for ref in row["sources"])
    assert any(ref["resource"] == "service_fulfillment"
               for row in records["service_cost_per_customer"] for ref in row["sources"])
    assert s.client.get("/api/v1/analytics/metrics/refund_completion_time/records",
                        headers=auth("marketing"), params=query).status_code == 403


@pytest.mark.parametrize("kind", ["model", "member"])
def test_decision_to_individual_receipts(kind, monkeypatch):
    """Start at the M02 sync / M05 binding adapter boundary, use real publication and delivery."""
    from dataclasses import replace
    from modules.decision.synthetic import SyntheticMemberPortfolioLookup
    from modules.subscriptions.service import Selection
    from qa.test_ux_v4_decision import CASES, action, event_from, identity, post_event, sample_case
    from qa.test_ux_v4_research import publish_decision

    monkeypatch.setenv("LONGHAO_DECISION_SQLITE_PATH", ":memory:")
    runtime = PlatformRuntime.bootstrap(PlatformConfig(environment="test"))
    world = existing_world(runtime)
    tenant_id = world.tenant_id
    with TestClient(create_app(runtime)) as client:
        s = seed.Seeder(client, world)
        config = seed.seed_configuration(s)
        customers = [seed.onboard_customer(s, config, f"member-{name}", f"合成會員{name}", f"+88690000871{i}")
                     for i, name in enumerate(("a", "b"))]
        state = world.modules["M02"].repository.snapshot()
        rights = {row.customer_id: row for row in state.entitlements.values()}
        if kind == "model":
            record = sample_case(client, kind)
            ref = record.json()["event"]["portfolio"]["portfolio_ref"]
            sync = s.service("M02", "subscriptions")
            for customer in customers:
                row = rights[customer["customer_id"]]
                application = state.contracts[tenant_id, row.contract_id].application_id
                features = state.contract_services[tenant_id, row.contract_service_id].features_snapshot
                sync.records[tenant_id, application] = Selection(
                    tenant_id, row.customer_id, application, "model_signal", str(uuid4()), (features,),
                    ({"portfolio_ref": ref, "offer_version": features["offer_version"]},), None, 1, None,
                )
                sync.legendflow.acknowledge(tenant_id, application, (row.id,), (ref,))
                sync.sync[tenant_id, application] = {
                    "state": "acknowledged", "receipt": sync.legendflow.lookup(tenant_id, application),
                }
            audience = set(rights)
        else:
            event = event_from(client, kind)
            intake = s.service("M05", "delivery_decisions").intake
            source = intake._member_lookup.lookup(tenant_id, event["portfolio"]["portfolio_ref"])
            owner = rights[customers[1]["customer_id"]]
            binding = replace(source, customer_id=owner.customer_id, entitlement_id=owner.id,
                              entitlement_version=owner.version)
            monkeypatch.setattr(intake, "_member_lookup", SyntheticMemberPortfolioLookup((binding,)))
            event["portfolio"]["owner_ref"] = owner.customer_id
            evidence = s.asset("member decision", classification="customer_confidential", customer_id=owner.customer_id)
            event["evidence"] = [{"asset_id": evidence.asset_id, "sha256": evidence.sha256}]
            accepted = post_event(client, event)
            assert accepted.status_code == 202, accepted.text
            record = client.get(f"{CASES}/{accepted.json()['decision_case_id']}", headers=identity())
            audience = {owner.customer_id}

        taken = action(client, record, "take")
        received = action(client, taken, "supplement")
        assigned = action(client, received, "assign_research", actor="research-supervisor",
                          analyst_id=s.actor("analyst"))
        assert assigned.status_code == 200, assigned.text
        formal = publish_decision(client, world, assigned.json(), seed.SERVICE_CODE)
        publication, = s.call("service-agent", "GET", "/publications").body["items"]
        assert publication["audience"]["kind"] == kind
        deliveries = s.call("service-agent", "GET", "/deliveries").body["items"]
        assert {row["customer_id"] for row in deliveries} == audience
        assert len(deliveries) == publication["recipient_count"] == len(audience)
        assert all(row["publication_id"] == publication["id"] and row["accepted_at"] for row in deliveries)
        for customer in customers:
            allowed = customer["customer_id"] in audience
            s.call(customer["member"], "GET", f"/member/reports/{formal['id']}/access",
                   expect=(200,) if allowed else (403,))
            feed = s.call(customer["member"], "GET", "/member/feed").body["items"]
            assert [row["publication_id"] for row in feed] == ([publication["id"]] if allowed else [])
        assert not world.failures
