from datetime import datetime, timedelta, timezone
from longhao_platform.synthetic_seed import iso
from qa.test_ux_v4_finance import approve_and_send, confirmed_callback, refund_body, send_callback
from tests.modules.ownership_pool.test_ux5_attribution_subflow_behavior import (
    WINDOWS, CHECKER, S01, SUPERVISOR, clock, claimed, desk, rule, rule_step, source_deal,
)

def now():
    return datetime.now(timezone.utc)


def code(response):
    return response.status_code, response.json().get("code")


def test_g06_crm_shows_the_new_maintenance_owner_after_a_handover(desk):
    desk.policy()
    customer = desk.customer()
    desk.lead(customer)
    row = next(row for row in desk.generate() if row["customer_id"] == customer)
    first = desk.assign(customer, "sales")
    desk.assign(customer, "sales-2", first.etag, previous_assignment_id=first.body["id"])
    case = desk.read(SUPERVISOR, f"/crm/opportunities/{row['opportunity_id']}/source-case")
    profile = desk.read("cms-operator", f"/customers/{customer}")
    assert (profile["maintenance_owner_id"], case["current_maintenance_owner_id"]) == (desk.actor("sales-2"),) * 2


def test_g14_a_partial_refund_after_termination_keeps_the_original_ruling(desk):
    deal = source_deal(desk)
    ruling, path = claimed(desk, deal)
    desk.call(SUPERVISOR, "POST", path, desk.ruling("approve", deal["seller"]), etag=ruling.etag)
    _closed, entries = desk.month_close(deal["business"])
    desk.terminate(deal)
    request = refund_body(desk, deal, 500, recognition=entries[0]["calculation"]["recognition_id"], earned=500)
    _path, refund, _key = approve_and_send(desk, request)
    send_callback(desk, confirmed_callback(desk, refund, 500)[0])
    desk.m10._clock = lambda: now() + timedelta(days=8)
    case = desk.read(SUPERVISOR, deal["opportunity"] + "/source-case")
    shown = case["conversion"]["state"], case["facilitator_id"], desk.cohorts()[0]["successes"]
    assert shown == ("approved", desk.actor(deal["seller"]), 1)
    assert case["refund_adjustment"]["refund_id"] == refund
    assert desk.cohorts()[0]["net_successes"] == 0


def test_g19_a_returned_draft_does_not_delay_the_corrected_one(desk, clock):
    draft = rule(desk, clock, 2, '"1"', after=timedelta(days=365))
    returned = rule_step(desk, CHECKER, "return", 2, draft.etag, reason="修訂")
    response = desk.send(SUPERVISOR, S01 + "/rules", {
        "action": "draft", "number": 3, "settings": {"maturity_days": 7, "minimum_sample": 3, "minimum_signals": 1, **WINDOWS},
        "effective_from": iso(clock.now + timedelta(days=1))}, returned.etag)
    assert response.status_code == 200, code(response)
