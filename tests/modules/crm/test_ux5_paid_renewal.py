"""UC-11-D/F. A self-service extension pays for one specific period."""
from datetime import timedelta

from tests.modules.ux5_subscription.test_ux5_subflow_behavior import (
    _advance_clock, _monthly_renewal, harness,
)


def test_paid_extension_retires_only_the_previous_period(harness, monkeypatch):
    h = harness
    customer, app, cid, terms = _monthly_renewal(h)
    tenant = h.world.tenant_id
    crm = h.service("M10", "service")
    first = next(e for e in h.m02_state().entitlements.values() if e.contract_id == cid)

    def offers():
        crm.sweep_worklists(tenant, as_of=h.now)
        rows = h.call("sales-supervisor", "GET", "/crm/worklists?limit=200&as_of=2099-01-01T00:00:00Z").body["items"]
        return [r["state"] for r in rows if r["customer_id"] == customer and r["action_type"] == "renewal_offer"]

    assert offers() == ["open"]
    h.call("member-a", "POST", f"/contracts/{cid}/amendments", terms, etag='"2"', expect=(201,))
    period = next(p for p in h.m02_state().contract_services.values()
                  if p.predecessor_service_id == first.contract_service_id)
    assert not period.auto_renew
    assert offers() == ["open"]
    assert crm.source_inputs.renewal(tenant, cid, first.id, h.now).successor_contract_id is None
    paid = h.pay_contract(customer, app, cid, total="1200.00", service_ids=(period.id,))
    _advance_clock(monkeypatch, h, period.starts_at - timedelta(microseconds=1))
    assert offers() == ["completed"]
    facts = crm.source_inputs.renewal(tenant, cid, first.id, h.now)
    assert facts.successor_contract_id == cid and facts.payment_id == paid["payment_id"]
    _advance_clock(monkeypatch, h, period.starts_at)
    h.world.tick()
    assert offers() == ["completed"]
    second = next(e for e in h.m02_state().entitlements.values() if e.contract_service_id == period.id)
    next_term = crm.source_inputs.renewal(tenant, cid, second.id, h.now)
    assert (next_term.successor_contract_id, next_term.payment, next_term.payment_id) == (None, "none", None)
