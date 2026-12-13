"""Exercise the real synthetic M02 read port, without substituting M05 bindings."""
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
    from qa.test_ux_v4_uat import subscribe_model
    subscribe_model(tenant[0])
    route, binding, event = bound_event(s, monkeypatch)
    accepted = post_event(s.client, event)
    assert accepted.status_code == 202, accepted.text
