"""UC-11-A to F normal flows through the composed FastAPI app, with refusals and recovery.

Upstream events, the clock and external providers are synthetic. Every rule, permission,
transaction and receipt is the product's, and every CRM answer is checked against the
published contract. The exceptions of the same flows are in
tests/diagnostics/test_ux5_opportunity_subflow_exceptions.py and the command-level cases in
tests/modules/crm/test_ux5_opportunity_flows.py. Windows, counts and maturity days are test
values; the company has not decided them.
"""
from collections import Counter
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4

from jsonschema import Draft202012Validator, FormatChecker
import pytest
import yaml

from longhao_platform.synthetic_seed import iso
from modules.crm.source_policy import DemandEvidence
from modules.crm.synthetic_sources import OFFERS
from qa.test_ux_v4_crm import call, confirm_need, generate, reassess
from qa.test_ux_v4_service import open_case
from tests.modules.crm.termination import termination_request
from tests.diagnostics.test_ux5_opportunity_subflow_exceptions import (  # noqa: F401 (s is a fixture)
    at, ends_at, enrol, feed, m10, native, opened, opportunities, originals, payment_intent, payment_result,
    renewal_invoice, request_for, s, work_items,
)

ROOT = Path(__file__).resolve().parents[1]
SUPERVISOR = "sales-supervisor"


@pytest.fixture(scope="module")
def contract():
    components = yaml.safe_load((ROOT / "api/openapi.yaml").read_text(encoding="utf-8"))["components"]

    def check(name, body):
        Draft202012Validator({"$ref": f"#/components/schemas/{name}", "components": components},
                             format_checker=FormatChecker()).validate(body)
        return body

    return check


def view(s, contract, source, actor=SUPERVISOR):
    return contract("CrmSourceView", call(s, actor, "GET", f"/crm/sources/{source}").body)


def one(s, contract, source, customer):
    """Run this source once and return this customer's decision."""
    rows = contract("CrmSourceGeneration", generate(s, source).body)["decisions"]
    row, = [row for row in rows if row["customer_id"] == customer]
    return row


def act(s, contract, seller, path, etag, action, expect=(200,), key=None, **body):
    result = call(s, seller, "POST", path, {"action": action, **body}, etag, expect=expect, key=key)
    if result.status == 200:
        contract("CrmSourceCase", result.body)
    return result


def announced(s):
    """How often each version of each opportunity was published."""
    return Counter((row.aggregate_id, row.aggregate_version) for row in m10(s).repository.snapshot().outbox.values()
                   if row.event_type == "crm.opportunity_changed")


def test_a_n01_a_lead_and_an_event_reach_one_salesperson_once(s, contract):
    before = view(s, contract, "S01")
    assert before["policy_state"] == "TBD" and before["assignable"] is True and before["feed_state"] == "ready"
    assert not opportunities(s, before["preview"][0]["customer_id"])  # Looking at the list assigns nobody.
    leads = contract("CrmSourceGeneration", generate(s, "S01").body)["decisions"]
    events = {row["reason"]: row for row in generate(s, "S02").body["decisions"]}
    assert set(events) == {"assigned", "duplicate_open_opportunity", "contact_consent_required"}
    assert events["contact_consent_required"]["handler"] == "marketing" and not events["contact_consent_required"]["opportunity_id"]
    lead = next(row for row in leads if row["customer_id"] == events["duplicate_open_opportunity"]["customer_id"])
    seller, path, current = opened(s, lead)
    contract("CrmSourceCase", current.body)
    assert [row["source"] for row in current.body["sources"]] == ["S01", "S02"]
    # A concrete need goes on to the assessment. Every step publishes its own version once.
    asked = confirm_need(s, seller, path, current.etag)
    sent = act(s, contract, seller, path, asked.etag, "request_assessment")
    assert sent.body["opportunity"]["id"] == lead["opportunity_id"] and sent.body["assessment_requested_at"]
    versions = {version for (identifier, version) in announced(s) if identifier == lead["opportunity_id"]}
    assert versions == set(range(1, sent.body["opportunity"]["version"] + 1)) and set(announced(s).values()) == {1}
    # No need ends the case instead.
    other = next(row for row in leads if row["customer_id"] != lead["customer_id"])
    seller, path, current = opened(s, other)
    closed = act(s, contract, seller, path, current.etag, "close_failed", outcome="no_new_service_need")
    assert (closed.body["opportunity"]["state"], closed.body["allowed_actions"]) == ("lost", [])


def test_b_n01_an_online_member_asks_and_the_original_service_continues(s, contract, monkeypatch):
    member = enrol(s, monkeypatch, "online")
    customer, before = member["customer_id"], originals(s, member)
    row = one(s, contract, "S03", customer)
    # The reason is readable condition by condition, with the customer's own words.
    assert row["reason"] == "assigned" and all(check["passed"] for check in row["checks"])
    assert {"contact_basis", "prior_service_active", "demand", "existing_entitlement", "customer_data", "capacity",
            "duplicate"} <= {check["code"] for check in row["checks"]}
    assert row["demand"]["kind"] == "question" and row["demand"]["summary"]
    seller, path, current = opened(s, row)
    assert current.body["assessment_blockers"] == ["need_confirmation_required"]
    assert current.body["offer_blockers"] == ["need_confirmation_required", "target_assessment_required"]

    # Only the assignee works the case, on the version they read.
    interested = {"outcome": "interested", "need_summary": "合成客戶希望每月說明研究", "contacted_at": iso(datetime.now(timezone.utc)),
                  "channel": "phone", "next_step": "送需求評估"}
    stranger = "sales-2" if seller == "sales" else "sales"
    for actor in (stranger, SUPERVISOR, "marketing", "service-agent", "member-a"):
        act(s, contract, actor, path, current.etag, "record_outcome", expect=(403,), **interested)
    act(s, contract, seller, path, '"99"', "record_outcome", expect=(412,), **interested)
    act(s, contract, seller, path, None, "record_outcome", expect=(428,), **interested)
    # The answer to the first command was lost. Asking again with its key returns the same result once.
    first = act(s, contract, seller, path, current.etag, "record_outcome", key="ux5-contact-1", **interested)
    again = act(s, contract, seller, path, current.etag, "record_outcome", key="ux5-contact-1", **interested)
    assert again.body == first.body and len(first.body["contacts"]) == 1
    changed = act(s, contract, seller, path, current.etag, "record_outcome", key="ux5-contact-1", expect=(409,),
                  **{**interested, "next_step": "別的內容"})
    assert changed.body["code"] == "idempotency_conflict"

    # The member was assessed for the current service only. Reassessment comes first, and it changes no right.
    assert first.body["offer_blockers"] == ["target_assessment_required"]
    held = act(s, contract, seller, path, first.etag, "recommend", expect=(409,))
    assert held.body["code"] == "target_assessment_required"
    sent = act(s, contract, seller, path, first.etag, "request_assessment")
    reassess(s, member, "RESEARCH_ACCESS", "STANDARD_ADVISORY")
    before = originals(s, member)
    offered = act(s, contract, seller, path, sent.etag, "recommend")
    assert offered.body["opportunity"]["state"] == "proposal" and offered.body["offer"]["code"] == "standard"
    assert originals(s, member) == before  # The new offer replaces nothing by itself.
    act(s, contract, seller, path, offered.etag, "close_failed", outcome="declined")
    assert originals(s, member) == before
    assert not any(stage["stage"] == "churn" and stage["count"]
                   for stage in call(s, "marketing", "GET", "/crm/funnel-metrics").body["items"])


def test_c_n01_a_standard_member_is_offered_guided_service_that_can_start(s, contract, monkeypatch):
    member = enrol(s, monkeypatch, "standard")
    row = one(s, contract, "S04", member["customer_id"])
    assert row["reason"] == "assigned" and row["offer"]["code"] == "guided"
    assert row["capacity"]["status"] == "available" and row["existing_entitlement_id"] is None
    items = {item["item"]: item for item in row["data_items"]}
    assert items["suitability_assessment"]["status"] == "valid"
    assert items["portfolio_holdings"]["status"] == "missing"  # Never presented as known.
    seller, path, current = opened(s, row)
    ready = confirm_need(s, seller, path, current.etag)
    held = act(s, contract, seller, path, ready.etag, "recommend", expect=(409,))
    assert held.body["code"] == "target_assessment_required"
    reassess(s, member, "STANDARD_ADVISORY", "GUIDED_ADVISORY")
    assert act(s, contract, seller, path, ready.etag, "recommend").body["recommended_at"]
    originals(s, member)  # Still one effective contract and one active entitlement.


def test_d_n01_the_annual_review_and_the_renewal_end_separately(s, contract, monkeypatch):
    member = enrol(s, monkeypatch, "standard")
    customer, before = member["customer_id"], originals(s, member)
    at(s, ends_at(before[1]) - timedelta(days=20))
    review, renewal = one(s, contract, "S06", customer), one(s, contract, "S05", customer)
    assert (review["reason"], review["opportunity_id"], review["owner_id"]) == ("annual_review_received", None, None)
    assert renewal["reason"] == "assigned" and renewal["renewal"]["mode"] == "manual"
    case, = s.service("M13", "service").repository.snapshot().cases.values()
    assert case.customer_id == customer
    seller, path, current = opened(s, renewal)
    assert [(row["id"], row["open"]) for row in current.body["service_cases"]] in ([], [(case.id, True)])
    # Refusing the renewal finishes neither the review nor the contract, and earns nobody anything.
    act(s, contract, seller, path, current.etag, "close_failed", outcome="declined")
    assert s.service("M13", "service").repository.snapshot().cases[s.world.tenant_id, case.id].status == case.status
    assert originals(s, member) == before and len(opportunities(s, customer)) == 1
    assert generate(s, "S06").body["decisions"] == generate(s, "S05").body["decisions"] == []
    assert not m10(s).repository.snapshot().conversions


def closed(s, contract, row, outcome="declined"):
    seller, path, current = opened(s, row)
    return act(s, contract, seller, path, current.etag, "close_failed", outcome=outcome)


def follow_on(s, member, *, contract_id=None, **changes):
    """A contract that names this one as its predecessor, written to M02 directly. Signing one belongs to UX5-SUBSCRIPTION."""
    def sign(state):
        old = state.contracts[s.world.tenant_id, member["contract_id"]]
        added = replace(old, id=contract_id or str(uuid4()), preceding_contract_id=old.id, **changes)
        state.contracts[s.world.tenant_id, added.id] = added
        return added.id

    return s.world.modules["M02"].repository.atomic(sign)


@pytest.mark.parametrize("renewed", [False, True])
def test_d_step1_a_period_with_an_answer_or_a_new_contract_opens_no_second_case(s, contract, monkeypatch, renewed):
    member = enrol(s, monkeypatch, "standard")
    customer, before = member["customer_id"], originals(s, member)
    ends = ends_at(before[1])
    at(s, ends - timedelta(days=40))
    signal, = native(s, "S05", customer)
    feed(s, monkeypatch, signal)
    # An upgrade names the same predecessor, but it does not renew this service.
    follow_on(s, member, service_selections=[{"service_code": OFFERS["guided"].service_code}])
    row = one(s, contract, "S05", customer)
    assert row["reason"] == "assigned"
    done = closed(s, contract, row)
    successor = follow_on(s, member) if renewed else None
    at(s, ends - timedelta(days=30))
    feed(s, monkeypatch, signal, replace(signal, id=str(uuid4()), occurred_at=m10(s)._clock()))
    again = one(s, contract, "S05", customer)
    assert again["reason"] == ("already_renewed" if renewed else "renewal_period_closed")
    assert (again["opportunity_id"], again["linked_opportunity_id"], again["waiting"]) == (None, row["opportunity_id"], False)
    assert (row["renewal"]["successor_contract_id"], again["renewal"]["successor_contract_id"]) == (None, successor)
    # Read by the same salesperson, the finished case is field for field what it was. Only its list of sources grew.
    case = contract("CrmSourceCase", opened(s, row)[2].body)
    assert case["opportunity"] == done.body["opportunity"] and case["contacts"] == done.body["contacts"]
    assert {item["signal_id"] for item in case["sources"]} == {signal.id, again["signal_id"]}
    assert [item.status for item in opportunities(s, customer)] == ["lost"]


def test_d_step1_a_terminated_contract_opens_no_renewal(s, contract, monkeypatch):
    member = enrol(s, monkeypatch, "standard")
    customer, before = member["customer_id"], originals(s, member)
    ends = ends_at(before[1])
    signal, = native(s, "S05", customer)
    current = call(s, "contract-operator", "GET", f"/contracts/{member['contract_id']}")
    notice = termination_request(
        s, customer, member["contract_id"], requested_at=iso(s.now), effective_at=iso(s.now),
        reason_code="customer_request", refund_evaluation_required=False,
    )
    call(s, "contract-operator", "POST", f"/contracts/{member['contract_id']}/termination", notice, current.etag)
    at(s, ends - timedelta(days=30))
    feed(s, monkeypatch, signal)
    row = one(s, contract, "S05", customer)
    assert (row["reason"], row["opportunity_id"]) == ("non_renewal_registered", None) and not opportunities(s, customer)


@pytest.mark.parametrize("level, source", [("online", "S03"), ("standard", "S04")])
def test_b_e03_only_a_new_question_reopens_the_goal_and_it_names_the_refused_case(s, contract, monkeypatch, level, source):
    member = enrol(s, monkeypatch, level)
    customer = member["customer_id"]
    signal, = native(s, source, customer)
    feed(s, monkeypatch, signal)
    first = one(s, contract, source, customer)
    closed(s, contract, first)
    now = datetime.now(timezone.utc)
    feed(s, monkeypatch, signal, replace(signal, id=str(uuid4()), occurred_at=now))
    old = one(s, contract, source, customer)
    assert old["demand"] == first["demand"] and old["reason"] == "need_already_answered"
    assert first["prior_opportunity"] is None
    assert (old["opportunity_id"], old["linked_opportunity_id"]) == (None, first["opportunity_id"])
    at(s, now + timedelta(days=30))  # Long after any cooldown the answer is the same, and nothing waits.
    assert generate(s, source).body["decisions"] == []
    asked = m10(s)._clock()
    feed(s, monkeypatch, replace(signal, id=str(uuid4()), occurred_at=asked, demand=DemandEvidence(
        str(uuid4()), "request", "合成新要求", asked)))
    again = one(s, contract, source, customer)
    assert again["reason"] == "assigned"
    seller, _, case = opened(s, again)
    prior = contract("CrmSourceCase", case.body)["prior_opportunity"]
    assert prior == again["prior_opportunity"]
    assert (prior["opportunity_id"], prior["source"], prior["outcome"]) == (first["opportunity_id"], source, "declined")
    # Naming the case does not open it to everybody.
    path = f"/crm/opportunities/{prior['opportunity_id']}/source-case"
    call(s, SUPERVISOR, "GET", path)
    for actor in ("sales", "sales-2"):
        call(s, actor, "GET", path, expect=(200,) if s.actor(actor) == prior["owner_id"] else (403,))


def test_s11_2_a_right_gained_after_the_assignment_stops_the_assessment(s, contract, monkeypatch):
    member = enrol(s, monkeypatch, "online")
    customer = member["customer_id"]
    seller, path, current = opened(s, one(s, contract, "S03", customer))
    ready = confirm_need(s, seller, path, current.etag)
    assert "request_assessment" in ready.body["allowed_actions"]

    # M02 receives the target right by another way. Issuing it belongs to UX5-SUBSCRIPTION.
    def grant(state):
        row, = [item for item in state.entitlements.values() if item.customer_id == customer]
        added = replace(row, id=str(uuid4()), feature_code=OFFERS["standard"].service_code)
        state.entitlements[s.world.tenant_id, added.id] = added
        return added.id
    held = s.world.modules["M02"].repository.atomic(grant)
    books = m10(s).repository.snapshot()
    for action in ("request_assessment", "recommend"):
        assert act(s, contract, seller, path, ready.etag, action, expect=(409,)).body["code"] == "already_entitled"
    after = m10(s).repository.snapshot()
    assert (after.opportunities, after.source_assignments, after.outbox) == (books.opportunities, books.source_assignments, books.outbox)
    case = contract("CrmSourceCase", call(s, seller, "GET", path).body)
    assert case["existing_entitlement_id"] == held and case["assessment_blockers"] == ["already_entitled"]
    assert not {"request_assessment", "recommend"} & set(case["allowed_actions"])


def test_a_step5_a_lead_is_not_quoted_before_its_need_is_recorded(s, contract):
    seller, path, current = opened(s, generate(s, "S01").body["decisions"][0])
    assert (current.body["demand"], current.body["need_summary"], current.body["need_confirmed"]) == (None, None, False)
    for action in ("request_assessment", "recommend"):
        assert act(s, contract, seller, path, current.etag, action, expect=(409,)).body["code"] == "need_confirmation_required"
    ready = confirm_need(s, seller, path, current.etag)
    assert act(s, contract, seller, path, ready.etag, "recommend").body["recommended_at"]


def test_e_n01_one_request_through_two_channels_is_one_case(s, contract, monkeypatch):
    member = enrol(s, monkeypatch, "standard")
    customer = member["customer_id"]
    web = request_for(s, member, "guided")
    phone = replace(web, id=str(uuid4()), campaign="合成客服來電", occurred_at=datetime.now(timezone.utc))
    feed(s, monkeypatch, web)
    row = one(s, contract, "S07", customer)
    feed(s, monkeypatch, web, phone)
    second = one(s, contract, "S07", customer)
    assert (second["reason"], second["linked_opportunity_id"]) == ("duplicate_open_opportunity", row["opportunity_id"])
    seller, path, current = opened(s, row)
    assert {item["signal_id"] for item in current.body["sources"]} == {web.id, phone.id}
    # The customer only wanted an answer. The reply is kept and no further to-do is made.
    answered = act(s, contract, seller, path, current.etag, "record_outcome", outcome="contacted", next_step="已答覆，沒有後續",
                   contacted_at=iso(datetime.now(timezone.utc)), channel="message")
    closed = act(s, contract, seller, path, answered.etag, "close_failed", outcome="no_new_service_need")
    assert closed.body["contacts"][0]["channel"] == "message"
    s.world.tick()
    assert not [item for item in work_items(s, customer) if item["state"] not in {"completed", "cancelled"}]
    assert generate(s, "S07").body["decisions"] == [] and len(opportunities(s, customer)) == 1


def seed_automatic_renewal(s, member):
    key = (s.world.tenant_id, member["contract_service_id"])
    s.world.modules["M02"].repository.atomic(
        lambda state: setattr(state.contract_services[key], "auto_renew", True))


def test_automatic_renewal_seed_is_scoped_to_tenant_and_service(s, monkeypatch):
    member = enrol(s, monkeypatch, "standard")
    repo = s.world.modules["M02"].repository
    tenant, service_id = s.world.tenant_id, member["contract_service_id"]
    target = (tenant, service_id)
    other_service, other_tenant = str(uuid4()), str(uuid4())

    def add_controls(state):
        service = state.contract_services[target]
        assert service.auto_renew is False
        state.contract_services[tenant, other_service] = replace(service, id=other_service)
        state.contract_services[other_tenant, service_id] = replace(service, tenant_id=other_tenant)

    repo.atomic(add_controls)
    expected = repo.snapshot().contract_services
    expected[target] = replace(expected[target], auto_renew=True)
    seed_automatic_renewal(s, member)
    assert repo.snapshot().contract_services == expected


def test_f_n01_an_ordinary_automatic_renewal_never_reaches_sales(s, contract, monkeypatch):
    member = enrol(s, monkeypatch, "standard")
    seed_automatic_renewal(s, member)
    customer, before = member["customer_id"], originals(s, member)
    service, = before[0]["services"]
    assert service["contract_service_id"] == member["contract_service_id"] and service["auto_renew"] is True
    at(s, ends_at(before[1]) - timedelta(days=20))
    signal, = [row for row in native(s, "S05") if row.customer_id == customer]
    feed(s, monkeypatch, signal)
    row = one(s, contract, "S05", customer)
    assert (row["reason"], row["handler"], row["opportunity_id"]) == ("automatic_renewal", None, None)
    s.world.tick()
    assert not opportunities(s, customer) and not [w for w in work_items(s, customer) if w["worklist"] == "renewal"]

    # The renewal payment has no answer yet: finance looks up the original one.
    intent = payment_intent(s, member, renewal_invoice(s, member, before[0]))
    asked = replace(signal, id=str(uuid4()), occurred_at=m10(s)._clock())
    feed(s, monkeypatch, signal, asked)
    def both_events():
        rows = contract("CrmSourceGeneration", generate(s, "S05").body)["decisions"]
        assert {r["signal_id"] for r in rows} == {signal.id, asked.id}
        assert len(rows) == 2 and len({r["reason"] for r in rows}) == 1
        return next(r for r in rows if r["signal_id"] == asked.id)

    unknown = both_events()
    assert (unknown["reason"], unknown["handler"], unknown["waiting"]) == ("payment_result_unknown", "finance", True)
    assert unknown["renewal"]["payment_id"] == intent["id"] and not opportunities(s, customer)
    # Once it is paid, the same event goes back to the ordinary path.
    payment_result(s, intent, "paid")
    settled = both_events()
    assert settled["signal_id"] == asked.id and settled["reason"] == "automatic_renewal"
    assert [item["reason"] for item in settled["history"]] == ["payment_result_unknown"]

    # Once paid, cancellation goes to service without a second offer.
    leaving = replace(asked, id=str(uuid4()), demand=DemandEvidence(
        str(uuid4()), "cancellation", "合成客戶表示不續約", asked.occurred_at))
    feed(s, monkeypatch, leaving)
    kept = one(s, contract, "S05", customer)
    assert (kept["reason"], kept["handler"], kept["opportunity_id"]) == ("renewal_closed_service_issue", "service", None)
    # M02 rechecks the right after the payment, which moves its version but not what the customer has.
    contract_now, rights = originals(s, member)
    kept_fields = ("id", "state", "service_code", "valid_from", "valid_until")
    assert contract_now == before[0] and [[row[name] for name in kept_fields] for row in rights] == [
        [row[name] for name in kept_fields] for row in before[1]]
    assert not m10(s).repository.snapshot().conversions


def test_e_step4_a_guided_request_needs_a_usable_assessment_before_its_quote(s, contract, monkeypatch):
    member = enrol(s, monkeypatch, "standard")
    now = datetime.now(timezone.utc)
    at(s, now + timedelta(days=200))  # The member's own assessment was valid for 180 days.
    feed(s, monkeypatch, request_for(s, member, "guided"))
    row = one(s, contract, "S07", member["customer_id"])
    seller, path, current = opened(s, row)
    contract("CrmSourceCase", current.body)
    items = {item["item"]: item["status"] for item in current.body["data_items"]}
    assert items["suitability_assessment"] == "expired" and items["portfolio_holdings"] == "missing"
    assert current.body["offer_blockers"] == ["data_required", "target_assessment_required"]
    refused = act(s, contract, seller, path, current.etag, "recommend", expect=(409,))
    assert refused.body["code"] == "data_required"
    sent = act(s, contract, seller, path, current.etag, "request_assessment")
    at(s, now + timedelta(minutes=5))  # The same case, read while the assessment is valid.
    assert act(s, contract, seller, path, sent.etag, "recommend", expect=(409,)).body["code"] == "target_assessment_required"
    reassess(s, member, "STANDARD_ADVISORY", "GUIDED_ADVISORY")
    assert act(s, contract, seller, path, sent.etag, "recommend").body["recommended_at"]


def test_f_e01_an_open_complaint_does_not_hide_the_payment_from_finance(s, contract, monkeypatch):
    member = enrol(s, monkeypatch, "standard")
    customer, before = member["customer_id"], originals(s, member)
    at(s, ends_at(before[1]) - timedelta(days=20))
    signal, = [row for row in native(s, "S05") if row.customer_id == customer]
    feed(s, monkeypatch, signal)
    intent = payment_intent(s, member, renewal_invoice(s, member, before[0]))
    open_case(s, customer, "complaint", contract_id=member["contract_id"])
    unknown = one(s, contract, "S05", customer)
    assert (unknown["reason"], unknown["handler"], unknown["waiting"]) == ("payment_result_unknown", "finance", True)
    assert unknown["renewal"]["payment_id"] == intent["id"]
    payment_result(s, intent, "paid")
    settled = one(s, contract, "S05", customer)
    assert (settled["signal_id"], settled["reason"], settled["handler"]) == (signal.id, "paid_pending_activation", "contract_operations")
    assert "service_restricted" in [check["reason"] for check in settled["checks"]]
    assert not opportunities(s, customer)


def test_a_contact_channel_of_the_wrong_type_is_refused(s, contract):
    seller, path, current = opened(s, generate(s, "S01").body["decisions"][0])
    refused = act(s, contract, seller, path, current.etag, "record_outcome", expect=(422,), outcome="contacted",
                  next_step="再聯絡", contacted_at=iso(datetime.now(timezone.utc)), channel=["phone"])
    assert refused.body["field_errors"][0]["field"] == "channel"
    assert call(s, seller, "GET", path).etag == current.etag


def test_s11_3_a_version_goes_through_trial_sample_and_a_second_supervisor(s, contract):
    path, now = "/crm/sources/S02/rules", datetime.now(timezone.utc)
    settings = {"maturity_days": 7, "minimum_sample": 3, "minimum_signals": 1,
                "observation_window_days": 30, "contact_cooldown_days": 5}
    draft = {"action": "draft", "number": 2, "settings": settings, "effective_from": iso(now + timedelta(days=1))}
    for actor in ("sales", "marketing", "platform-admin"):
        call(s, actor, "POST", path, draft, '"1"', expect=(403,))

    def step(actor, etag, expect=(200,), **body):
        result = call(s, actor, "POST", path, {"number": 2, **body}, etag, expect=expect)
        return contract("CrmSourceRule", result.body) and result if result.status == 200 else result.body["code"]

    made = step(SUPERVISOR, '"1"', **draft)
    trial = step(SUPERVISOR, made.etag, action="simulate")
    rows = trial.body["simulation"]["candidates"]
    assert not m10(s).repository.snapshot().opportunities and rows
    review = {"action": "submit", "note": "合成人工核對", "sample": [
        {"signal_id": rows[0]["signal_id"], "finding": "misjudged", "reason": "客戶只參加活動"}]}
    failed = step(SUPERVISOR, trial.etag, **review)
    assert failed.body["status"] == "sample_failed" and failed.body["sample_review"]["rows"][0]["reason"] == "客戶只參加活動"
    assert step("sales-supervisor-2", failed.etag, (409,), action="approve") == "sample_review_required"
    revised = step(SUPERVISOR, failed.etag, **{**draft, "action": "revise"})
    assert (revised.body["status"], revised.body["simulation"], revised.body["sample_review"]) == ("draft", None, None)
    trial = step(SUPERVISOR, revised.etag, action="simulate")
    sent = step(SUPERVISOR, trial.etag, **{**review, "sample": [{"signal_id": rows[0]["signal_id"], "finding": "valid"}]})
    assert step(SUPERVISOR, sent.etag, (403,), action="approve") == "maker_checker_violation"
    done = step("sales-supervisor-2", sent.etag, action="approve")
    assert done.body["status"] == "approved" and done.body["maker_id"] != done.body["checker_id"]
    assert view(s, contract, "S02")["active_rule"] == 1  # Not before its effective time.
    contract("CrmSourceCohorts", call(s, SUPERVISOR, "GET", "/crm/sources/S02/cohorts").body)


def test_undecided_policy_values_never_dispatch_by_themselves(s, contract, monkeypatch):
    initial = m10(s).source_inputs.initial_rule
    monkeypatch.setattr(m10(s).source_inputs, "initial_rule", lambda tenant, source: replace(
        initial(tenant, source), settings=replace(initial(tenant, source).settings, contact_cooldown_days=None)))
    page = view(s, contract, "S01")
    assert (page["assignable"], page["blockers"]) == (False, ["policy_parameters_pending"]) and page["preview"]
    denied = call(s, SUPERVISOR, "POST", "/crm/sources/S01/generations", {"number": 1}, '"1"', expect=(409,))
    assert denied.body["code"] == "policy_parameters_pending"
    s.world.tick()
    state = m10(s).repository.snapshot()
    assert not state.opportunities and not state.source_decisions and not state.work_items


def test_the_offer_stays_the_approved_one(s, contract):
    row = next(row for row in generate(s, "S01").body["decisions"])
    seller, path, current = opened(s, row)
    act(s, contract, seller, path, current.etag, "recommend", expect=(422,), amount="1.00")
    ready = confirm_need(s, seller, path, current.etag)
    offered = act(s, contract, seller, path, ready.etag, "recommend")
    assert offered.body["offer"] == OFFERS["online"].wire() == row["offer"]


def test_g1_contacted_lead_joins_activity_only_with_consent(s, monkeypatch):
    leads = {r["customer_id"]: r for r in generate(s, "S01").body["decisions"]}
    event = next(r for r in native(s, "S02") if r.customer_id in leads)
    lead = leads[event.customer_id]
    seller, path, current = opened(s, lead)
    confirm_need(s, seller, path, current.etag)
    denied = replace(event, id=str(uuid4()), consent_granted=False, consent_evidence_id=None)
    feed(s, monkeypatch, denied, event)
    rows = {r["signal_id"]: r for r in generate(s, "S02").body["decisions"]}
    assert rows[denied.id]["linked_opportunity_id"] is None
    assert rows[event.id]["linked_opportunity_id"] == lead["opportunity_id"]
    assert {r["source"] for r in call(s, seller, "GET", path).body["sources"]} == {"S01", "S02"}
    visible = call(s, seller, "GET", "/crm/sources/S02").body["decisions"]
    assert [r["signal_id"] for r in visible] == [event.id]


def test_g1_full_capacity_joins_open_case(s, monkeypatch):
    from modules.crm.source_policy import Capacity

    member = enrol(s, monkeypatch, "standard")
    signal, = native(s, "S04", member["customer_id"])
    feed(s, monkeypatch, signal)
    row, = generate(s, "S04").body["decisions"]
    seller, path, _ = opened(s, row)
    monkeypatch.setattr(m10(s).source_inputs, "capacity", lambda t, o, a: Capacity("full"))
    now = datetime.now(timezone.utc)
    later = replace(signal, id=str(uuid4()), occurred_at=now,
                    demand=DemandEvidence(str(uuid4()), "request", "合成再次要求", now))
    feed(s, monkeypatch, signal, later)
    again, = generate(s, "S04").body["decisions"]
    assert again["linked_opportunity_id"] == row["opportunity_id"]
    assert len(call(s, seller, "GET", path).body["sources"]) == 2


@pytest.mark.parametrize("automatic", [False, True])
def test_g2_failed_signup_attempt_does_not_block_renewal(s, monkeypatch, automatic):
    real = s.call
    intents = []

    def retry(persona, method, path, body=None, **kwargs):
        if path == "/finance/payment-intents":
            intents.append(body)
        if path == "/webhooks/payments" and intents:
            failure = dict(body, status="failed", event_id=str(uuid4()), provider_transaction_ref="failed-first")
            real(persona, method, path, failure, headers=s.webhook_headers("payment-provider-01"))
            again = real("finance-operator", "POST", "/finance/payment-intents", intents.pop())
            body = dict(body, payment_intent_id=again.body["id"])
        return real(persona, method, path, body, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(s, "call", retry)
        member = enrol(s, patch, "standard")
    contract, items = originals(s, member)
    if automatic:
        s.world.modules["M02"].repository.atomic(
            lambda state: setattr(state.contract_services[s.world.tenant_id, member["contract_service_id"]], "auto_renew", True))
    at(s, ends_at(items) - timedelta(days=20))
    signal, = native(s, "S05", member["customer_id"])
    feed(s, monkeypatch, signal)
    row, = generate(s, "S05").body["decisions"]
    assert row["reason"] == ("automatic_renewal" if automatic else "assigned")
    assert (row["renewal"]["payment"], row["renewal"]["payment_id"]) == ("none", None)
    intent = payment_intent(s, member, renewal_invoice(s, member, contract))
    added = replace(signal, id=str(uuid4()))
    feed(s, monkeypatch, signal, added)
    # The original automatic event also refreshes. A manual assignment stays on its case.
    expected = {added.id, signal.id} if automatic else {added.id}
    for reason in ("payment_result_unknown", "payment_obstacle"):
        updates = generate(s, "S05").body["decisions"]
        assert len(updates) == len(expected) and {r["signal_id"] for r in updates} == expected
        assert all((r["reason"], r["handler"], r["renewal"]["payment_id"]) ==
                   (reason, "finance", intent["id"]) for r in updates)
        if reason == "payment_result_unknown":
            payment_result(s, intent, "failed")


def amend_renewal(s, member, contract):
    cid = member["contract_id"]
    repo = s.world.modules["M02"].repository
    state = repo.snapshot()
    original = state.contract_services[s.world.tenant_id, member["contract_service_id"]]
    etag = call(s, "contract-operator", "GET", f"/contracts/{cid}").etag
    call(s, "member-a", "POST", f"/contracts/{cid}/amendments", {
        "amendment_type": "renewal", "new_package_version_id": state.contracts[s.world.tenant_id, cid].package_version_id,
        "service_selections": [original.features_snapshot], "effective_at": iso(original.ends_at),
    }, etag, expect=(201,))
    period, = [x for x in repo.snapshot().contract_services.values() if x.predecessor_service_id == original.id]
    line, = contract["services"]
    invoice = renewal_invoice(s, member, {"services": [dict(line, contract_service_id=period.id)]})
    return period, invoice


@pytest.mark.parametrize("assisted,automatic,late", [
    (True, False, False), (False, False, False), (False, True, False), (False, True, True),
])
def test_g3_same_contract_extension_requires_intervention(s, monkeypatch, assisted, automatic, late):
    member = enrol(s, monkeypatch, "standard")
    customer = member["customer_id"]
    contract, items = originals(s, member)

    def advance(moment):
        s.now = moment
        for module in ("M02", "M10", "M14"):
            monkeypatch.setattr(s.service(module, "service"), "_clock", lambda: moment)
        monkeypatch.setattr("modules.subscriptions.service.utc_now", lambda: moment)

    # The synthetic upstream clearance must still be valid when the second term starts.
    key = (s.world.tenant_id, member["application_id"])
    clearance = s.service("M02", "service").clearance.current(*key)
    s.service("M02", "gates").set_clearance(*key, replace(clearance, expires_at=ends_at(items) + timedelta(days=30)))
    if automatic:
        s.world.modules["M02"].repository.atomic(
            lambda state: setattr(state.contract_services[s.world.tenant_id, member["contract_service_id"]], "auto_renew", True))
    advance(ends_at(items) - timedelta(days=20))
    signal, = native(s, "S05", customer)
    feed(s, monkeypatch, signal)
    row, = generate(s, "S05").body["decisions"]
    if automatic:
        assert row["reason"] == "automatic_renewal"
    else:
        seller, path, current = opened(s, row)
        opp = path.removesuffix("/source-case")
    if assisted:
        current = confirm_need(s, seller, path, current.etag)
        current = call(s, seller, "POST", path, {"action": "recommend"}, current.etag)
        activity = call(s, seller, "POST", opp + "/activities", {
            "activity_type": "meeting", "occurred_at": iso(s.now), "activity_evidence_asset_id": s.asset("CRM meeting").asset_id,
            "customer_response_evidence_id": s.asset("CRM reply").asset_id, "needs_summary": "合成續約需求",
            "next_action": "客戶自行續約", "next_action_due_at": iso(s.now + timedelta(days=1)), "outcome": "proposal_requested",
        }, current.etag)

    advance(s.now + timedelta(hours=1))
    repo = s.world.modules["M02"].repository
    period, invoice = amend_renewal(s, member, contract)
    if late:
        advance(period.starts_at + timedelta(hours=1))
        missing, = generate(s, "S05").body["decisions"]
        assert (missing["reason"], missing["handler"], missing["renewal"]["payment"]) == (
            "prior_service_inactive", "contract_operations", "none")
    intent = payment_intent(s, member, invoice)
    s.call("payment-adapter", "POST", "/webhooks/payments", {
        "event_id": str(uuid4()), "provider_transaction_ref": f"paid-{intent['id']}",
        "payment_intent_id": intent["id"], "status": "paid", "amount": {"amount": "24000.00", "currency": "TWD"},
        "provider_occurred_at": iso(s.now), "evidence_asset_id": s.asset("合成續約付款").asset_id,
    }, headers=s.webhook_headers("payment-provider-01"))
    if not late:
        s.world.tick()
        advance(period.starts_at + timedelta(hours=1))
    if automatic and not late:
        pending, = generate(s, "S05").body["decisions"]
        assert (pending["reason"], pending["handler"]) == ("paid_pending_activation", "contract_operations")
    s.world.tick()
    second, = [e for e in repo.snapshot().entitlements.values() if e.contract_service_id == period.id]
    assert (second.status, second.payment_condition_ref) == ("active", intent["id"])
    if automatic:
        renewed, = generate(s, "S05").body["decisions"]
        assert (renewed["signal_id"], renewed["reason"], renewed["renewal"]["payment_id"]) == (
            signal.id, "already_renewed", intent["id"])
        assert not opportunities(s, customer) and not m10(s).repository.snapshot().conversions
        return
    assert call(s, seller, "GET", path).body["outreach_exclusion"] == "already_renewed"
    ids = [activity.body["id"]] if assisted else [str(uuid4())]
    claim = call(s, seller, "POST", opp + "/conversion-claims", {
        "application_id": member["application_id"], "contract_id": period.id, "finance_transaction_ref": intent["id"],
        "sales_activity_ids": ids, "conversion_type": "renewal", "claimed_salesperson_id": s.actor(seller),
        "reason_code": "synthetic_converted",
    }, call(s, seller, "GET", path).etag, expect=(200, 201) if assisted else (409,))
    if not assisted:
        assert claim.body["code"] == "recommendation_required"
        assert not m10(s).repository.snapshot().conversions
        return
    decision = call(s, SUPERVISOR, "POST", f"/crm/conversions/{claim.body['id']}/decision", {
        "decision": "approve", "reason_code": "verified", "approved_salesperson_id": s.actor(seller),
        "qualifying_activity_ids": ids, "causality_evidence_asset_id": s.asset("合成因果").asset_id,
    }, claim.etag)
    assert decision.body["state"] == "approved"


@pytest.mark.parametrize("contacted", [False, True])
def test_a_cross_source_decline_and_actual_contact_have_different_effects(s, contract, monkeypatch, contacted):
    leads = {r["customer_id"]: r for r in generate(s, "S01").body["decisions"]}
    event = next(r for r in native(s, "S02") if r.customer_id in leads)
    lead = leads[event.customer_id]
    seller, path, current = opened(s, lead)
    if contacted:
        current = confirm_need(s, seller, path, current.etag)
    closed = act(s, contract, seller, path, current.etag, "close_failed", outcome="declined")
    published = announced(s)
    tomorrow = datetime.now(timezone.utc) + timedelta(days=1)
    at(s, tomorrow)
    # A delayed pre-refusal event cannot create a new cycle, even without a call.
    feed(s, monkeypatch, event)
    old = one(s, contract, "S02", event.customer_id)
    assert (old["reason"], old["linked_opportunity_id"]) == ("need_already_answered", lead["opportunity_id"])
    assert announced(s) == published

    later = replace(event, id=str(uuid4()), occurred_at=tomorrow)
    feed(s, monkeypatch, event, later)
    row = one(s, contract, "S02", event.customer_id)
    if contacted:
        assert (row["reason"], row["waiting"]) == ("contact_cooldown", True)
        assert announced(s) == published
        at(s, tomorrow + timedelta(days=7))
        row = one(s, contract, "S02", event.customer_id)
        assert [entry["reason"] for entry in row["history"]] == ["contact_cooldown"]
    assert (row["signal_id"], row["reason"]) == (later.id, "assigned")
    assert row["prior_opportunity"]["opportunity_id"] == lead["opportunity_id"]
    assert row["prior_opportunity"]["outcome"] == "declined"
    assert len(opportunities(s, event.customer_id)) == 2
    assert call(s, seller, "GET", path).etag == closed.etag


def paid_s05_setup(s, monkeypatch, automatic=False, demand=None):
    member = enrol(s, monkeypatch, "standard")
    original, rights = originals(s, member)
    if automatic:
        s.world.modules["M02"].repository.atomic(
            lambda state: setattr(state.contract_services[s.world.tenant_id, member["contract_service_id"]], "auto_renew", True))
    at(s, ends_at(rights) - timedelta(days=20))
    signal, = native(s, "S05", member["customer_id"])
    if demand:
        signal = replace(signal, demand=DemandEvidence(str(uuid4()), demand, "合成客戶表示不滿或取消", signal.occurred_at))
    feed(s, monkeypatch, signal)
    return member, signal, renewal_invoice(s, member, original)


@pytest.mark.parametrize("automatic", [False, True])
def test_h1_paid_without_extension(s, contract, monkeypatch, automatic):
    member, signal, invoice = paid_s05_setup(s, monkeypatch, automatic)
    intent = payment_intent(s, member, invoice)
    payment_result(s, intent, "paid")
    row = one(s, contract, "S05", signal.customer_id)
    if automatic:
        assert (row["reason"], row["handler"]) == ("automatic_renewal", None)
        at(s, signal.service_ends_at)
        row = one(s, contract, "S05", signal.customer_id)
    assert (row["reason"], row["handler"], row["waiting"]) == ("paid_pending_activation", "contract_operations", True)
    assert row["renewal"]["payment_id"] == intent["id"] and not opportunities(s, signal.customer_id)


def test_h1_no_offer_reminder_after_payment(s, monkeypatch):
    member = enrol(s, monkeypatch, "standard")
    original, rights = originals(s, member)
    feed(s, monkeypatch)
    invoice = renewal_invoice(s, member, original)
    payment_result(s, payment_intent(s, member, invoice), "paid")
    at(s, ends_at(rights) - timedelta(days=20))
    m10(s).sweep_worklists(s.world.tenant_id)
    assert not [w for w in work_items(s, member["customer_id"]) if w["action_type"] == "renewal_offer"]


@pytest.mark.parametrize("kind", ["cancellation", "dissatisfaction"])
def test_h1_paid_service_request(s, contract, monkeypatch, kind):
    member, signal, invoice = paid_s05_setup(s, monkeypatch, demand=kind)
    payment_result(s, payment_intent(s, member, invoice), "paid")
    row = one(s, contract, "S05", signal.customer_id)
    assert (row["reason"], row["handler"], row["opportunity_id"]) == ("renewal_closed_service_issue", "service", None)


def test_h1_open_case_stays_blocked_after_payment(s, contract, monkeypatch):
    member, signal, invoice = paid_s05_setup(s, monkeypatch)
    seller, path, current = opened(s, one(s, contract, "S05", signal.customer_id))
    confirmed = confirm_need(s, seller, path, current.etag)
    intent = payment_intent(s, member, invoice)
    assert call(s, seller, "GET", path).body["outreach_exclusion"] == "payment_result_unknown"
    payment_result(s, intent, "paid")
    case = contract("CrmSourceCase", call(s, seller, "GET", path).body)
    assert case["outreach_exclusion"] == "paid_pending_activation" and case["renewal"]["payment_id"] == intent["id"]
    assert not {"record_outcome", "recommend"}.intersection(case["allowed_actions"])
    for action, body in [("recommend", {}), ("record_outcome", dict(outcome="contacted", channel="phone",
                        contacted_at=iso(datetime.now(timezone.utc)), next_step="確認續約"))]:
        act(s, contract, seller, path, confirmed.etag, action, expect=(409,), **body)
    assert call(s, seller, "GET", path).etag == confirmed.etag


@pytest.mark.parametrize("paid_index", [0, 1])
def test_h2_unresolved_then_paid_outranks_failure(s, contract, monkeypatch, paid_index):
    member, signal, invoice = paid_s05_setup(s, monkeypatch)
    attempts = [payment_intent(s, member, invoice) for _ in range(2)]
    paid, other = attempts[paid_index], attempts[1 - paid_index]
    payment_result(s, paid, "paid")
    pending = one(s, contract, "S05", signal.customer_id)
    assert (pending["reason"], pending["renewal"]["payment_id"]) == ("payment_result_unknown", other["id"])
    payment_result(s, other, "failed")
    row = one(s, contract, "S05", signal.customer_id)
    assert (row["renewal"]["payment"], row["renewal"]["payment_id"]) == ("settled", paid["id"])
    assert (row["reason"], row["handler"]) == ("paid_pending_activation", "contract_operations")
    assert not opportunities(s, signal.customer_id)


@pytest.mark.parametrize("result,reason,handler", [
    ("paid", "paid_pending_activation", "contract_operations"),
    ("failed", "payment_obstacle", "finance"),
    (None, "payment_result_unknown", "finance"),
])
@pytest.mark.parametrize("native_feed", [True, False])
def test_j1_charge_after_first_scan(s, contract, monkeypatch, result, reason, handler, native_feed):
    member = enrol(s, monkeypatch, "standard")
    original, rights = originals(s, member)
    s.world.modules["M02"].repository.atomic(
        lambda state: setattr(state.contract_services[s.world.tenant_id, member["contract_service_id"]], "auto_renew", True))
    end = ends_at(rights)
    at(s, end - timedelta(days=20))
    customer = member["customer_id"]
    signal, = native(s, "S05", customer)
    if not native_feed:
        feed(s, monkeypatch, signal)
    first = one(s, contract, "S05", customer)
    assert (first["reason"], first["renewal"]["payment"], first["handler"]) == ("automatic_renewal", "none", None)
    intent = payment_intent(s, member, renewal_invoice(s, member, original))
    if result:
        assert payment_result(s, intent, result)["status"] == "accepted"
    if not native_feed:
        # No intervening scan, even if the original event has rotated out.
        feed(s, monkeypatch)
    else:
        current = one(s, contract, "S05", customer)
        assert current["reason"] == ("automatic_renewal" if result == "paid" else reason)
        assert current["renewal"]["payment_id"] == intent["id"]
    at(s, end + timedelta(hours=1))
    generate(s, "S05")
    rows = call(s, SUPERVISOR, "GET", "/crm/sources/S05").body["decisions"]
    row, = [r for r in rows if r["customer_id"] == customer]
    assert (row["signal_id"], row["reason"], row["handler"]) == (signal.id, reason, handler)
    assert row["renewal"]["payment_id"] == intent["id"]
    assert not [r for r in generate(s, "S05").body["decisions"] if r["customer_id"] == customer]
    if result == "paid":
        successor = follow_on(s, member)
        renewed = one(s, contract, "S05", customer)
        assert (renewed["reason"], renewed["renewal"]["successor_contract_id"]) == ("already_renewed", successor)
        assert not [w for w in work_items(s, customer) if w["worklist"] == "renewal"]
    assert not opportunities(s, customer)


def test_j1_contact_hold_does_not_hide_activation(s, contract, monkeypatch):
    member, signal, invoice = paid_s05_setup(s, monkeypatch, automatic=True)
    feed(s, monkeypatch, replace(signal, consent_granted=False))
    intent = payment_intent(s, member, invoice)
    payment_result(s, intent, "paid")
    assert one(s, contract, "S05", signal.customer_id)["reason"] == "contact_consent_required"
    at(s, signal.service_ends_at + timedelta(hours=1))
    row = one(s, contract, "S05", signal.customer_id)
    assert (row["reason"], row["handler"]) == ("paid_pending_activation", "contract_operations")
    assert row["renewal"]["payment_id"] == intent["id"] and not opportunities(s, signal.customer_id)


@pytest.mark.parametrize("results", [("paid",), ("paid", "failed"), ("failed", "paid"), ("paid", "paid"), ("paid", None)])
def test_j2_split_invoice(s, contract, monkeypatch, results):
    member, signal, invoice = paid_s05_setup(s, monkeypatch)
    ids = []
    for status in results:
        intent = payment_intent(s, member, invoice, "12000.00")
        ids.append(intent["id"])
        if status:
            assert payment_result(s, intent, status, "12000.00")["status"] == "accepted"
    row = one(s, contract, "S05", signal.customer_id)
    if None in results:
        assert (row["reason"], row["handler"]) == ("payment_result_unknown", "finance")
        assert row["renewal"]["payment_id"] == ids[-1]
    elif results.count("paid") == 2:
        assert (row["reason"], row["handler"]) == ("paid_pending_activation", "contract_operations")
        assert row["renewal"]["payment"] == "settled" and row["renewal"]["payment_id"] in ids
    else:
        assert (row["reason"], row["handler"]) == ("payment_obstacle", "finance")
        assert row["renewal"]["payment"] != "settled"
        assert row["renewal"]["payment_id"] == ids[results.index("failed") if "failed" in results else 0]
    assert not opportunities(s, signal.customer_id)


@pytest.mark.parametrize("started", [False, True])
@pytest.mark.parametrize("consent", [True, False])
@pytest.mark.parametrize("change", ["none", "billed", "terminated", "successor", "unknown", "failed", "partial", "paid"])
def test_k_automatic_original_matches_fresh_event(s, contract, monkeypatch, change, consent, started):
    member = enrol(s, monkeypatch, "standard")
    original, rights = originals(s, member)
    customer, end = member["customer_id"], ends_at(rights)
    s.world.modules["M02"].repository.atomic(
        lambda state: setattr(state.contract_services[s.world.tenant_id, member["contract_service_id"]], "auto_renew", True))
    at(s, end - timedelta(days=20))
    event, = native(s, "S05", customer)
    event = replace(event, consent_granted=consent)
    feed(s, monkeypatch, event)
    normal = ("automatic_renewal", None) if consent else ("contact_consent_required", "marketing")
    first = one(s, contract, "S05", customer)
    assert (first["reason"], first["handler"]) == normal
    assert first["renewal"]["payment"] == "none" and not opportunities(s, customer)
    assert not [w for w in work_items(s, customer) if w["worklist"] in {"renewal", "unpaid"}]
    feed(s, monkeypatch)  # The original event has left the feed.
    invoice = successor = None
    if change == "terminated":
        path = f"/contracts/{member['contract_id']}"
        current = call(s, "contract-operator", "GET", path)
        notice = termination_request(
            s, customer, member["contract_id"], requested_at=iso(s.now), effective_at=iso(end),
            reason_code="customer_request", refund_evaluation_required=False)
        assert call(s, "contract-operator", "POST", path + "/termination", notice, current.etag).status == 200
    elif change == "successor":
        successor = follow_on(s, member)
    elif change != "none":
        invoice = renewal_invoice(s, member, original)
        if change != "billed":
            amount = "12000.00" if change == "partial" else "24000.00"
            intent = payment_intent(s, member, invoice, amount)
            if change != "unknown":
                result = "failed" if change == "failed" else "paid"
                assert payment_result(s, intent, result, amount)["status"] == "accepted"
    if started:
        at(s, end + timedelta(hours=1))

    def listed():
        rows = call(s, SUPERVISOR, "GET", "/crm/sources/S05").body["decisions"]
        return {r["signal_id"]: r for r in rows if r["customer_id"] == customer}

    generate(s, "S05")
    same = listed()[event.id]
    fresh = replace(event, id=str(uuid4()), occurred_at=min(m10(s)._clock(), end - timedelta(days=1)))
    feed(s, monkeypatch, fresh)
    new = one(s, contract, "S05", customer)
    assert (same["reason"], same["handler"], same["renewal"]) == (new["reason"], new["handler"], new["renewal"])
    expected = {
        "terminated": ("non_renewal_registered", "contract_operations"),
        "successor": ("already_renewed", None),
        "unknown": ("payment_result_unknown", "finance"),
        "partial": ("payment_obstacle", "finance"),
        "failed": ("payment_obstacle", "finance"),
        "paid": ("paid_pending_activation", "contract_operations") if started else normal,
    }.get(change, ("prior_service_inactive", "contract_operations") if started else normal)
    assert (same["reason"], same["handler"]) == expected
    if change in {"none", "billed", "terminated", "successor"}:
        assert same["renewal"]["payment"] == "none" and not same["renewal"]["payment_id"]
        assert same["renewal"]["successor_contract_id"] == successor
    assert not generate(s, "S05").body["decisions"]
    assert listed() == {event.id: same, fresh.id: new}
    assert not opportunities(s, customer)
    if started and change in {"none", "billed"}:
        at(s, end + timedelta(days=7))
        assert not generate(s, "S05").body["decisions"]
        assert listed()[event.id] == same
        intent = payment_intent(s, member, invoice or renewal_invoice(s, member, original))
        assert payment_result(s, intent, "paid")["status"] == "accepted"
        generate(s, "S05")
        pending = listed()[event.id]
        assert (pending["reason"], pending["renewal"]["payment_id"]) == ("paid_pending_activation", intent["id"])
        successor = follow_on(s, member)
        generate(s, "S05")
        for row in listed().values():
            assert (row["reason"], row["renewal"]["successor_contract_id"]) == ("already_renewed", successor)
            assert [h["reason"] for h in row["history"]][-2:] == ["prior_service_inactive", "paid_pending_activation"]
        assert not generate(s, "S05").body["decisions"] and not opportunities(s, customer)


def test_k_manual_expiry_is_not_an_automatic_charge_exception(s, contract, monkeypatch):
    member = enrol(s, monkeypatch, "standard")
    _, rights = originals(s, member)
    customer, end = member["customer_id"], ends_at(rights)
    at(s, end - timedelta(days=20))
    event, = native(s, "S05", customer)
    event = replace(event, consent_granted=False)
    feed(s, monkeypatch, event)
    first = one(s, contract, "S05", customer)
    assert first["renewal"]["mode"] == "manual"
    at(s, end + timedelta(hours=1))
    assert not generate(s, "S05").body["decisions"]
    feed(s, monkeypatch, replace(event, id=str(uuid4())))
    new = one(s, contract, "S05", customer)
    assert new["reason"] == first["reason"] == "contact_consent_required"
    assert not opportunities(s, customer)


def prepare_cycle(s, monkeypatch, automatic, consent):
    member = enrol(s, monkeypatch, "standard")
    contract, rights = originals(s, member)
    end = ends_at(rights)
    if automatic:
        s.world.modules["M02"].repository.atomic(
            lambda state: setattr(state.contract_services[s.world.tenant_id, member["contract_service_id"]], "auto_renew", True))

    def advance(moment):
        s.now = moment
        for module in ("M02", "M10", "M14"):
            monkeypatch.setattr(s.service(module, "service"), "_clock", lambda: moment)
        monkeypatch.setattr("modules.subscriptions.service.utc_now", lambda: moment)
        s.world.tick()

    advance(end - timedelta(days=20))
    event, = native(s, "S05", member["customer_id"])
    event = replace(event, consent_granted=consent)
    return member, contract, end, event, advance


def renewal_cycle(s, monkeypatch, automatic=True, consent=True):
    member, contract, end, event, advance = prepare_cycle(s, monkeypatch, automatic, consent)
    feed(s, monkeypatch, event)
    first, = generate(s, "S05").body["decisions"]
    return member, contract, end, event, first, advance


def register_stop(s, customer, cid, when):
    path = f"/contracts/{cid}"
    current = call(s, "contract-operator", "GET", path)
    notice = termination_request(s, customer, cid, requested_at=iso(s.now), effective_at=iso(when),
                                 reason_code="customer_request", refund_evaluation_required=False)
    assert call(s, "contract-operator", "POST", path + "/termination", notice, current.etag).status == 200


def cycle_rows(s, customer):
    rows = call(s, SUPERVISOR, "GET", "/crm/sources/S05").body["decisions"]
    return {row["signal_id"]: row for row in rows if row["customer_id"] == customer}


@pytest.mark.parametrize("automatic", [True, False])
@pytest.mark.parametrize("consent", [True, False])
@pytest.mark.parametrize("early", [True, False])
def test_l1_stop_survives_worker(s, monkeypatch, automatic, consent, early):
    member, _, end, event, first, advance = renewal_cycle(s, monkeypatch, automatic, consent)
    cid, customer = member["contract_id"], member["customer_id"]
    assigned = consent and not automatic
    if assigned:
        seller, path, current = opened(s, first)
        confirm_need(s, seller, path, current.etag)
    when = end - timedelta(days=5 if early else 0)
    register_stop(s, customer, cid, when)
    stable = {}
    for moment in (s.now, when + timedelta(hours=1), end + timedelta(days=3)):
        advance(moment)
        landed = s.world.modules["M02"].repository.snapshot().contracts[s.world.tenant_id, cid]
        assert landed.status == ("terminated" if moment >= when else "effective")
        fresh = replace(event, id=str(uuid4()), occurred_at=min(moment, end - timedelta(days=1)))
        feed(s, monkeypatch, fresh)
        generate(s, "S05")
        rows = cycle_rows(s, customer)
        assert fresh.id in rows and event.id in rows
        for key, row in rows.items():
            if assigned and key == event.id:
                case = call(s, seller, "GET", path)
                assert case.body["outreach_exclusion"] == "non_renewal_registered"
                blocked = call(s, seller, "POST", path, {"action": "recommend"}, case.etag, expect=(409,))
                assert blocked.body["code"] == "non_renewal_registered"
            else:
                assert (row["reason"], row["handler"]) == ("non_renewal_registered", "contract_operations")
                assert row["renewal"] == rows[fresh.id]["renewal"]
            assert row == stable.setdefault(key, row)
        assert not generate(s, "S05").body["decisions"]
        assert cycle_rows(s, customer) == stable
        assert len(opportunities(s, customer)) == int(assigned)


def extend_clearance(s, member, end):
    key = (s.world.tenant_id, member["application_id"])
    clearance = s.service("M02", "service").clearance.current(*key)
    s.service("M02", "gates").set_clearance(*key, replace(clearance, expires_at=end + timedelta(days=60)))


@pytest.mark.parametrize("kind", ["successor", "paid_successor", "amendment"])
def test_l2_next_term_stop_preserves_completed_renewal(s, monkeypatch, kind):
    member, contract, end, event, first, advance = renewal_cycle(s, monkeypatch)
    assert first["reason"] == "automatic_renewal"
    cid, customer = member["contract_id"], member["customer_id"]
    repo = s.world.modules["M02"].repository
    if kind == "amendment":
        extend_clearance(s, member, end)
        period, invoice = amend_renewal(s, member, contract)
    else:
        cid = follow_on(s, member)
        if kind == "paid_successor":
            invoice = renewal_invoice(s, member, contract)
    if kind != "successor":
        intent = payment_intent(s, member, invoice)
        assert payment_result(s, intent, "paid")["status"] == "accepted"
    s.world.tick()
    advance(end + timedelta(hours=1))
    if kind == "amendment":
        right, = [r for r in repo.snapshot().entitlements.values() if r.contract_service_id == period.id]
        assert right.status == "active"
    generate(s, "S05")
    renewed = cycle_rows(s, customer)[event.id]
    assert renewed["reason"] == "already_renewed"
    when = end + timedelta(days=30)
    register_stop(s, customer, cid, when)
    observed = []
    for moment in (s.now, when + timedelta(hours=1)):
        advance(moment)
        assert repo.snapshot().contracts[s.world.tenant_id, cid].status == (
            "terminated" if moment >= when else "effective")
        generate(s, "S05")
        observed.append(cycle_rows(s, customer)[event.id])
    if kind == "amendment":
        assert repo.snapshot().entitlements[s.world.tenant_id, right.id].status == "revoked"
    assert [row["reason"] for row in observed] == ["already_renewed"] * 2
    assert observed == [renewed, renewed]
    assert not opportunities(s, customer)


@pytest.mark.parametrize("paid", [True, False])
def test_l_control_no_continuation(s, monkeypatch, paid):
    member, contract, end, event, _, advance = renewal_cycle(s, monkeypatch)
    if paid:
        intent = payment_intent(s, member, renewal_invoice(s, member, contract))
        assert payment_result(s, intent, "paid")["status"] == "accepted"
    advance(end + timedelta(hours=1))
    generate(s, "S05")
    row = cycle_rows(s, member["customer_id"])[event.id]
    assert row["reason"] == ("paid_pending_activation" if paid else "prior_service_inactive")
    assert row["handler"] == "contract_operations"
    assert not opportunities(s, member["customer_id"])


@pytest.mark.parametrize("mode", ["automatic", "paid", "manual"])
@pytest.mark.parametrize("early", [True, False])
def test_m1_cancel_before_continuation(s, monkeypatch, mode, early):
    manual = mode == "manual"
    member, contract, end, event, advance = prepare_cycle(s, monkeypatch, not manual, True)
    customer = member["customer_id"]
    if mode == "paid":
        # Payment triggers M02 re-evaluation. Keep the original service eligible through expiry.
        extend_clearance(s, member, end)
        intent = payment_intent(s, member, renewal_invoice(s, member, contract))
        assert payment_result(s, intent, "paid")["status"] == "accepted"
    cid = follow_on(s, member, status="accepted", effective_at=None)
    feed(s, monkeypatch, event)
    signed, = generate(s, "S05").body["decisions"]
    assert (signed["reason"], signed["renewal"]["successor_contract_id"]) == ("already_renewed", cid)
    when = end - timedelta(days=15 if early else 0)
    register_stop(s, customer, cid, when)
    for moment in (s.now, when + timedelta(hours=1), end + timedelta(days=1)):
        advance(moment)
        later = s.world.modules["M02"].repository.snapshot().contracts[s.world.tenant_id, cid]
        assert later.status == ("terminated" if moment >= when else "accepted")
        assert later.effective_at is None and later.termination_effective_at == when
        generate(s, "S05")
        fresh = replace(event, id=str(uuid4()), occurred_at=min(moment, end - timedelta(days=1)))
        feed(s, monkeypatch, fresh)
        generate(s, "S05")
        rows = cycle_rows(s, customer)
        original, new = rows[event.id], rows[fresh.id]
        assert original["renewal"] == new["renewal"]
        assert new["renewal"]["successor_contract_id"] is None
        if manual:
            # The original assignment is immutable. A fresh event joins it only within the window.
            assert original["reason"] == "assigned"
            if moment < end:
                assert new["reason"] == "duplicate_open_opportunity"
                assert new["linked_opportunity_id"] == original["opportunity_id"]
            else:
                assert new["reason"] == "prior_service_inactive"
        else:
            expired = "paid_pending_activation" if mode == "paid" else "prior_service_inactive"
            expected = (expired, "contract_operations") if moment >= end else ("automatic_renewal", None)
            for row in (original, new):
                assert (row["reason"], row["handler"]) == expected
        assert not generate(s, "S05").body["decisions"]
        assert cycle_rows(s, customer) == rows
        assert len(opportunities(s, customer)) == int(manual)


def test_m1_immediate_cancellation_restores_proposal(s, monkeypatch):
    member, _, end, _, first, advance = renewal_cycle(s, monkeypatch, automatic=False)
    seller, path, current = opened(s, first)
    confirm_need(s, seller, path, current.etag)
    cid = follow_on(s, member, status="accepted", effective_at=None)
    assert call(s, seller, "GET", path).body["outreach_exclusion"] == "already_renewed"
    advance(end - timedelta(days=15))
    register_stop(s, member["customer_id"], cid, s.now)
    s.world.tick()
    case = call(s, seller, "GET", path)
    assert case.body["outreach_exclusion"] is None
    assert call(s, seller, "POST", path, {"action": "recommend"}, case.etag).status == 200


def test_m1_skip_cancelled_successor_in_id_order(s, monkeypatch):
    member, _, end, event, _, advance = renewal_cycle(s, monkeypatch)
    cancelled, valid = sorted([str(uuid4()), str(uuid4())])
    follow_on(s, member, contract_id=cancelled, status="accepted", effective_at=None)
    register_stop(s, member["customer_id"], cancelled, s.now)
    s.world.tick()
    follow_on(s, member, contract_id=valid, status="accepted", effective_at=None)
    for moment in (s.now, end - timedelta(days=14)):
        advance(moment)
        generate(s, "S05")
        row = cycle_rows(s, member["customer_id"])[event.id]
        assert (row["reason"], row["renewal"]["successor_contract_id"]) == ("already_renewed", valid)
