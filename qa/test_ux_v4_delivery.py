"""UC07/08/10 • production handlers, in-process synthetic provider boundaries."""
from dataclasses import replace
from types import SimpleNamespace
from uuid import uuid4

from longhao_platform.synthetic_seed import Seeder, onboard_customer, publish_research, seed_configuration
from modules.decision.synthetic import SyntheticMemberPortfolioLookup
from modules.publication.audience import resolve_signed_audience
from modules.subscriptions.service import Selection
from qa.test_ux_v4_decision import CASES, action, event_from, identity, platform, post_event, sample_case


def test_one_verified_publication_two_independent_deliveries(platform):
    client, world = platform
    seed = Seeder(client, world)
    config = seed_configuration(seed)
    customers = [
        onboard_customer(seed, config, f"member-{name}", f"合成會員{name}", f"+88690000860{index}")
        for index, name in enumerate(("a", "b"), 1)
    ]
    result = publish_research(seed)
    world.tick()
    publication_id = result["publication_id"]
    assert publication_id
    items = client.get("/api/v1/publications", headers=identity("service-agent")).json()["items"]
    publication, = items
    assert publication["id"] == publication_id and publication["recipient_count"] == 2
    assert publication["audience"]["kind"] == "research"
    assert len(publication["audience"]["snapshot_sha256"]) == 64
    assert client.get("/api/v1/deliveries", headers=identity("member-a")).status_code == 403
    deliveries = client.get("/api/v1/deliveries", headers=identity("service-agent")).json()["items"]
    assert {d["customer_id"] for d in deliveries} == {c["customer_id"] for c in customers}
    assert len({d["id"] for d in deliveries}) == len(deliveries) == 2
    assert all(d["publication_id"] == publication_id and d["accepted_at"] for d in deliveries)
    access = f"/api/v1/member/reports/{publication['report_version_id']}/access"
    for customer in customers:
        assert client.get(access, headers=identity(customer["member"])).status_code == 200
    assert client.get(f"/api/v1/member/reports/{uuid4()}/access", headers=identity("member-a")).status_code == 403
    blocked = next(row for row in deliveries if row["customer_id"] == customers[0]["customer_id"])
    def revoke(state):
        state.entitlements[world.tenant_id, blocked["entitlement_id"]].status = "suspended"
    world.modules["M02"].repository.atomic(revoke)
    assert client.get(access, headers=identity("member-a")).status_code == 403
    assert client.get(access, headers=identity("member-b")).status_code == 200
    assert client.get("/api/v1/member/feed", headers=identity("member-a")).json()["items"] == []


def test_decision_subscriber_cut_and_exclusive_owner(platform):
    client, world = platform
    tenant = world.tenant_id
    seed = Seeder(client, world)
    config = seed_configuration(seed)
    subscriptions = world.service("M02", "subscriptions")
    inbox = world.service("M05", "delivery_decisions")
    # Synthetic M02 sync receipts for two model subscribers.
    model = action(client, action(client, sample_case(client, "model"), "take"), "supplement").json()
    ref = model["event"]["portfolio"]["portfolio_ref"]
    rows = []
    for index, name in enumerate(("a", "b"), 1):
        customer = onboard_customer(seed, config, f"member-{name}", f"合成會員{name}", f"+88690000862{index}")
        state = world.modules["M02"].repository.snapshot()
        row, = [x for x in state.entitlements.values() if x.customer_id == customer["customer_id"]]
        rows.append(row)
        app_id = state.contracts[tenant, row.contract_id].application_id
        service = state.contract_services[tenant, row.contract_service_id]
        selection = Selection(tenant, row.customer_id, app_id, "model_signal", str(uuid4()),
                              (service.features_snapshot,), ({"portfolio_ref": ref,
                              "offer_version": service.features_snapshot["offer_version"]},), None, 1, None)
        subscriptions.records[tenant, app_id] = selection
        subscriptions.legendflow.acknowledge(tenant, app_id, (row.id,), (ref,))
        subscriptions.sync[tenant, app_id] = {"state": "acknowledged", "receipt": subscriptions.legendflow.lookup(tenant, app_id)}

    def report(case):
        event = case["event"]
        return SimpleNamespace(source_candidate_id=case["candidate_id"], audience_policy={
            "service_codes": ["RESEARCH_ACCESS"], "audience_policy_sha256": "a" * 64,
        }, decision_scope={
            "decision_case_id": case["id"], "event_id": event["event_id"], "event_sha256": event["payload_sha256"],
            "portfolio_kind": event["portfolio"]["kind"], "portfolio_ref": event["portfolio"]["portfolio_ref"],
            "instrument": event["instrument"],
        })

    snapshot = resolve_signed_audience(world, report(model))
    assert {c.customer_id for c in snapshot.candidates if c.eligible} == {r.customer_id for r in rows}
    first = rows[0]
    def suspend(state):
        item = state.entitlements[tenant, first.id]
        item.status = "suspended"
        item.version += 1
    world.modules["M02"].repository.atomic(suspend)
    current = resolve_signed_audience(world, report(model))
    assert [c.customer_id for c in current.candidates if c.eligible] == [rows[1].customer_id]
    assert [c.reason_code for c in current.candidates if not c.eligible] == ["entitlement_not_active"]
    assert all(c.eligible for c in snapshot.candidates)
    subscriptions.sync.clear()
    assert not resolve_signed_audience(world, report(model)).candidates

    # Supply a new authorized source through the signed intake adapter.
    event = event_from(client, "member")
    original = inbox.intake._member_lookup.lookup(tenant, event["portfolio"]["portfolio_ref"])
    owner = rows[1]
    binding = replace(original, customer_id=owner.customer_id, entitlement_id=owner.id, entitlement_version=owner.version)
    inbox.intake._member_lookup = SyntheticMemberPortfolioLookup((binding,))
    event["portfolio"]["owner_ref"] = owner.customer_id
    asset = world.register_asset("member delivery", classification="customer_confidential", customer_id=owner.customer_id)
    event["evidence"] = [{"asset_id": asset.asset_id, "sha256": asset.sha256}]
    accepted = post_event(client, event)
    assert accepted.status_code == 202, accepted.text
    received = client.get(f"{CASES}/{accepted.json()['decision_case_id']}", headers=identity())
    personal = action(client, action(client, received, "take"), "supplement").json()
    exclusive = resolve_signed_audience(world, report(personal))
    assert [c.customer_id for c in exclusive.candidates] == [binding.customer_id]
    inbox.intake._member_lookup = SyntheticMemberPortfolioLookup(())
    assert resolve_signed_audience(world, report(personal)) is None
