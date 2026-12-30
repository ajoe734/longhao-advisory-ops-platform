"""UC-11 exceptions driven through the composed CRM routes.

``test_ok_*`` asserts behaviour that meets the work packet. ``test_gap_*`` pins
a defect that exists today: a pass there means the gap is REPRODUCED, never that
the design is met. UX5-OPPORTUNITY fixed the CRM gaps and turned their tests into
``test_ok_*``. Both test_f_e04_* cases check composed behaviour.
The remaining gap concerns M01. For M14 payment checks see
tests/modules/finance_control/ux5-payment-collection.md.

Only the upstream signal feed, the clock and the external providers are
synthetic. Cases already covered elsewhere are cited in the report, not copied.
"""
from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
import re
import sys
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[2]
for entry in (ROOT, ROOT / "apps/api/src"):
    if str(entry) not in sys.path:
        sys.path.insert(0, str(entry))

from longhao_platform import synthetic_seed as seed
from longhao_platform.app import PlatformRuntime
from longhao_platform.contracts import PlatformConfig
from longhao_platform.http import create_app
from longhao_platform.synthetic_seed import Seeder, iso
from longhao_platform.synthetic_world import existing_world
from modules.crm.source_policy import DemandEvidence
from modules.crm.synthetic_sources import OFFERS
from qa.test_ux_v4_crm import actor_for, call, case_path, confirm_need, generate, reassess
from qa.test_ux_v4_service import handoff, open_case, verified_call
from tests.modules.crm.termination import termination_request
from tests.modules.service_cases.test_ux5_annual_review import Availability
from tests.modules.service_cases.test_ux5_crm_annual_lifecycle import (
    delivered_invitation, diagnostic, effects, original,  # noqa: F401
)
from tests.modules.pricing.test_ux5_plan_versions import TERMS, bases, decide, draft, reading, submit


@pytest.fixture
def s(monkeypatch):
    monkeypatch.delenv("LONGHAO_M10_STATE_PATH", raising=False)
    monkeypatch.setenv("LONGHAO_DECISION_SQLITE_PATH", ":memory:")
    runtime = PlatformRuntime.bootstrap(PlatformConfig(environment="test"))
    with TestClient(create_app(runtime)) as client:
        yield Seeder(client, existing_world(runtime))


def m10(s):
    return s.service("M10", "service")


def enrol(s, monkeypatch, level):
    """A member holding one effective contract at this level, onboarded over HTTP."""
    monkeypatch.setattr(seed, "SERVICE_CODE", OFFERS[level].service_code)
    row = seed.onboard_customer(s, seed.seed_configuration(s), "member-a", "合成會員", "+886900000301",
                                annual_fee=OFFERS[level].amount)
    assert row["stage"] == "effective"
    return row


def originals(s, member):
    """The contract and entitlements as M02 publishes them."""
    items = call(s, "contract-operator", "GET", f"/customers/{member['customer_id']}/entitlements").body["items"]
    contract = call(s, "contract-operator", "GET", f"/contracts/{member['contract_id']}").body
    assert contract["state"] == "effective" and [row["state"] for row in items] == ["active"]
    return contract, items


def native(s, source, customer=None):
    """The signals the synthetic upstream already offers for this source."""
    rows = m10(s).source_inputs.signals(s.world.tenant_id, source)
    return [row for row in rows if customer is None or row.customer_id == customer]


def feed(s, monkeypatch, *rows):
    """Replace the upstream feed only. Every rule still runs in the product."""
    monkeypatch.setattr(m10(s).source_inputs, "signals",
                        lambda tenant, source: tuple(row for row in rows if row.source == source))


def opened(s, row):
    """The assigned salesperson, the case path and the current source case."""
    assert row["reason"] == "assigned"
    seller = actor_for(s, row)
    return seller, case_path(row), call(s, seller, "GET", case_path(row))


def opportunities(s, customer):
    return [row for row in m10(s).repository.snapshot().opportunities.values() if row.customer_id == customer]


def at(s, moment):
    m10(s)._clock = lambda: moment


def ends_at(items):
    return datetime.fromisoformat(items[0]["valid_until"].replace("Z", "+00:00"))


def work_items(s, customer):
    rows = call(s, "sales-supervisor", "GET", "/crm/worklists?limit=200&as_of=2099-01-01T00:00:00Z").body["items"]
    return [row for row in rows if row["customer_id"] == customer]


def published(s):
    """operationId of every HTTP route the composed app publishes."""
    return {op["operationId"] for item in s.client.app.openapi()["paths"].values() for op in item.values()}


# ---- UC-11-A -----------------------------------------------------------------


def test_ok_a_e01_attendance_stays_and_a_later_request_is_its_own_event(s, monkeypatch):
    attended = next(row for row in native(s, "S02") if not row.consent_granted)
    asked = replace(native(s, "S07")[0], id=str(uuid4()), customer_id=attended.customer_id)
    feed(s, monkeypatch, attended, asked)
    first, = generate(s, "S02").body["decisions"]
    assert first["reason"] == "contact_consent_required" and first["opportunity_id"] is None
    assert not opportunities(s, attended.customer_id)
    later, = generate(s, "S07").body["decisions"]
    assert later["reason"] == "assigned"
    assert call(s, "sales-supervisor", "GET", "/crm/sources/S02").body["decisions"] == [first]
    assert len(opportunities(s, attended.customer_id)) == 1


def test_ok_a_e01_a_manual_opportunity_needs_a_contact_basis_too(s, monkeypatch):
    attended = next(row for row in native(s, "S02") if not row.consent_granted)
    feed(s, monkeypatch, attended)
    assert generate(s, "S02").body["decisions"][0]["reason"] == "contact_consent_required"
    denied = call(s, "sales", "POST", "/crm/opportunities", {
        "customer_id": attended.customer_id, "type": "new_subscription", "service_code": "RESEARCH_ACCESS",
        "reason_code": "attended_event", "owner_id": s.actor("sales"), "due_at": iso(s.now + timedelta(days=1)),
    }, expect=(409,))
    assert denied.body["code"] == "contact_consent_required"
    assert not opportunities(s, attended.customer_id) and not work_items(s, attended.customer_id)


def test_ok_a_e02_a_second_source_joins_the_original(s):
    first = generate(s, "S01").body["decisions"]
    second = next(row for row in generate(s, "S02").body["decisions"] if row["reason"] == "duplicate_open_opportunity")
    original = next(row for row in first if row["customer_id"] == second["customer_id"])
    joined = call(s, "sales-supervisor", "GET", case_path(original)).body
    # Each side names the other and each source keeps its own time. The first source stays the source.
    assert second["opportunity_id"] is None and second["linked_opportunity_id"] == original["opportunity_id"]
    assert joined["source"] == "S01" and joined["opportunity"]["version"] == 2
    assert {(row["signal_id"], row["source"], row["occurred_at"], row["original"]) for row in joined["sources"]} == {
        (original["signal_id"], "S01", original["occurred_at"], True), (second["signal_id"], "S02", second["occurred_at"], False)}
    # A repeated run creates and changes nothing, and the customer has one opportunity.
    assert generate(s, "S02").body["decisions"] == []
    assert len(opportunities(s, original["customer_id"])) == 1
    assert call(s, "sales-supervisor", "GET", case_path(original)).body == joined


# ---- UC-11-B -----------------------------------------------------------------


def test_ok_b_e01_a_count_alone_is_not_demand(s, monkeypatch):
    member = enrol(s, monkeypatch, "online")
    signal, = native(s, "S03", member["customer_id"])
    read_only = replace(signal, id=str(uuid4()), signals=99, demand=None)
    low = replace(signal, id=str(uuid4()), signals=1)
    feed(s, monkeypatch, read_only, low)
    rows = {row["signal_id"]: row for row in generate(s, "S03").body["decisions"]}
    waiting = rows[read_only.id]
    assert (waiting["reason"], waiting["demand"], waiting["handler"]) == ("demand_confirmation_required", None, "marketing")
    assert {row["code"]: row["passed"] for row in waiting["checks"]}["signal_count"] is True
    assert rows[low.id]["reason"] == "threshold_not_met"
    assert not opportunities(s, member["customer_id"])
    # Refreshed data arrives as a new event with the customer's own words. The first snapshots are kept.
    asked = replace(signal, id=str(uuid4()))
    feed(s, monkeypatch, read_only, low, asked)
    row, = generate(s, "S03").body["decisions"]
    kept = call(s, "sales-supervisor", "GET", "/crm/sources/S03").body["decisions"]
    assert all(old in kept for old in rows.values()) and len(kept) == 3
    assert row["reason"] == "assigned" and row["demand"]["evidence_id"] == asked.demand.id


def test_ok_b_e02_a_solved_complaint_still_needs_a_confirmed_need(s, monkeypatch):
    member = enrol(s, monkeypatch, "online")
    before = originals(s, member)
    row = next(r for r in generate(s, "S03").body["decisions"] if r["customer_id"] == member["customer_id"])
    seller, path, first = opened(s, row)
    reassess(s, member, "RESEARCH_ACCESS", "STANDARD_ADVISORY")
    before = originals(s, member)
    current = confirm_need(s, seller, path, first.etag)
    assert "recommend" in current.body["allowed_actions"]
    complaint = open_case(s, member["customer_id"], "complaint", contract_id=member["contract_id"])
    # The open complaint pauses the upgrade, and the sales case names it.
    denied = call(s, seller, "POST", path, {"action": "recommend"}, current.etag, expect=(409,))
    assert denied.body["code"] == "service_restricted"
    paused = call(s, seller, "GET", path).body
    assert paused["outreach_exclusion"] == "service_restricted" and paused["allowed_actions"] == ["close_failed"]
    assert [(row["id"], row["category"], row["open"]) for row in paused["service_cases"]] == [(complaint.body["id"], "complaint", True)]
    case = f"/service-cases/{complaint.body['id']}"
    assigned = handoff(s, complaint.body["id"], complaint.etag, "compliance", s.asset("合成交接").asset_id,
                       target=s.actor("compliance-reviewer"))
    notice = verified_call(s, complaint.body["id"], assigned.etag)
    ready = call(s, "compliance-reviewer", "GET", case)
    solved = call(s, "compliance-reviewer", "POST", case + "/resolution", {
        "resolution_code": "independent_review_done", "resolution_summary": "合成履約問題已處理",
        "customer_notice_evidence_id": notice,
    }, ready.etag)
    assert solved.body["state"] == "resolved"
    # Solving it does not revive the pitch. The customer has to say the need is still there.
    waiting = call(s, seller, "GET", path)
    assert waiting.body["outreach_exclusion"] == "need_reconfirmation_required"
    assert "recommend" not in waiting.body["allowed_actions"]
    denied = call(s, seller, "POST", path, {"action": "recommend"}, waiting.etag, expect=(409,))
    assert denied.body["code"] == "need_reconfirmation_required"
    resumed = confirm_need(s, seller, path, waiting.etag)
    assert resumed.body["outreach_exclusion"] is None and "recommend" in resumed.body["allowed_actions"]
    assert call(s, seller, "POST", path, {"action": "recommend"}, resumed.etag).body["recommended_at"]
    # M13 has resolved the complaint but has not closed it. Only the
    # operator's renewal action is withheld. All contract data and rights remain identical.
    contract, rights = before
    actions = contract["allowed_actions"].copy()
    actions.remove("record_renewal_instruction")
    assert originals(s, member) == ({**contract, "allowed_actions": actions}, rights)
    assert len(opportunities(s, member["customer_id"])) == 1


def test_ok_b_e03_declined_upgrade_keeps_service_and_denominator(s, monkeypatch):
    member = enrol(s, monkeypatch, "online")
    customer, before = member["customer_id"], originals(s, member)
    signal, = native(s, "S03", customer)
    feed(s, monkeypatch, signal)
    row, = generate(s, "S03").body["decisions"]
    seller, path, current = opened(s, row)
    body = {"action": "close_failed", "outcome": "declined"}
    closed = call(s, seller, "POST", path, body, current.etag, key="ux5-decline-1")
    assert (closed.body["opportunity"]["state"], closed.body["failure_reason"]) == ("lost", "declined")
    assert closed.body["original_service_active"] is True and closed.body["allowed_actions"] == []
    assert call(s, seller, "POST", path, body, current.etag, key="ux5-decline-1").body == closed.body
    s.world.tick()
    assert generate(s, "S03").body["decisions"] == [] and len(opportunities(s, customer)) == 1
    assert originals(s, member) == before
    # The question the customer already refused an offer for opens nothing, however often it is delivered.
    later = datetime.now(timezone.utc)
    repeated = replace(signal, id=str(uuid4()), occurred_at=later)
    feed(s, monkeypatch, signal, repeated)
    old, = generate(s, "S03").body["decisions"]
    assert (old["reason"], old["linked_opportunity_id"], old["opportunity_id"]) == ("need_already_answered", row["opportunity_id"], None)
    assert len(opportunities(s, customer)) == 1
    # A new need is a new question and a new cycle. The declined case stays closed and is named on the new one.
    later = datetime.now(timezone.utc)
    feed(s, monkeypatch, signal, repeated, replace(
        signal, id=str(uuid4()), occurred_at=later, demand=DemandEvidence(str(uuid4()), "request", "合成新要求：希望每月說明", later)))
    again, = generate(s, "S03").body["decisions"]
    assert again["reason"] == "assigned" and again["opportunity_id"] != row["opportunity_id"]
    prior = opened(s, again)[2].body["prior_opportunity"]
    assert (prior["opportunity_id"], prior["outcome"]) == (row["opportunity_id"], "declined") and prior == again["prior_opportunity"]
    assert sorted(o.status for o in opportunities(s, customer)) == ["lost", "open"]
    at(s, later + timedelta(days=15))
    cohort, = call(s, "sales-supervisor", "GET", "/crm/sources/S03/cohorts").body["cohorts"]
    assert (cohort["assigned"], cohort["denominator"], cohort["successes"]) == (2, 2, 0)
    assert row["opportunity_id"] in cohort["opportunity_ids"]
    assert not m10(s).repository.snapshot().conversions


# ---- UC-11-C -----------------------------------------------------------------


def test_ok_c_e01_full_capacity_waits_and_comes_back_to_the_same_case(s, monkeypatch):
    member = enrol(s, monkeypatch, "standard")
    customer, before = member["customer_id"], originals(s, member)
    # The approved plan rules say whether this service is full, and until when.
    now = datetime.now(timezone.utc)
    free_on = (now + timedelta(days=30)).date()
    terms = replace(TERMS, service_code=OFFERS["guided"].service_code, capacity_limit=1,
                    effective_from=now - timedelta(hours=1), valid_until=now + timedelta(days=90))
    basis = tuple(replace(row, effective_from=now - timedelta(days=1), valid_until=now + timedelta(days=120)) for row in bases(terms))
    plan = decide(submit(draft(terms, basis, now - timedelta(hours=3)), now - timedelta(hours=3)), at=now - timedelta(hours=2))
    full, free = reading(plan, now, committed=1, next_available_on=free_on), reading(plan, now, committed=0)
    assert plan.status(1, now=now, availability=full) == "capacity_insufficient"
    plans = m10(s).source_inputs.plans

    plans[terms.service_code] = (plan, full)
    row = next(r for r in generate(s, "S04").body["decisions"] if r["customer_id"] == customer)
    assert (row["reason"], row["handler"], row["opportunity_id"]) == ("capacity_insufficient", "service_supervisor", None)
    assert row["capacity"] == {"status": "full", "next_available_on": free_on.isoformat()} and not opportunities(s, customer)
    plans[terms.service_code] = (plan, free)
    again = next(r for r in generate(s, "S04").body["decisions"] if r["customer_id"] == customer)
    assert again["signal_id"] == row["signal_id"] and [h["reason"] for h in again["history"]] == ["capacity_insufficient"]

    seller, path, current = opened(s, again)
    reassess(s, member, "STANDARD_ADVISORY", "GUIDED_ADVISORY")
    before = originals(s, member)
    ready = confirm_need(s, seller, path, current.etag)
    waitlist = {"action": "record_outcome", "outcome": "waitlisted", "next_step": "等候容量"}
    assert call(s, seller, "POST", path, waitlist, ready.etag, expect=(409,)).body["code"] == "capacity_available"
    # Capacity taken by someone else after the assignment holds the offer. Nobody can promise an immediate start.
    plans[terms.service_code] = (plan, full)
    assert call(s, seller, "POST", path, {"action": "recommend"}, ready.etag, expect=(409,)).body["code"] == "capacity_insufficient"
    held = call(s, seller, "POST", path, waitlist, ready.etag)
    assert (held.body["outcome"], held.body["capacity"]["next_available_on"]) == ("waitlisted", free_on.isoformat())
    # A reading nobody can confirm is not free capacity either.
    plans[terms.service_code] = (plan, replace(full, version_digest="other"))
    assert call(s, seller, "POST", path, {"action": "recommend"}, held.etag, expect=(409,)).body["code"] == "capacity_unknown"
    plans[terms.service_code] = (plan, free)
    assert call(s, seller, "POST", path, {"action": "recommend"}, held.etag).body["recommended_at"]
    # The original service is untouched and nothing was duplicated.
    assert originals(s, member) == before and len(opportunities(s, customer)) == 1


def test_ok_c_e02_fee_potential_only_ends_with_its_own_reason(s, monkeypatch):
    member = enrol(s, monkeypatch, "standard")
    customer, before = member["customer_id"], originals(s, member)
    row = next(r for r in generate(s, "S04").body["decisions"] if r["customer_id"] == customer)
    seller, path, current = opened(s, row)
    met = call(s, seller, "POST", path.removesuffix("/source-case") + "/activities", {
        "activity_type": "meeting", "occurred_at": iso(datetime.now(timezone.utc)),
        "activity_evidence_asset_id": s.asset("合成訪談").asset_id,
        "customer_response_evidence_id": s.asset("合成客戶回覆").asset_id,
        "needs_summary": "只有費用潛力，客戶確認沒有新增服務需求", "next_action": "結束本次升級評估",
        "next_action_due_at": iso(s.now + timedelta(days=1)), "outcome": "contacted",
    }, current.etag)
    # A meeting without a stated need opens neither the assessment nor the offer.
    assert not {"recommend", "request_assessment"} & set(call(s, seller, "GET", path).body["allowed_actions"])
    denied = call(s, seller, "POST", path, {"action": "recommend"}, met.etag, expect=(409,))
    assert denied.body["code"] == "need_confirmation_required"
    # The case ends with the real reason. Free wording is still refused.
    for reason in ("no_new_demand", "fee_potential_only"):
        call(s, seller, "POST", path, {"action": "close_failed", "outcome": reason}, met.etag, expect=(422,))
    closed = call(s, seller, "POST", path, {"action": "close_failed", "outcome": "no_new_service_need"}, met.etag)
    assert closed.body["opportunity"]["state"] == "lost" and closed.body["failure_reason"] == "no_new_service_need"
    # No repricing or renewal case appears by itself and the original service continues.
    s.world.tick()
    for source in ("S03", "S04", "S05", "S07"):
        rows = generate(s, source).body["decisions"]
        assert not [r for r in rows if r["customer_id"] == customer]
    assert [o.id for o in opportunities(s, customer)] == [row["opportunity_id"]]
    assert {w["state"] for w in work_items(s, customer)} == {"completed"}
    assert closed.body["original_service_active"] is True and originals(s, member) == before


def test_ok_c_e03_outdated_data_is_not_a_failed_assessment(s, monkeypatch):
    member = enrol(s, monkeypatch, "standard")
    signal, = native(s, "S04", member["customer_id"])
    unfit = replace(signal, id=str(uuid4()), eligible=False)
    feed(s, monkeypatch, unfit, signal)
    now = datetime.now(timezone.utc)
    at(s, now + timedelta(days=200))  # The member's own assessment was valid for 180 days.
    rows = {row["signal_id"]: row for row in generate(s, "S04").body["decisions"]}
    assert (rows[unfit.id]["reason"], rows[unfit.id]["waiting"]) == ("not_suitable", False)
    waiting = rows[signal.id]
    assert (waiting["reason"], waiting["handler"], waiting["waiting"]) == ("data_required", "customer", True)
    items = {row["item"]: row for row in waiting["data_items"]}
    assert items["suitability_assessment"]["status"] == "expired" and items["suitability_assessment"]["required"] is True
    # Holdings nobody provided are shown as missing. They are never assumed.
    assert items["portfolio_holdings"]["status"] == "missing"
    assert all(row["purpose"] for row in items.values()) and not opportunities(s, member["customer_id"])
    # With a valid assessment the same event is evaluated again.
    at(s, now + timedelta(minutes=5))
    row, = generate(s, "S04").body["decisions"]
    assert (row["signal_id"], row["reason"]) == (signal.id, "assigned")
    seller, _, _ = opened(s, row)
    # Sales cannot fill the customer's data in for them.
    application = f"/applications/{member['application_id']}"
    etag = call(s, "cms-operator", "GET", application).etag
    call(s, seller, "POST", application + "/kyc-submissions",
         {"form_version": "m03-kyc-form-v1", "customer_signature_id": member["signature_id"]}, etag, expect=(403,))


# ---- UC-11-D -----------------------------------------------------------------


def test_ok_d_e01_a_contradicted_end_date_waits_for_contract_operations(s, monkeypatch):
    member = enrol(s, monkeypatch, "standard")
    _, items = originals(s, member)
    now = datetime.now(timezone.utc)
    real, claimed = ends_at(items), now + timedelta(days=20)
    assert real - now > timedelta(days=300)
    signal = next(row for row in native(s, "S05") if row.customer_id == member["customer_id"])
    wrong = replace(signal, id=str(uuid4()), occurred_at=now, service_ends_at=claimed)
    feed(s, monkeypatch, wrong)
    row, = generate(s, "S05").body["decisions"]
    # The contract disagrees, so nothing is opened and both dates can be compared.
    assert (row["reason"], row["handler"], row["waiting"]) == ("contract_dates_conflict", "contract_operations", True)
    assert datetime.fromisoformat(row["renewal"]["ends_at"]) == real and not opportunities(s, member["customer_id"])
    # The corrected event is judged on the real date and the first result is kept.
    feed(s, monkeypatch, wrong,
         replace(wrong, id=str(uuid4()), occurred_at=datetime.now(timezone.utc), service_ends_at=real))
    fixed, = generate(s, "S05").body["decisions"]
    assert fixed["reason"] == "outside_renewal_window"
    assert row in call(s, "sales-supervisor", "GET", "/crm/sources/S05").body["decisions"]
    assert not opportunities(s, member["customer_id"])


def test_ok_d_e02_a_declined_renewal_is_not_offered_again_this_period(s, monkeypatch):
    member = enrol(s, monkeypatch, "standard")
    customer, before = member["customer_id"], originals(s, member)
    ends = ends_at(before[1])
    at(s, ends - timedelta(days=40))
    row = next(r for r in generate(s, "S05").body["decisions"] if r["customer_id"] == customer)
    seller, path, current = opened(s, row)
    closed = call(s, seller, "POST", path, {"action": "close_failed", "outcome": "declined"}, current.etag)
    # The case ends, the contract runs on and the same period opens no second case.
    assert closed.body["opportunity"]["state"] == "lost" and closed.body["original_service_active"] is True
    assert generate(s, "S05").body["decisions"] == [] and originals(s, member) == before
    s.world.tick()
    assert not [w for w in work_items(s, customer) if w["worklist"] == "renewal"]
    # No later sweep asks anyone to offer the renewal the customer refused.
    for days in (29, 15, 1):
        at(s, ends - timedelta(days=days))
        s.world.tick()
        assert not [w for w in work_items(s, customer) if w["worklist"] == "renewal"]
    assert originals(s, member) == before and len(opportunities(s, customer)) == 1


def test_ok_d_e03_unanswered_review_is_rescheduled_on_the_same_case(original):
    s, service, agent, analyst, case, now, _, replays = original
    before = effects(s)
    path = f"/service-cases/{case}/annual-review"
    initial = s.call("service-agent", "GET", path).body
    first, second = (now + timedelta(days=n) for n in (2, 3))
    service.review_availability = Availability()
    for slot in (first, second):
        service.review_availability.slots.add((agent.tenant_id, case, analyst.actor_id, slot))

    def update(action, **fields):
        version = s.call("service-agent", "GET", f"/service-cases/{case}").etag
        return s.call("service-agent", "POST", path, {"action": action, **fields}, etag=version).body

    booked = update("scheduled", appointment_at=iso(first))
    proof = delivered_invitation(s, service, agent, case, now, booked["version"])
    service._clock = lambda: now + timedelta(days=1)
    assert update("no_response", notice_id=proof)["case_state"] == "waiting_customer"
    revised = update("rescheduled", appointment_at=iso(second), reason="未回覆，改用備選時段")
    assert revised == s.call("service-agent", "GET", path).body
    for field in ("case_id", "obligation_id", "cycle_id", "initial_due_at"):
        assert revised[field] == initial[field]
    assert [step["action"] for step in revised["history"]] == ["scheduled", "no_response", "rescheduled"]
    for replay in replays:
        replay()
    crm, cases, *financial = effects(s)
    assert cases.annual_review_cases == before[1].annual_review_cases and len(cases.cases) == 1
    assert not cases.fulfillments and not cases.cost_snapshots
    assert crm.opportunities == before[0].opportunities and not crm.conversions
    assert financial == list(before[2:])


# ---- UC-11-E -----------------------------------------------------------------


def request_for(s, member, offer):
    """A consented S07 request from this member, as the upstream would deliver it."""
    return replace(native(s, "S07")[0], id=str(uuid4()), customer_id=member["customer_id"], offer_code=offer)


def test_ok_e_e01_a_right_already_held_goes_to_service(s, monkeypatch):
    member = enrol(s, monkeypatch, "standard")
    customer, before = member["customer_id"], originals(s, member)
    held = before[1][0]
    assert held["service_code"] == OFFERS["standard"].service_code
    feed(s, monkeypatch, request_for(s, member, "standard"))
    row, = generate(s, "S07").body["decisions"]
    assert (row["reason"], row["handler"], row["opportunity_id"]) == ("already_entitled", "service", None)
    assert row["existing_entitlement_id"] == held["id"] and not opportunities(s, customer)
    # Asking for a different service is still a real request.
    feed(s, monkeypatch, request_for(s, member, "guided"))
    other, = generate(s, "S07").body["decisions"]
    assert other["reason"] == "assigned" and other["offer"]["code"] == "guided"
    assert originals(s, member) == before


def test_ok_e_e02_a_misfiled_case_moves_to_service_and_leaves_the_denominator(s, monkeypatch):
    member = enrol(s, monkeypatch, "standard")
    feed(s, monkeypatch, request_for(s, member, "guided"))
    row, = generate(s, "S07").body["decisions"]
    seller, path, current = opened(s, row)
    # The assignee cannot take their own case out of the denominator, and it is not a sales failure.
    body = {"action": "reclassify", "classification": "service_request", "reason": "客戶問的是登入問題"}
    call(s, seller, "POST", path, body, current.etag, expect=(403,))
    call(s, seller, "POST", path, {"action": "close_failed", "outcome": "misclassified"}, current.etag, expect=(422,))
    call(s, "sales-supervisor", "POST", path, {"action": "close_failed", "outcome": "unsuitable"}, current.etag,
         expect=(403,))
    call(s, "sales-supervisor", "POST", path, {"action": "reclassify"}, current.etag, expect=(422,))
    moved = call(s, "sales-supervisor", "POST", path, body, current.etag, key="ux5-reclassify-1")
    assert call(s, "sales-supervisor", "POST", path, body, current.etag, key="ux5-reclassify-1").body == moved.body
    record = moved.body["reclassified"]
    assert (record["actor_id"], record["reason"]) == (s.actor("sales-supervisor"), "客戶問的是登入問題")
    service, = s.service("M13", "service").repository.snapshot().cases.values()
    assert (service.id, service.customer_id) == (record["service_case_id"], member["customer_id"])
    # The source record survives. The case is counted as misfiled, not in the seller's denominator.
    assert call(s, "sales-supervisor", "GET", "/crm/sources/S07").body["decisions"][0]["signal_id"] == row["signal_id"]
    at(s, datetime.now(timezone.utc) + timedelta(days=8))
    cohort, = call(s, "sales-supervisor", "GET", "/crm/sources/S07/cohorts").body["cohorts"]
    assert (cohort["assigned"], cohort["denominator"], cohort["misclassified"]) == (1, 0, 1)
    assert [(p["owner_id"], p["denominator"]) for p in cohort["salespeople"]] == [(s.actor(seller), 0)]


def test_ok_e_e03_a_withdrawal_ends_that_request_and_keeps_its_time(s, monkeypatch):
    member = enrol(s, monkeypatch, "standard")
    customer, before = member["customer_id"], originals(s, member)
    signal = request_for(s, member, "guided")
    feed(s, monkeypatch, signal)
    row, = generate(s, "S07").body["decisions"]
    seller, path, current = opened(s, row)
    call(s, seller, "POST", path.removesuffix("/source-case") + "/next-actions", {
        "owner_id": s.actor(seller), "action_type": "call", "due_at": iso(s.now + timedelta(days=1)),
        "reason_code": "customer_request",
    }, current.etag)
    etag = call(s, seller, "GET", path).etag
    call(s, seller, "POST", path, {"action": "close_failed", "outcome": "withdrawn"}, etag, expect=(422,))
    asked = datetime.now(timezone.utc)
    body = {"action": "close_failed", "outcome": "withdrawn", "withdrawn_at": iso(asked)}
    closed = call(s, seller, "POST", path, body, etag)
    assert (closed.body["opportunity"]["state"], closed.body["failure_reason"]) == ("lost", "withdrawn")
    assert datetime.fromisoformat(closed.body["withdrawn_at"]) == asked
    todo, = [w for w in work_items(s, customer) if w["opportunity_id"] == row["opportunity_id"]]
    assert todo["state"] == "completed"
    # A second withdrawal cannot move the first time, and other sales contact is not stopped by it.
    call(s, seller, "POST", path, {**body, "withdrawn_at": iso(datetime.now(timezone.utc))}, closed.etag, expect=(409,))
    assert call(s, seller, "GET", path).body["withdrawn_at"] == closed.body["withdrawn_at"]
    assert not m10(s).repository.snapshot().suppressions
    # The same message opens nothing. After a full stop, a new one opens nothing either.
    assert generate(s, "S07").body["decisions"] == []
    proof = s.asset("合成停止聯絡要求", customer_id=customer)
    call(s, "service-agent", "POST", "/crm/suppressions", {
        "customer_id": customer, "scope": "sales_contact", "reason_category": "customer_request",
        "reason_ref": proof.asset_id, "expires_at": None,
    })
    feed(s, monkeypatch, signal, replace(signal, id=str(uuid4()), occurred_at=datetime.now(timezone.utc)))
    repeat, = generate(s, "S07").body["decisions"]
    assert repeat["reason"] == "outreach_suppressed" and repeat["opportunity_id"] is None
    assert len(opportunities(s, customer)) == 1 and originals(s, member) == before


def test_gap_e_e03_the_member_cannot_withdraw_the_request_themselves(s, monkeypatch):
    member = enrol(s, monkeypatch, "standard")
    customer = member["customer_id"]
    # GAP: M01 has no purpose for a single request, so only the salesperson can record the withdrawal.
    profile = call(s, "cms-operator", "GET", f"/customers/{customer}")
    proof = s.asset("合成撤回要求", customer_id=customer)
    call(s, "member-a", "POST", f"/customers/{customer}/consents", {
        "purpose": "requested_contact", "document_version": "synthetic-withdrawal", "document_sha256": proof.sha256,
        "evidence_asset_id": proof.asset_id, "granted": False,
    }, profile.etag, expect=(422,))


# ---- UC-11-F -----------------------------------------------------------------


def renewal_invoice(s, member, contract):
    """Next year's charge on the same contract. No renewal command exists, so finance bills it by hand."""
    line, = contract["services"]
    start = datetime.fromisoformat(line["service_period_end"].replace("Z", "+00:00")).date()
    return call(s, "finance-operator", "POST", "/finance/invoices", {
        "customer_id": member["customer_id"], "contract_id": member["contract_id"], "invoice_type": "service",
        "invoice_date": s.now.date().isoformat(), "due_date": (s.now + timedelta(days=14)).date().isoformat(),
        "lines": [{"contract_service_id": line["contract_service_id"], "service_code": line["service_code"],
                   "service_period_start": start.isoformat(),
                   "service_period_end": (start + timedelta(days=365)).isoformat(), "quantity": 1,
                   "untaxed_service_amount": {"amount": "22857.14", "currency": "TWD"},
                   "tax_amount": {"amount": "1142.86", "currency": "TWD"}, "tax_code": seed.TAX_CODE,
                   "tax_mapping_version": seed.TAX_MAPPING_VERSION}],
    }).body


def request_payment_intent(s, member, invoice, amount="24000.00", *, expect=(201,)):
    """POST one payment intent and return the product's own answer. Refusals must be asserted on this."""
    return call(s, "finance-operator", "POST", "/finance/payment-intents", {
        "application_id": member["application_id"], "invoice_id": invoice["id"],
        "amount": {"amount": amount, "currency": "TWD"}, "method": "card", "return_route": "application_progress",
    }, expect=expect)


def historical_checkout(store, tenant, original, amount=None):
    """Seed one more pending checkout beside ``original``, as left from before one invoice allowed only one.

    Only the payment and its provider index are written. Every capture still goes through the HTTP callback.
    """
    uid, ref = str(uuid4()), str(uuid4())

    def add(state):
        row = state.payments[tenant, original]
        # M10 sorts by creation time, then ID, so the seeded checkout is always the latest.
        created = timedelta(microseconds=1) + max(
            p.created_at for p in state.payments.values() if (p.tenant_id, p.invoice_id) == (tenant, row.invoice_id))
        state.payments[tenant, uid] = replace(
            row, id=uid, amount=row.amount if amount is None else Decimal(amount), status="pending", version=1,
            created_at=created, updated_at=created, provider_transaction_id=ref, paid_at=None,
            payment_method_ref=None, capture_evidence_asset_id=None,
            checkout_url=f"https://payments.example.invalid/checkout/{ref}")
        state.payment_provider_index[tenant, row.provider, ref] = uid
        return state.payments[tenant, uid].to_intent_api([])

    return store.atomic(add)


def payment_intent(s, member, invoice, amount="24000.00"):
    """Open a checkout over HTTP, or reproduce a second one that predates the one-open-checkout rule.

    A service without the rule answers 201 and nothing is seeded. With the rule, the only refusal accepted here
    names the invoice's unresolved payment, as stored. This is old data for CRM and finance to work through, not
    something the product still allows. To test the refusal itself, use ``request_payment_intent``.
    """
    answer = request_payment_intent(s, member, invoice, amount, expect=(201, 409))
    if answer.status == 201:
        return answer.body
    assert answer.body["code"] == "invoice_payment_unresolved", answer.body
    store, tenant = s.world.modules["M14"].repository, s.world.tenant_id
    state = store.snapshot()
    named = re.findall(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}", answer.body["detail"])
    assert len(named) == 1 and (tenant, named[0]) in state.payments, answer.body
    original, bill = state.payments[tenant, named[0]], state.invoices[tenant, invoice["id"]]
    assert (original.invoice_id, original.application_id) == (bill.id, member["application_id"]), answer.body
    assert original.status in {"pending", "authorized"}, (original.status, answer.body)
    # The product reports the unresolved payment first, so an excess amount would otherwise pass unseen.
    assert Decimal(amount) <= bill.total_amount - bill.paid_amount, (amount, answer.body)
    return historical_checkout(store, tenant, original.id, amount)


def payment_result(s, intent, status, amount="24000.00"):
    return s.call("payment-adapter", "POST", "/webhooks/payments", {
        "event_id": str(uuid4()), "provider_transaction_ref": f"{status}-{intent['id']}",
        "payment_intent_id": intent["id"], "status": status, "amount": {"amount": amount, "currency": "TWD"},
        "provider_occurred_at": iso(datetime.now(timezone.utc)),
        "evidence_asset_id": s.asset(f"合成續約付款 {intent['id']} {status}").asset_id,
    }, headers=s.webhook_headers("payment-provider-01")).body


def test_ok_f_e01_an_unknown_payment_blocks_another_checkout(s, monkeypatch):
    member = enrol(s, monkeypatch, "standard")
    customer, before = member["customer_id"], originals(s, member)
    invoice = renewal_invoice(s, member, before[0])
    first = payment_intent(s, member, invoice)
    s.world.tick()
    # Met: CRM neither calls an unanswered payment a failure nor opens a sales case for it.
    assert not opportunities(s, customer) and not [w for w in work_items(s, customer) if w["worklist"] == "unpaid"]
    finance = s.world.modules["M14"].repository
    before_attempt = finance.snapshot()
    assert before_attempt.payments[s.world.tenant_id, first["id"]].status == "pending"
    denied = request_payment_intent(s, member, invoice, expect=(409,)).body
    assert denied["code"] == "invoice_payment_unresolved" and first["id"] in denied["detail"]
    after = finance.snapshot()
    assert after.payments == before_attempt.payments and after.invoices == before_attempt.invoices
    assert after.payment_provider_index == before_attempt.payment_provider_index and after.outbox == before_attempt.outbox
    audit, = after.audit_events[len(before_attempt.audit_events):]
    assert (audit.action, audit.outcome, audit.actor_id) == ("m14.create_payment_intent", "denied", s.actor("finance-operator"))
    assert payment_result(s, first, "paid")["status"] == "accepted"
    billed = finance.snapshot().invoices[s.world.tenant_id, invoice["id"]]
    assert (billed.total_amount, billed.paid_amount) == (24000, 24000)
    assert not finance.snapshot().reconciliation_items


def test_ok_f_e01_two_old_checkouts_that_both_settle_leave_one_owned_difference(s, monkeypatch):
    member = enrol(s, monkeypatch, "standard")
    invoice = renewal_invoice(s, member, originals(s, member)[0])
    # The second row is seeded history. The case above proves that the product no longer opens it.
    first, late = [payment_intent(s, member, invoice) for _ in range(2)]
    assert [payment_result(s, row, "paid")["status"] for row in (first, late)] == ["accepted", "accepted"]
    state = s.world.modules["M14"].repository.snapshot()
    billed = state.invoices[s.world.tenant_id, invoice["id"]]
    assert (billed.total_amount, billed.paid_amount) == (24000, 48000)
    assert {state.payments[s.world.tenant_id, row["id"]].status for row in (first, late)} == {"paid"}
    item, = state.reconciliation_items.values()
    assert (item.payment_id, item.difference_type, item.status) == (late["id"], "duplicate", "open")
    assert (item.expected_amount, item.actual_amount, item.owner_id) == (0, 24000, s.actor("finance-operator"))


def test_ok_f_e02_no_retry_until_policy_approval(s, monkeypatch):
    member = enrol(s, monkeypatch, "standard")
    customer, before = member["customer_id"], originals(s, member)
    intent = payment_intent(s, member, renewal_invoice(s, member, before[0]))
    assert payment_result(s, intent, "failed")["status"] == "accepted"
    s.world.tick()
    # Met: nothing assumes a grace period. The entitlement is neither extended nor cut, and no sales case opens.
    assert originals(s, member) == before and not opportunities(s, customer)
    event, = [e for e in s.world.events if e["event_type"] == "finance.payment_failed"]
    assert event["payload"]["payment_id"] == intent["id"]
    assert event["payload"]["retry_allowed"] is False
    # Met in CRM: staff look into the original payment, and the to-do says the policy is undecided.
    todo, = [w for w in work_items(s, customer) if w["worklist"] == "unpaid"]
    assert (todo["action_type"], todo["reason_codes"]) == ("resolve_issue", ["payment_not_authorized", "payment_policy_pending"])


def renewal_notice(s, member, contract, *, wrong_field=None):
    """Create the original customer document in the synthetic asset store."""
    import json
    from modules.contracts_entitlements.domain import wire_time

    m02 = s.service("M02", "service")
    tenant, cid = s.world.tenant_id, member["contract_id"]
    services = m02.repository.read(lambda state: sorted(
        (r for (owner, _), r in state.contract_services.items() if owner == tenant and r.contract_id == cid),
        key=lambda r: r.id))
    requested = wire_time(datetime.now(timezone.utc))
    document = {
        "purpose": "renewal_instruction", "tenant_id": tenant, "contract_id": cid,
        "customer_id": member["customer_id"], "contract_version": contract["version"],
        "package_version_id": contract["package_version_id"], "decision": "declined",
        "requested_at": requested, "currency": "TWD",
        "services": [{"contract_service_id": r.id, "service_chain_id": r.service_chain_id,
                      "starts_at": wire_time(r.starts_at), "ends_at": wire_time(r.ends_at),
                      "service_code": r.service_code, "amount": r.untaxed_contract_amount,
                      "terms": r.features_snapshot} for r in services],
    }
    if wrong_field:
        document[wrong_field] = str(uuid4())
    asset = s.asset(f"synthetic renewal {uuid4()}", customer_id=member["customer_id"],
                    content=json.dumps(document, ensure_ascii=False, sort_keys=True, separators=(",", ":")),
                    classification="customer_confidential")
    return {"decision": "declined", "contract_service_ids": [r.id for r in services],
            "requested_at": requested, "customer_request_evidence_id": asset.asset_id}


def test_f_e04_decline_is_not_a_termination_and_service_expires_normally(s, monkeypatch):
    member = enrol(s, monkeypatch, "standard")
    customer, cid = member["customer_id"], member["contract_id"]
    path = "/contracts/" + cid
    rights = f"/customers/{customer}/entitlements"
    contract, items = originals(s, member)
    assert "record_renewal_instruction" in published(s)
    assert "record_renewal_instruction" in contract["allowed_actions"]
    assert contract["services"][0]["renewal_instruction"] is None
    assert contract["services"][0]["can_authorize_renewal"] is False
    end = ends_at(items)
    at(s, end - timedelta(days=40))
    offer = next(row for row in generate(s, "S05").body["decisions"] if row["customer_id"] == customer)
    opened(s, offer)
    command = path + "/renewal-instructions"
    request = renewal_notice(s, member, contract)
    tag = call(s, "contract-operator", "GET", path).etag
    key = "customer-request:" + str(uuid4())
    repository = s.service("M02", "service").repository

    def rejected_only(previous, code):
        # Rejections must be audited. No business data, receipt or outbox write is allowed.
        after = repository.snapshot()
        audit, = after.audit_events[len(previous.audit_events):]
        assert (audit.action, audit.result, audit.reason_code) == ("m02.record_renewal_instruction", "rejected", code)
        assert after == replace(previous, audit_events=[*previous.audit_events, audit])

    for field in ("customer_id", "contract_id"):
        original = repository.snapshot()
        invalid = renewal_notice(s, member, contract, wrong_field=field)
        rejected = call(s, "contract-operator", "POST", command, invalid, tag, expect=(422,))
        assert rejected.body["code"] == "renewal_notice_mismatch"
        rejected_only(original, rejected.body["code"])

    finance = s.world.modules["M14"].repository
    before = finance.snapshot()
    called = call(s, "contract-operator", "POST", command, request, tag, key=key)
    row, = called.body["services"]
    assert (row["auto_renew"], row["renewal_instruction"]) == (False, "declined")
    assert called.body["termination_effective_at"] is None
    assert called.body["service_ends_at"] == contract["service_ends_at"]
    assert called.body["version"] == contract["version"] + 1
    committed = repository.snapshot()
    assert call(s, "contract-operator", "POST", command, request, tag, key=key) == called
    assert repository.snapshot() == committed
    stale = call(s, "contract-operator", "POST", command, request, tag, expect=(412,))
    assert stale.body["code"] == "stale_version"
    rejected_only(committed, stale.body["code"])
    looked_up = s.call("contract-operator", "GET", path, headers={
        "X-Contract-Change-Operation": "record_renewal_instruction", "X-Contract-Change-Key": key})
    assert looked_up.body["change_receipt"]["contract_version"] == called.body["version"]
    assert originals(s, member)[1] == items
    s.world.tick()
    recorded = [e for e in s.world.events if e["event_type"] == "contract.renewal_instruction_recorded"]
    assert len(recorded) == 1 and recorded[0]["payload"]["decision"] == "declined"
    event_id = recorded[0]["event_id"]
    failures = [f for f in s.world.failures if f.get("event_id") == event_id]
    assert not failures, failures
    deliveries = [(d.target, d.status) for d in s.world.deliveries if d.event_id == event_id]
    assert sorted(deliveries) == [("M10", "applied"), ("M11", "applied"), ("M14", "applied")]
    after = finance.snapshot()
    notice = after.renewal_notices[s.world.tenant_id, event_id]
    assert (notice.contract_id, notice.customer_id, notice.decision) == (cid, customer, "declined")
    assert before.invoices == after.invoices and before.payments == after.payments
    assert not [w for w in work_items(s, customer) if w["worklist"] == "renewal" and w["state"] == "open"]
    assert [o.status for o in opportunities(s, customer)] == ["lost"]
    for days in (29, 1):
        at(s, end - timedelta(days=days))
        s.world.tick()
        assert not [w for w in work_items(s, customer) if w["worklist"] == "renewal" and w["state"] == "open"]
        assert not [r for r in generate(s, "S05").body["decisions"] if r["reason"] == "assigned"]
    now = end - timedelta(microseconds=1)
    monkeypatch.setattr(s.service("M02", "service"), "_clock", lambda: now)
    assert originals(s, member)[1] == items
    now = end
    assert [r["state"] for r in call(s, "contract-operator", "GET", rights).body["items"]] == ["expired"]
    s.world.tick()
    assert call(s, "contract-operator", "GET", path).body["terminated_at"] is None
    assert [r["state"] for r in call(s, "contract-operator", "GET", rights).body["items"]] == ["expired"]


def test_f_e04_explicit_termination_revokes_at_cutoff_even_before_tick(s, monkeypatch):
    member = enrol(s, monkeypatch, "standard")
    contract, items = originals(s, member)
    end = ends_at(items)
    assert end > datetime.now(timezone.utc) + timedelta(days=300)
    path = f"/contracts/{member['contract_id']}"
    rights = f"/customers/{member['customer_id']}/entitlements"
    notice = termination_request(
        s, member["customer_id"], member["contract_id"], requested_at=iso(s.now),
        effective_at=contract["service_ends_at"], reason_code="customer_requested_termination",
        refund_evaluation_required=False,
    )
    etag = call(s, "contract-operator", "GET", path).etag
    registered = call(s, "contract-operator", "POST", path + "/termination", notice, etag).body
    assert registered["termination_effective_at"] == contract["service_ends_at"]
    assert registered["state"] == "effective" and registered["terminated_at"] is None
    now = end - timedelta(microseconds=1)
    monkeypatch.setattr(s.service("M02", "service"), "_clock", lambda: now)
    s.world.tick()
    assert originals(s, member)[1] == items
    now = end
    # A separate, verified termination notice takes effect at its stated time.
    assert [row["state"] for row in call(s, "contract-operator", "GET", rights).body["items"]] == ["revoked"]
    s.world.tick()
    ended = call(s, "contract-operator", "GET", path).body
    assert ended["state"] == "terminated" and ended["terminated_at"] == contract["service_ends_at"]
    after = call(s, "contract-operator", "GET", rights).body["items"]
    assert [row["state"] for row in after] == ["revoked"]
