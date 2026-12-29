from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest

from longhao_platform import synthetic_seed
from longhao_platform.synthetic_identities import PERSONAS_BY_KEY
from modules.crm.domain import ActorContext, ConflictError
from longhao_platform.synthetic_seed import iso, onboard_customer, seed_business_configuration, seed_configuration
from qa.test_ux_v4_finance import approve_and_send, confirmed_callback, earned_refund_window, refund_body, send_callback
from tests.modules.ownership_pool.test_ux5_attribution_subflow_behavior import (
    WINDOWS, CHECKER, S01, SUPERVISOR, clock, claimed, desk, enact, rule, rule_step, source_deal,
)

ANNUAL = ("member-a", "合成客戶甲", "+886900000101")


def actor_context(desk, persona):
    return ActorContext(desk.world.tenant_id, desk.actor(persona), PERSONAS_BY_KEY[persona].roles)


def cohort_preview(desk, persona=SUPERVISOR):
    return desk.m10.attribution_preview().source_cohorts(
        actor_context(desk, persona), "S01", correlation_id=str(uuid4())).data


def create_preview(desk, body):
    return desk.m10.attribution_preview().create_opportunity(
        actor_context(desk, "sales"), body, idempotency_key=str(uuid4()))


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
    # A calendar close can leave less than TWD 500 earned on a new contract.
    with earned_refund_window():
        closed, entries = desk.month_close(deal["business"])
    assert closed["period"] == [desk.now.date().isoformat(), (desk.now.date() + timedelta(days=28)).isoformat()]
    desk.terminate(deal)
    request = refund_body(desk, deal, 500, recognition=entries[0]["calculation"]["recognition_id"], earned=500)
    _path, refund, _key = approve_and_send(desk, request)
    assert send_callback(desk, confirmed_callback(desk, refund, 500)[0])["status"] == "accepted"
    desk.m10._clock = lambda: now() + timedelta(days=8)
    case = desk.read(SUPERVISOR, deal["opportunity"] + "/source-case")
    shown = case["conversion"]["state"], case["facilitator_id"], desk.cohorts()[0]["successes"]
    assert shown == ("approved", desk.actor(deal["seller"]), 1)
    assert case["conversion"]["id"] == ruling.body["id"]
    assert "refund_adjustment" not in case and "net_successes" not in desk.cohorts()[0]
    case = desk.m10.attribution_preview().get_source_case(
        actor_context(desk, SUPERVISOR), deal["opportunity"].split("/")[-1], correlation_id=str(uuid4())).data
    assert case["refund_adjustment"]["refund_id"] == refund
    assert case["refund_adjustment"]["conversion_id"] == ruling.body["id"]
    assert case["refund_adjustment"]["state"] == "reversed"
    batch = cohort_preview(desk)["cohorts"][0]
    assert (batch["original_denominator"], batch["denominator"]) == (6, 6)
    assert (batch["successes"], batch["refund_adjustments"], batch["net_successes"]) == (1, 1, 0)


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
    configuration = seed_configuration(desk)
    seed_business_configuration(desk)

    def meet_before_payment(seeder, customer, seller):
        opened = seeder.call(seller, "POST", "/crm/opportunities", {
            "customer_id": customer, "type": "new_subscription", "service_code": synthetic_seed.SERVICE_CODE,
            "reason_code": "signup_followup", "owner_id": seeder.actor(seller), "due_at": iso(now() + timedelta(days=5)),
        })
        opportunity = opened.body["id"]
        meeting = seeder.activity(seller, f"/crm/opportunities/{opportunity}", opened.etag)
        seeder.now = now()
        return {"opportunity_id": opportunity, "sales_activity_id": meeting.body["id"]}

    monkeypatch.setattr(synthetic_seed, "_follow_up", meet_before_payment)
    monkeypatch.setattr(synthetic_seed, "_claim_conversion", lambda *args: {})
    deal = onboard_customer(desk, configuration, *ANNUAL, salesperson="sales")
    return deal, configuration, f"/crm/opportunities/{deal['opportunity_id']}"


def claim(desk, actor, deal, path):
    return desk.send(actor, path + "/conversion-claims", desk.claim_body(actor, deal, deal["sales_activity_id"]),
                     desk.call("sales", "GET", path).etag)


def decide(desk, response, body):
    return desk.send(SUPERVISOR, f"/crm/conversions/{response.json()['id']}/decision", body, response.headers["ETag"])


def test_g10_nobody_is_credited_with_a_colleagues_evidence(desk, monkeypatch):
    deal, _config, path = followed(desk, monkeypatch)
    pending = claim(desk, "sales-2", deal, path)
    before = desk.books()
    response = decide(desk, pending, desk.ruling("approve", "sales-2"))
    assert code(response) == (422, "evidence_insufficient")
    assert desk.books() == before


@pytest.mark.parametrize("missing", [
    ("application_id", "contract_service_id", "payment_id"),
    ("application_id",), ("contract_service_id",), ("payment_id",),
], ids=["all", "application", "contract-service", "payment"])
def test_g11_a_conversion_needs_a_real_transaction(desk, monkeypatch, missing):
    deal, _config, path = followed(desk, monkeypatch)
    invented = {**deal, **{field: str(uuid4()) for field in missing}}
    pending = claim(desk, "sales", invented, path)
    before = desk.books()
    response = decide(desk, pending, desk.ruling("approve", "sales"))
    assert code(response) == (409, "conversion_not_effective")
    assert desk.books() == before


def test_g11_matching_transaction_and_own_evidence_allow_approval(desk, monkeypatch):
    deal, _config, path = followed(desk, monkeypatch)
    pending = claim(desk, "sales", deal, path)
    response = decide(desk, pending, desk.ruling("approve", "sales"))
    assert response.status_code == 200, response.text
    assert response.json()["state"] == "approved"
    assert response.json()["approved_salesperson_id"] == desk.actor("sales")


def test_g26a_the_opportunity_keeps_its_pool_claim(desk):
    customer = lapsed(desk)
    entry, path, etag = desk.available(customer)
    desk.call("sales", "POST", path, desk.pool_claim("sales"), etag=etag)
    body = {
        "customer_id": customer, "type": "reactivation", "service_code": "RESEARCH_ACCESS", "reason_code": "pool_redevelopment",
        "owner_id": desk.actor("sales"), "due_at": iso(now()), "source_pool_entry_id": entry["id"]}
    assert desk.send("sales", "/crm/opportunities", body).status_code == 422
    response = create_preview(desk, body)
    assert response.status == 201
    assert response.data["source_pool_entry_id"] == entry["id"]
    published = desk.read("sales", "/crm/opportunities/" + response.data["id"])
    assert {"source_pool_entry_id", "claim_assignment_id"}.isdisjoint(published)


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
    published = desk.read(SUPERVISOR, S01 + "/cohorts")
    assert published["comparisons"] == [] and "comparison_limits" not in published
    report = cohort_preview(desk)
    assert report["comparisons"] == []
    assert any(row["reason"] == "multiple_changes" and not row["direct_attribution"]
               and "campaign" in row["changed"] and row["after"]["campaign"] == "新活動"
               for row in report["comparison_limits"])
    assert cohort_preview(desk, "marketing")["comparison_limits"] == []


def test_g26_wrong_receipt_and_duplicate_open_do_not_create_cases(desk):
    customer = lapsed(desk)
    entry, path, etag = desk.available(customer)
    body = {"customer_id": customer, "type": "reactivation", "service_code": "RESEARCH_ACCESS",
            "reason_code": "pool_redevelopment", "owner_id": desk.actor("sales"), "due_at": iso(now()),
            "source_pool_entry_id": entry["id"]}
    before = desk.state("M10").opportunities
    with pytest.raises(ConflictError) as error:
        create_preview(desk, body)
    assert (error.value.status, error.value.code) == (409, "claim_not_current")
    desk.call("sales", "POST", path, desk.pool_claim("sales"), etag=etag)
    forged = {**body, "source_pool_entry_id": str(uuid4())}
    with pytest.raises(ConflictError) as error:
        create_preview(desk, forged)
    assert (error.value.status, error.value.code) == (409, "claim_not_current")
    assert desk.state("M10").opportunities == before
    assert create_preview(desk, body).status == 201
    after = desk.state("M10").opportunities
    with pytest.raises(ConflictError) as error:
        create_preview(desk, body)
    assert (error.value.status, error.value.code) == (409, "duplicate_open_opportunity")
    assert desk.state("M10").opportunities == after

@pytest.mark.parametrize("foreign", ["application_id", "contract_service_id", "payment_id"])
def test_g11_existing_transaction_component_of_another_customer(desk, monkeypatch, foreign):
    deal, config, path = followed(desk, monkeypatch)
    other = onboard_customer(desk, config, "member-b", "合成客戶乙", "+886900000102")
    assert deal["customer_id"] != other["customer_id"]
    pending = claim(desk, "sales", {**deal, foreign: other[foreign]}, path)
    before = desk.books()
    assert code(decide(desk, pending, desk.ruling("approve", "sales"))) == (409, "conversion_not_effective")
    assert desk.books() == before


@pytest.mark.parametrize("timing", ["before_assignment", "after_payment", "at_payment", "payment_before_open"])
def test_g10_activity_outside_the_assignment_or_after_payment(service, actors, evidence, timing):
    from envelope import on_file
    from modules.crm.domain import ValidationError
    from test_crm_contract_worker_http import confirmed_transaction

    customer = on_file(service, actors)
    opp = service.create_opportunity(actors.sales(), {
        "customer_id": customer, "type": "upgrade", "service_code": "advisory-basic",
        "reason_code": "upgrade", "owner_id": actors.sales_id, "due_at": iso(now() + timedelta(days=1)),
    }, idempotency_key=str(uuid4())).data
    asset = str(uuid4())
    evidence.register(actors.tenant_id, asset)
    before_open = datetime.fromisoformat(opp["created_at"]) - timedelta(hours=1)
    paid_at = before_open if timing == "payment_before_open" else now()
    occurred = before_open if timing == "before_assignment" else now()
    if timing == "at_payment":
        occurred = paid_at
    meeting = service.record_sales_activity(actors.sales(), opp["id"], {
        "activity_type": "meeting", "occurred_at": iso(occurred), "customer_response_evidence_id": asset,
        "activity_evidence_asset_id": asset, "needs_summary": "upgrade", "next_action": "application",
        "next_action_due_at": iso(now() + timedelta(days=1)), "outcome": "proposal_requested",
    }, expected_version=1, idempotency_key=str(uuid4())).data
    refs = confirmed_transaction(service, actors, customer, at=now() if timing == "before_assignment" else paid_at)
    pending = service.claim_conversion(actors.sales(), opp["id"], {
        **refs, "sales_activity_ids": [meeting["id"]], "conversion_type": "upgrade",
        "claimed_salesperson_id": actors.sales_id, "reason_code": "upgrade",
    }, expected_version=2, idempotency_key=str(uuid4())).data

    def books():
        return {k: v for k, v in vars(service.repository.snapshot()).items() if k != "audit_events"}

    before = books()
    with pytest.raises(ValidationError) as error:
        service.decide_conversion(actors.supervisor(), pending["id"], {
            "decision": "approve", "reason_code": "review", "approved_salesperson_id": actors.sales_id,
            "causality_evidence_asset_id": asset,
        }, expected_version=1, idempotency_key=str(uuid4()))
    assert error.value.code == "evidence_insufficient"
    assert books() == before
