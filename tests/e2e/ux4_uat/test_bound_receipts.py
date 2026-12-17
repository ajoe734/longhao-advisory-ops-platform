"""Exercise the real synthetic M02 read port, without substituting M05 bindings."""
from dataclasses import replace
from datetime import datetime, timedelta
from uuid import uuid4

import pytest

from longhao_platform.types import utc_now
from modules.decision.source_authority import EventKey, SourceCondition
from modules.pantheon_intake.domain import wire_time
from qa import test_ux_v4_member_portfolio as private
from qa.test_ux_v4_decision import CASES, action, event_from, identity, post_event
from qa.test_ux_v4_research import publish_decision
from qa.test_ux_v4_uat import bind_dedicated, fulfill_standard, subscribe_model, subscription, tenant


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


@pytest.mark.parametrize("change", ["profile", "suspension"])
def test_bound_intake(tenant, monkeypatch, change):
    (s, authority, _, customer), _ = tenant
    for capability in subscription.CAPABILITIES:
        authority.approve(capability, subscription.CUSTOMER_DISPLAY, subscription.SERVICE_ACTIVATION)
    _, binding, event = bound_event(s, monkeypatch)
    accepted = post_event(s.client, event)
    assert accepted.status_code == 202, accepted.text
    ref = str(binding.member_portfolio_ref)
    lookup = s.service("M05", "delivery_decisions").intake._member_lookup
    assert lookup.lookup(str(uuid4()), ref) is None
    current = lookup.lookup(s.world.tenant_id, ref)
    assert current.effective_from == binding.bound_at
    assert current.effective_until == min(binding.entitlement_valid_until, binding.source_valid_until)
    assert not current.usable_at(binding.bound_at, current.effective_until)
    assert current.authorization_id == str(binding.authorization_id)
    assert current.entitlement_id == str(binding.entitlement_id)
    assert current.profile_version == binding.profile_version

    def rejected(code, **updates):
        response = post_event(s.client, dict(event, event_id=str(uuid4()), **updates))
        assert response.status_code == 409 and response.json()["code"] == "DECISION_MEMBER_BINDING_" + code

    rejected("INACTIVE", decided_at=wire_time(binding.bound_at - timedelta(microseconds=1)))
    for field, value in (("owner_ref", customer["customer_id"]), ("agent_ref", "unknown"),
                         ("agent_ref_version", "2"), ("portfolio_ref", "unregistered-demo")):
        rejected("MISSING" if field == "portfolio_ref" else "MISMATCH",
                 portfolio={**event["portfolio"], field: value})
    path = f"{CASES}/{accepted.json()['decision_case_id']}"
    opened = action(s.client, s.client.get(path, headers=identity()), "take")
    assert opened.status_code == 200
    if change == "profile":
        profile = f"/customers/{binding.customer_id}"
        before = s.call("cms-operator", "GET", profile)
        s.call("cms-operator", "PATCH", profile, {"display_name": "合成更新乙"}, etag=before.etag)
    else:
        s.call("contract-supervisor", "POST", f"/entitlements/{binding.entitlement_id}/suspension", {
            "reason_code": "synthetic_check", "evidence_ref": s.asset("UAT suspension").asset_id,
        }, etag=f'"{binding.entitlement_version}"')
    assert private.get_binding(s, ref) is None
    rejected("MISSING")
    blocked = action(s.client, opened, "supplement")
    # The active-only port cannot distinguish suspension from a profile edit.
    assert blocked.status_code == 409 and blocked.json()["code"] == "DECISION_MEMBER_BINDING_MISSING"
    persisted = s.client.get(path, headers=identity()).json()
    assert persisted["source_block"]["reason_code"] == "DECISION_MEMBER_BINDING_MISSING"
    assert persisted["source_block"]["resolved_at"] is None


def test_bound_withdrawal_needs_a_dated_authority_notice(tenant, monkeypatch):
    """The synthetic notice uses M02's receipt. Its active-only port supplies no cause."""
    (s, authority, _, _), _ = tenant
    for capability in subscription.CAPABILITIES:
        authority.approve(capability, subscription.CUSTOMER_DISPLAY, subscription.SERVICE_ACTIVATION)
    route, binding, event = bound_event(s, monkeypatch)
    accepted = post_event(s.client, event)
    path = f"{CASES}/{accepted.json()['decision_case_id']}"
    current = s.call("member-b", "GET", route)
    with monkeypatch.context() as patch:
        patch.setattr(private, "MEMBER", "member-b")
        private.consent(s, route, current.etag, scopes=())
    assert private.get_binding(s, str(binding.member_portfolio_ref)) is None
    record = s.client.get(path, headers=identity())
    assert action(s.client, record, "take").json()["code"] == "DECISION_MEMBER_BINDING_MISSING"
    pending = s.client.get(path, headers=identity())
    assert pending.json()["source_block"]["source_time"] is None

    # Explicit fixture for the unavailable M02 -> M05 status feed. Only use
    # the member-authorized response. No M02 storage access from the consumer.
    workspace = s.call("member-b", "GET", route).body
    withdrawal = workspace["authorization_history"][-1]
    assert withdrawal["scopes"] == [] and withdrawal["version"] > binding.authorization_version
    assert withdrawal["member_id"] == str(binding.member_id)
    assert workspace["member_portfolio_ref"] == event["portfolio"]["portfolio_ref"]
    key = EventKey(s.world.tenant_id, **event["portfolio"], event_id=event["event_id"],
                   event_version=event["event_version"])
    at = datetime.fromisoformat(withdrawal["recorded_at"])
    provider = s.service("M05", "delivery_decisions").intake.source_authority
    provider.conditions[key] = SourceCondition(key, "withdrawn", withdrawal["version"], at)
    assert action(s.client, pending, "take").json()["code"] == "DECISION_SOURCE_WITHDRAWN"
    closed = s.client.get(path, headers=identity()).json()
    assert closed["state"] == "source_withdrawn" and not closed["allowed_actions"]
    assert closed["source_block"]["source_time"] == wire_time(at)
    assert closed["source_block"]["source_version"] == withdrawal["version"]
    assert closed["source_history"] == [pending.json()["source_block"]]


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
    model = post_event(s.client, event_from(s.client, "model"))
    assert model.status_code == 202, model.text
    model_case = s.client.get(f"{CASES}/{model.json()['decision_case_id']}", headers=identity())
    publish_and_check(s, model_case, subscription.MODEL_SIGNAL_SUBSCRIPTION, customer, "member-b")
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
