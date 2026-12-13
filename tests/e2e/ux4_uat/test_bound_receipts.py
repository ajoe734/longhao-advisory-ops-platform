"""Exercise the real synthetic M02 read port, without substituting M05 bindings."""
from dataclasses import replace
from qa.test_ux_v4_decision import action, sample_case
from qa.test_ux_v4_research import publish_decision
from qa.test_ux_v4_uat import fulfill_standard, subscribe_model, subscription
from modules.pantheon_intake.domain import wire_time

from longhao_platform.types import utc_now
from qa import test_ux_v4_member_portfolio as private
from qa.test_ux_v4_decision import CASES, event_from, identity, post_event
from qa.test_ux_v4_uat import bind_dedicated, tenant


def bound_event(s, monkeypatch):
    contract = bind_dedicated(s, monkeypatch)
    route = f"{private.BASE}/{contract}"
    ref = s.call("member-b", "GET", route).body["member_portfolio_ref"]
    binding = private.get_binding(s, ref)
    assert binding and str(binding.member_id) == s.actor("member-b")
    event = event_from(s.client, "member")
    owner = str(binding.customer_id)
    event["portfolio"].update(portfolio_ref=ref, owner_ref=owner, agent_ref=binding.agent_ref,
                              agent_ref_version="1")
    event["decided_at"] = wire_time(utc_now())
    asset = s.asset("bound decision", classification="customer_confidential", customer_id=owner)
    event["evidence"] = [{"asset_id": asset.asset_id, "sha256": asset.sha256}]
    return route, binding, event


def test_bound_intake(tenant, monkeypatch):
    (s, *_), _ = tenant
    subscribe_model(tenant[0])
    route, binding, event = bound_event(s, monkeypatch)
    accepted = post_event(s.client, event)
    assert accepted.status_code == 202, accepted.text


def publish_and_check(s, record, service_code, recipient, other):
    taken = action(s.client, record, "take")
    received = action(s.client, taken, "supplement")
    assigned = action(s.client, received, "assign_research", actor="research-supervisor",
                      analyst_id=s.actor("analyst"))
    assert assigned.status_code == 200, assigned.text
    formal = publish_decision(s.client, s.world, assigned.json(), service_code)
    publications = s.call("service-agent", "GET", "/publications").body["items"]
    publication, = [p for p in publications if p["report_version_id"] == formal["id"]]
    assert publication["audience"]["kind"] == record.json()["event"]["portfolio"]["kind"]
    assert publication["recipient_count"] == 1
    deliveries = s.call("delivery-operator", "GET", "/deliveries").body["items"]
    receipt, = [r for r in deliveries if r["publication_id"] == publication["id"]]
    assert receipt["accepted_at"] and receipt["customer_id"] == recipient["customer_id"]
    for actor, expected in ((recipient["member"], 200), (other, 403)):
        s.call(actor, "GET", f"/member/reports/{formal['id']}/access", expect=(expected,))
        feed = s.call(actor, "GET", "/member/feed").body["items"]
        assert sum(row["publication_id"] == publication["id"] for row in feed) == int(expected == 200)
    return formal


def test_three_services_same_world(tenant, monkeypatch):
    platform, _ = tenant
    s, _, _, customer = platform
    fulfill_standard(s, customer)
    catalog = subscription.catalog

    def model_catalog(summary, now):
        listings, offers = catalog(summary, now)
        return tuple(tuple(replace(row, portfolio_ref="MODEL-SYN-01") if row.portfolio_ref == "model-a"
                           else row for row in rows) for rows in (listings, offers))

    with monkeypatch.context() as patch:
        patch.setattr(subscription, "catalog", model_catalog)
        subscribe_model(platform, refs=["MODEL-SYN-01", "model-b"])
    route, binding, event = bound_event(s, monkeypatch)
    publish_and_check(s, sample_case(s.client, "model"), subscription.MODEL_SIGNAL_SUBSCRIPTION, customer, "member-b")
    accepted = post_event(s.client, event)
    assert accepted.status_code == 202, accepted.text
    path = f"{CASES}/{accepted.json()['decision_case_id']}"
    assert s.client.get(path, headers=identity("analyst-2")).status_code in (403, 404)
    record = s.client.get(path, headers=identity())
    formal = publish_and_check(s, record, private.SYNTHETIC_MEMBER_SERVICE_CODE,
                               {"customer_id": str(binding.customer_id), "member": "member-b"}, "member-a")
    version = f"/report-versions/{formal['id']}"
    s.call("analyst", "GET", version)
    s.call("analyst-2", "GET", version, expect=(403, 404))
    current = s.call("member-b", "GET", route)
    with monkeypatch.context() as patch:
        patch.setattr(private, "MEMBER", "member-b")
        private.consent(s, route, current.etag, scopes=())
    assert private.get_binding(s, str(binding.member_portfolio_ref)) is None
    s.call("analyst", "GET", version, expect=(403, 404))
    assert not s.world.failures
