"""Reconcile retained S05 events against current service and instruction facts."""
from dataclasses import replace
from datetime import timedelta

import pytest

from modules.crm.domain import new_id
from modules.crm.source_policy import RenewalFacts
from tests.modules.crm.test_ux5_opportunity_flows import NOW, desk


@pytest.mark.parametrize("change", ["declined", "termination", "activation", "activated"])
def test_retained_renewal_gets_one_update_without_a_new_signal(desk, change):
    signal = desk.signal("S05", service_ends_at=NOW + timedelta(days=14))
    contract = signal.current_contract_id
    first = RenewalFacts(signal.service_ends_at, "automatic", renewal_instruction="authorized")
    if change in ("activation", "activated"):
        desk.now = signal.service_ends_at + timedelta(minutes=1)
        first = replace(first, payment="settled", payment_id=new_id(), successor_contract_id=contract,
                        activation_missing=change == "activated")
    desk.feed.renewals[contract] = first
    prior, = desk.generate("S05")
    assert prior["reason"] == {"activation": "already_renewed", "activated": "paid_pending_activation"}.get(
        change, "automatic_renewal")
    desk.feed.rows.clear()
    assert not desk.generate("S05")
    if change == "declined":
        updated = replace(first, renewal_instruction="declined", mode="manual")
    elif change == "termination":
        updated = replace(first, termination_registered=True)
    else:
        updated = replace(first, activation_missing=not first.activation_missing)
    desk.feed.renewals[contract] = updated
    desk.now += timedelta(minutes=1)
    revised, = desk.generate("S05")
    assert revised["signal_id"] == prior["signal_id"] == signal.id
    assert revised["reason"] == {"activation": "paid_pending_activation", "activated": "already_renewed"}.get(
        change, "non_renewal_registered")
    assert revised["renewal"] == updated.wire()
    assert not desk.generate("S05")
    assert not desk.state.opportunities


def test_registered_decline_preserves_finance_then_activation_without_an_offer(desk):
    signal = desk.signal("S05", service_ends_at=NOW + timedelta(days=14))
    contract = signal.current_contract_id
    declined = RenewalFacts(signal.service_ends_at, "manual", renewal_instruction="declined")
    desk.feed.renewals[contract] = declined
    assert desk.generate("S05")[0]["reason"] == "non_renewal_registered"
    desk.feed.rows.clear()
    for status, reason, handler in [("failed", "payment_obstacle", "finance"),
                                    ("unknown", "payment_result_unknown", "finance"),
                                    ("settled", "paid_pending_activation", "contract_operations")]:
        payment = new_id()
        desk.now += timedelta(minutes=1)
        desk.feed.renewals[contract] = replace(declined, payment=status, payment_id=payment)
        current, = desk.generate("S05")
        assert (current["reason"], current["handler"], current["renewal"]["payment_id"]) == (reason, handler, payment)
        assert not desk.generate("S05")
        assert not desk.state.opportunities
