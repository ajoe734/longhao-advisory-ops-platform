"""UX4-UAT X1/X2. Run both routes, including UC-10 member isolation."""
from uuid import uuid4
from dataclasses import replace

import pytest
from fastapi.testclient import TestClient

from longhao_platform import synthetic_seed as seed
from longhao_platform.app import PlatformRuntime
from longhao_platform.contracts import PlatformConfig
from longhao_platform.http import create_app
from longhao_platform.synthetic_world import existing_world
from longhao_platform.types import utc_now
from modules.decision.research import SyntheticResearch
from modules.decision.synthetic import SyntheticMemberPortfolioLookup
from modules.subscriptions.service import Selection
from qa.test_ux_v4_decision import CASES, action, event_from, identity, post_event, sample_case
from qa.test_ux_v4_research import publish_decision


@pytest.mark.parametrize("kind", ["model", "member"])
def test_decision_to_individual_receipts(kind, monkeypatch):
    """Start at the M02 sync / M05 binding adapter boundary, use real publication and delivery."""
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
        review_id = assigned.json()["review_case_id"]
        case = s.call("analyst", "GET", f"/review-cases/{review_id}")
        assert case.body["assignee_id"] == s.actor("analyst")
        assert not s.call("service-agent", "GET", "/publications").body["items"]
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
        if kind == "member":
            inbox = s.service("M05", "delivery_decisions")
            decision = inbox.repository.read(lambda store: store.cases[assigned.json()["id"]])
            assert SyntheticResearch(world).find_shared(decision, utc_now()) == []
            version = world.modules["M07"].repository.snapshot().versions[tenant_id, formal["id"]]
            for asset_id in (version.report_asset_id, version.bundle_manifest_asset_id,
                             *version.evidence_snapshot_asset_ids):
                assert world.assets[asset_id].customer_id == owner.customer_id
                assert world.assets[asset_id].classification == "customer_confidential"
            assert not world.service("M07", "candidates").exists(tenant_id, version.source_candidate_id)
        assert not world.failures
