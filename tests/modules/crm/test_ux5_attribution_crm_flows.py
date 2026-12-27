from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest

from longhao_platform import synthetic_seed
from longhao_platform.synthetic_seed import iso, onboard_customer, seed_business_configuration, seed_configuration
from qa.test_ux_v4_finance import approve_and_send, confirmed_callback, refund_body, send_callback
from tests.modules.ownership_pool.test_ux5_attribution_subflow_behavior import (
    WINDOWS, CHECKER, S01, SUPERVISOR, clock, claimed, desk, enact, rule, rule_step, source_deal,
)

ANNUAL = ("member-a", "合成客戶甲", "+886900000101")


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


def lapsed(desk):
    """公司名單中的客戶，唯一的月費已於十天前結束"""
    desk.policy()
    customer = desk.customer()
    desk.contract_event(customer, now() - timedelta(days=40), now() - timedelta(days=10))
    return customer


def followed(desk, monkeypatch):
    """業務甲已面談並成交，尚未提出歸因"""
    configuration, business = seed_configuration(desk), seed_business_configuration(desk)
    monkeypatch.setattr(synthetic_seed, "_claim_conversion", lambda *args: {})
    deal = onboard_customer(desk, configuration, *ANNUAL, salesperson="sales")
    return deal, business, f"/crm/opportunities/{deal['opportunity_id']}"


def claim(desk, actor, deal, path):
    return desk.send(actor, path + "/conversion-claims", desk.claim_body(actor, deal, deal["sales_activity_id"]),
                     desk.call("sales", "GET", path).etag)


def decide(desk, response, body):
    return desk.send(SUPERVISOR, f"/crm/conversions/{response.json()['id']}/decision", body, response.headers["ETag"])


def test_g10_nobody_is_credited_with_a_colleagues_evidence(desk, monkeypatch):
    deal, _business, path = followed(desk, monkeypatch)
    response = decide(desk, claim(desk, "sales-2", deal, path), desk.ruling("approve", "sales-2"))
    assert code(response) == (422, "evidence_insufficient")


@pytest.mark.parametrize("missing", [
    ("application_id", "contract_service_id", "payment_id"),
    ("application_id",), ("contract_service_id",), ("payment_id",),
], ids=["all", "application", "contract-service", "payment"])
def test_g11_a_conversion_needs_a_real_transaction(desk, monkeypatch, missing):
    deal, _business, path = followed(desk, monkeypatch)
    invented = {**deal, **{field: str(uuid4()) for field in missing}}
    pending = claim(desk, "sales", invented, path)
    before = desk.books()
    response = decide(desk, pending, desk.ruling("approve", "sales"))
    assert code(response) == (409, "conversion_not_effective")
    assert desk.books() == before


def test_g11_matching_transaction_and_own_evidence_allow_approval(desk, monkeypatch):
    deal, _business, path = followed(desk, monkeypatch)
    pending = claim(desk, "sales", deal, path)
    response = decide(desk, pending, desk.ruling("approve", "sales"))
    assert response.status_code == 200, response.text
    assert response.json()["state"] == "approved"
    assert response.json()["approved_salesperson_id"] == desk.actor("sales")


def test_g26a_the_opportunity_keeps_its_pool_claim(desk):
    customer = lapsed(desk)
    entry, path, etag = desk.available(customer)
    desk.call("sales", "POST", path, desk.pool_claim("sales"), etag=etag)
    response = desk.send("sales", "/crm/opportunities", {
        "customer_id": customer, "type": "reactivation", "service_code": "RESEARCH_ACCESS", "reason_code": "pool_redevelopment",
        "owner_id": desk.actor("sales"), "due_at": iso(now()), "source_pool_entry_id": entry["id"]})
    assert response.status_code == 201, code(response)
    assert response.json()["source_pool_entry_id"] == entry["id"]


def test_g26b_someone_who_lost_the_claim_cannot_open_a_second_sales_case(desk):
    customer = lapsed(desk)
    _entry, path, etag = desk.available(customer)
    desk.call("sales", "POST", path, desk.pool_claim("sales"), etag=etag)
    opened = [desk.send(actor, "/crm/opportunities", {
        "customer_id": customer, "type": "reactivation", "service_code": "RESEARCH_ACCESS", "reason_code": "pool_redevelopment",
        "owner_id": desk.actor(actor), "due_at": iso(now())}).status_code for actor in ("sales", "sales-2")]
    assert opened == [201, 409]


def leave(desk, person, at=None):
    return desk.send("hr-operator", "/ownership/departures", {
        "employee_id": desk.actor(person), "effective_at": iso(at or now()), "reason_code": "resignation",
        "hr_evidence_asset_id": desk.asset("合成離職證明").asset_id})


def test_g03a_a_departed_person_gets_no_new_case_and_cannot_act_on_old_ones(desk):
    desk.policy()
    row = next(row for row in desk.generate() if desk.seller(row) == "sales")
    assert leave(desk, "sales").status_code == 202
    added = desk.call(SUPERVISOR, "POST", "/crm/sources/S07/generations", {"number": 1}, etag='"1"').body["decisions"]
    acted = desk.send("sales", f"/crm/opportunities/{row['opportunity_id']}/source-case", {"action": "recommend"}, '"1"')
    given = [item for item in added if item["owner_id"] == desk.actor("sales")]
    assert (len(given), acted.status_code) == (0, 403)


def test_g03b_a_late_departure_record_still_revokes_access(desk):
    customer = lapsed(desk)
    desk.assign(customer, "sales")
    response = leave(desk, "sales", now() - timedelta(hours=1))
    assert response.status_code == 202, code(response)


def test_g18_changed_campaign_explains_the_missing_comparison(desk, clock):
    desk.generate()
    enact(desk, clock, 2, '"1"')
    desk.leads(6, clock.now, campaign="新活動")
    desk.generate()
    clock.advance(days=8)
    report = desk.read(SUPERVISOR, S01 + "/cohorts")
    assert report["comparisons"] == []
    assert any(row["reason"] == "multiple_changes" and not row["direct_attribution"]
               and "campaign" in row["changed"] and row["after"]["campaign"] == "新活動"
               for row in report["comparison_limits"])
    assert desk.read("marketing", S01 + "/cohorts")["comparison_limits"] == []


def test_g26_wrong_receipt_and_duplicate_open_do_not_create_cases(desk):
    customer = lapsed(desk)
    entry, path, etag = desk.available(customer)
    body = {"customer_id": customer, "type": "reactivation", "service_code": "RESEARCH_ACCESS",
            "reason_code": "pool_redevelopment", "owner_id": desk.actor("sales"), "due_at": iso(now()),
            "source_pool_entry_id": entry["id"]}
    before = desk.state("M10").opportunities
    assert code(desk.send("sales", "/crm/opportunities", body)) == (409, "claim_not_current")
    desk.call("sales", "POST", path, desk.pool_claim("sales"), etag=etag)
    forged = {**body, "source_pool_entry_id": str(uuid4())}
    assert code(desk.send("sales", "/crm/opportunities", forged)) == (409, "claim_not_current")
    assert desk.state("M10").opportunities == before
    desk.call("sales", "POST", "/crm/opportunities", body)
    after = desk.state("M10").opportunities
    assert code(desk.send("sales", "/crm/opportunities", body)) == (409, "duplicate_open_opportunity")
    assert desk.state("M10").opportunities == after
