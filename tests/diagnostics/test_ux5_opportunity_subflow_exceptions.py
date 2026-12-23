"""UX5-OPPORTUNITY-DEV-3: UC-11 exceptions driven through the composed CRM routes.

``test_ok_*`` asserts behaviour that meets the work packet. ``test_gap_*`` pins
a defect that exists today: a pass there means the gap is REPRODUCED, never that
the design is met. When the parent card fixes the product, that test should turn
red and be replaced by the regression named in the companion report.

Only the upstream signal feed, the clock and the external providers are
synthetic. Cases already covered elsewhere are cited in the report, not copied.
"""
from __future__ import annotations

from dataclasses import fields, replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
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
from modules.crm.source_policy import SourceSignal
from modules.crm.synthetic_sources import OFFERS
from qa.test_ux_v4_crm import actor_for, call, case_path, generate
from qa.test_ux_v4_service import handoff, open_case, verified_call
from tests.modules.pricing.test_ux5_plan_versions import LIVE, TERMS, active, reading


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


def test_gap_a_e01_manual_opportunity_bypasses_the_missing_consent(s, monkeypatch):
    attended = next(row for row in native(s, "S02") if not row.consent_granted)
    feed(s, monkeypatch, attended)
    assert generate(s, "S02").body["decisions"][0]["reason"] == "contact_consent_required"
    due = iso(s.now + timedelta(days=1))
    made = call(s, "sales", "POST", "/crm/opportunities", {
        "customer_id": attended.customer_id, "type": "new_subscription", "service_code": "RESEARCH_ACCESS",
        "reason_code": "attended_event", "owner_id": s.actor("sales"), "due_at": due,
    })
    call(s, "sales", "POST", f"/crm/opportunities/{made.body['id']}/next-actions", {
        "owner_id": s.actor("sales"), "action_type": "call", "due_at": due, "reason_code": "attended_event",
    }, made.etag)
    # GAP: a sales call is scheduled for someone who only attended. Expected 409 contact_consent_required.
    todo, = work_items(s, attended.customer_id)
    assert (todo["action_type"], todo["state"], todo["suppression_applied"]) == ("call", "open", False)


def test_gap_a_e02_second_source_is_not_attached_to_the_original(s):
    first = generate(s, "S01").body["decisions"]
    second = next(row for row in generate(s, "S02").body["decisions"] if row["reason"] == "duplicate_open_opportunity")
    original = next(row for row in first if row["customer_id"] == second["customer_id"])
    before = call(s, "sales-supervisor", "GET", case_path(original)).body
    # Met: a repeated run creates nothing and the customer has one opportunity.
    assert generate(s, "S02").body["decisions"] == []
    assert len(opportunities(s, original["customer_id"])) == 1
    # GAP: neither side names the other. Expected both sources with their own times on the original.
    assert second["opportunity_id"] is None
    assert call(s, "sales-supervisor", "GET", case_path(original)).body == before
    assert before["source"] == "S01" and second["signal_id"] not in str(before)


# ---- UC-11-B -----------------------------------------------------------------


def test_gap_b_e01_a_count_alone_is_accepted_as_demand(s, monkeypatch):
    member = enrol(s, monkeypatch, "online")
    signal, = native(s, "S03", member["customer_id"])
    low = replace(signal, id=str(uuid4()), signals=1)
    feed(s, monkeypatch, low)
    short, = generate(s, "S03").body["decisions"]
    assert short["reason"] == "threshold_not_met"
    # Met: refreshed data arrives as a new event and the first snapshot is kept.
    feed(s, monkeypatch, low, replace(signal, id=str(uuid4()), signals=2))
    row, = generate(s, "S03").body["decisions"]
    kept = call(s, "sales-supervisor", "GET", "/crm/sources/S03").body["decisions"]
    assert short in kept and len(kept) == 2
    # GAP: the input has no demand evidence, so two of anything is an upgrade candidate.
    # Expected a separate "demand to be confirmed" result until a question or request is on file.
    assert row["reason"] == "assigned"
    assert not {f.name for f in fields(SourceSignal)} & {"demand_evidence_id", "need", "demand", "signal_kind"}
    assert set(row) == {"signal_id", "customer_id", "segment", "source", "condition", "consent_purpose",
                        "consent_evidence_id", "rule_number", "evaluated_at", "reason", "offer", "opportunity_id",
                        "owner_id", "assigned_at", "mature_at", "outcome"}


def test_gap_b_e02_closing_the_complaint_reopens_the_sale_without_new_demand(s, monkeypatch):
    member = enrol(s, monkeypatch, "online")
    before = originals(s, member)
    row = next(r for r in generate(s, "S03").body["decisions"] if r["customer_id"] == member["customer_id"])
    seller, path, current = opened(s, row)
    complaint = open_case(s, member["customer_id"], "complaint", contract_id=member["contract_id"])
    # Met: the open complaint pauses the upgrade.
    denied = call(s, seller, "POST", path, {"action": "recommend"}, current.etag, expect=(409,))
    assert denied.body["code"] == "service_restricted"
    paused = call(s, seller, "GET", path).body
    assert paused["outreach_exclusion"] == "service_restricted" and paused["allowed_actions"] == ["close_failed"]
    # GAP: the sales case does not say which service case has to be solved first.
    assert complaint.body["id"] not in str(paused)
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
    # GAP: the same pitch is available again at once. Expected a confirmed remaining need first.
    resumed = call(s, seller, "GET", path)
    assert resumed.body["outreach_exclusion"] is None and "recommend" in resumed.body["allowed_actions"]
    assert call(s, seller, "POST", path, {"action": "recommend"}, resumed.etag).body["recommended_at"]
    assert originals(s, member) == before and len(opportunities(s, member["customer_id"])) == 1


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
    # A new need is a new event and a new cycle. The declined case stays closed.
    later = datetime.now(timezone.utc)
    feed(s, monkeypatch, signal, replace(signal, id=str(uuid4()), occurred_at=later))
    again, = generate(s, "S03").body["decisions"]
    assert again["reason"] == "assigned" and again["opportunity_id"] != row["opportunity_id"]
    assert sorted(o.status for o in opportunities(s, customer)) == ["lost", "open"]
    at(s, later + timedelta(days=15))
    cohort, = call(s, "sales-supervisor", "GET", "/crm/sources/S03/cohorts").body["cohorts"]
    assert (cohort["assigned"], cohort["denominator"], cohort["successes"]) == (2, 2, 0)
    assert row["opportunity_id"] in cohort["opportunity_ids"]
    assert not m10(s).repository.snapshot().conversions


# ---- UC-11-C -----------------------------------------------------------------


def test_gap_c_e01_full_capacity_does_not_stop_the_guided_offer(s, monkeypatch):
    member = enrol(s, monkeypatch, "standard")
    before = originals(s, member)
    # The approved plan rules already know this service is full until a date.
    plan = active(replace(TERMS, service_code=OFFERS["guided"].service_code, capacity_limit=1))
    full = reading(plan, committed=1, next_available_on=(LIVE + timedelta(days=30)).date())
    assert plan.status(1, now=LIVE, availability=full) == "capacity_insufficient"
    row = next(r for r in generate(s, "S04").body["decisions"] if r["customer_id"] == member["customer_id"])
    seller, path, current = opened(s, row)
    # GAP: CRM has no capacity input. It assigns, shows no waitlist date and lets sales recommend now.
    assert current.body["offer"]["service_code"] == plan.release(1).snapshot.terms.service_code
    shown = str([row, current.body]).lower()
    assert not any(word in shown for word in ("capacity", "waitlist", "next_available"))
    assert not any("capacity" in name for name in dir(m10(s).source_inputs))
    call(s, seller, "POST", path, {"action": "record_outcome", "outcome": "waitlisted", "next_step": "等候容量"},
         current.etag, expect=(422,))
    assert call(s, seller, "POST", path, {"action": "recommend"}, current.etag).body["recommended_at"]
    # Met: the original service is untouched and nothing was duplicated.
    assert originals(s, member) == before and len(opportunities(s, member["customer_id"])) == 1


def test_gap_c_e02_fee_potential_only_has_no_truthful_ending(s, monkeypatch):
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
    # GAP: after the customer says there is no new need, the guided offer is still recommendable ...
    assert "recommend" in call(s, seller, "GET", path).body["allowed_actions"]
    # ... and the real reason cannot be recorded. Expected no_new_service_need as its own ending.
    for reason in ("no_new_service_need", "no_new_demand", "fee_potential_only"):
        call(s, seller, "POST", path, {"action": "close_failed", "outcome": reason}, met.etag, expect=(422,))
    closed = call(s, seller, "POST", path, {"action": "close_failed", "outcome": "unsuitable"}, met.etag)
    assert closed.body["opportunity"]["state"] == "lost" and closed.body["failure_reason"] == "unsuitable"
    # Met: no repricing or renewal case appears by itself and the original service continues.
    s.world.tick()
    for source in ("S03", "S04", "S05", "S07"):
        rows = generate(s, source).body["decisions"]
        assert not [r for r in rows if r["customer_id"] == customer]
    assert [o.id for o in opportunities(s, customer)] == [row["opportunity_id"]]
    assert {w["state"] for w in work_items(s, customer)} == {"completed"}
    assert closed.body["original_service_active"] is True and originals(s, member) == before


def test_gap_c_e03_missing_data_is_reported_as_unsuitable(s, monkeypatch):
    member = enrol(s, monkeypatch, "standard")
    signal, = native(s, "S04", member["customer_id"])
    missing = replace(signal, id=str(uuid4()), eligible=False)
    feed(s, monkeypatch, missing)
    row, = generate(s, "S04").body["decisions"]
    # GAP: the only negative input is a flag, so absent data and a failed assessment look the same,
    # and neither the missing item nor its purpose is shown. Expected data_required plus those items.
    assert row["reason"] == "not_suitable"
    assert not {f.name for f in fields(SourceSignal)} & {"required_data", "missing_data", "data_purpose"}
    # GAP: with no portfolio data on file the native signal is assigned without mentioning it.
    feed(s, monkeypatch, missing, signal)
    assigned, = generate(s, "S04").body["decisions"]
    seller, _, current = opened(s, assigned)
    assert "recommend" in current.body["allowed_actions"]
    assert not [key for key in current.body if "data" in key or "missing" in key]
    # Met: sales cannot fill the customer's data in for them.
    application = f"/applications/{member['application_id']}"
    etag = call(s, "cms-operator", "GET", application).etag
    call(s, seller, "POST", application + "/kyc-submissions",
         {"form_version": "m03-kyc-form-v1", "customer_signature_id": member["signature_id"]}, etag, expect=(403,))


# ---- UC-11-D -----------------------------------------------------------------


def test_gap_d_e01_renewal_trusts_an_end_date_the_contract_contradicts(s, monkeypatch):
    member = enrol(s, monkeypatch, "standard")
    _, items = originals(s, member)
    now = datetime.now(timezone.utc)
    real, claimed = ends_at(items), now + timedelta(days=20)
    assert real - now > timedelta(days=300)
    signal = next(row for row in native(s, "S05") if row.customer_id == member["customer_id"])
    wrong = replace(signal, id=str(uuid4()), occurred_at=now, service_ends_at=claimed)
    feed(s, monkeypatch, wrong)
    row, = generate(s, "S05").body["decisions"]
    # GAP: a renewal is opened eleven months early. Expected a pause for contract operations to correct.
    assert row["reason"] == "assigned"
    assert not [key for key in row if "end" in key or "conflict" in key]
    # GAP: the corrected event is judged alone. The assigned case keeps no reason for the change.
    _, _, current = opened(s, row)
    feed(s, monkeypatch, wrong,
         replace(wrong, id=str(uuid4()), occurred_at=datetime.now(timezone.utc), service_ends_at=real))
    fixed, = generate(s, "S05").body["decisions"]
    assert fixed["reason"] == "outside_renewal_window"
    unchanged = call(s, "sales-supervisor", "GET", case_path(row)).body
    assert unchanged["opportunity"]["state"] == "open"
    assert unchanged["opportunity"]["version"] == current.body["opportunity"]["version"]


def test_gap_d_e02_declined_renewal_returns_as_a_renewal_to_do(s, monkeypatch):
    member = enrol(s, monkeypatch, "standard")
    customer, before = member["customer_id"], originals(s, member)
    ends = ends_at(before[1])
    at(s, ends - timedelta(days=40))
    row = next(r for r in generate(s, "S05").body["decisions"] if r["customer_id"] == customer)
    seller, path, current = opened(s, row)
    closed = call(s, seller, "POST", path, {"action": "close_failed", "outcome": "declined"}, current.etag)
    # Met: the case ends, the contract runs on and the same period opens no second case.
    assert closed.body["opportunity"]["state"] == "lost" and closed.body["original_service_active"] is True
    assert generate(s, "S05").body["decisions"] == [] and originals(s, member) == before
    s.world.tick()
    assert not [w for w in work_items(s, customer) if w["worklist"] == "renewal"]
    # GAP: ten days later the sweep asks every salesperson to offer the renewal the customer refused.
    at(s, ends - timedelta(days=29))
    s.world.tick()
    todo, = [w for w in work_items(s, customer) if w["worklist"] == "renewal"]
    assert (todo["action_type"], todo["state"], todo["owner_id"]) == ("renewal_offer", "open", None)
    assert todo["reason_codes"] == ["renewal_due"] and todo["suppression_applied"] is False
    assert originals(s, member) == before and len(opportunities(s, customer)) == 1


def test_gap_d_e03_annual_review_reschedule_has_no_published_route(s):
    # The M13 rule itself is met and tested, see the report. GAP: staff cannot reach it in S14.1.
    controller_only = {"receive_annual_review_due", "get_annual_review", "update_annual_review"}
    assert {"list_service_cases", "record_service_fulfillment"} <= published(s)
    assert not published(s) & controller_only


# ---- UC-11-E -----------------------------------------------------------------


def request_for(s, member, offer):
    """A consented S07 request from this member, as the upstream would deliver it."""
    return replace(native(s, "S07")[0], id=str(uuid4()), customer_id=member["customer_id"], offer_code=offer)


def test_gap_e_e01_a_right_already_held_is_sold_again(s, monkeypatch):
    member = enrol(s, monkeypatch, "standard")
    before = originals(s, member)
    assert before[1][0]["service_code"] == OFFERS["standard"].service_code
    feed(s, monkeypatch, request_for(s, member, "standard"))
    row, = generate(s, "S07").body["decisions"]
    seller, path, current = opened(s, row)
    # GAP: the member already holds this exact service. Expected the existing right and a UC-14 hand-off.
    assert current.body["offer"]["service_code"] == before[1][0]["service_code"]
    assert current.body["opportunity"]["type"] == "new_subscription"
    assert current.body["current_service"] is current.body["current_entitlement_id"] is None
    assert call(s, seller, "POST", path, {"action": "recommend"}, current.etag).body["recommended_at"]
    assert originals(s, member) == before


def test_gap_e_e02_a_misfiled_case_cannot_be_reclassified(s, monkeypatch):
    member = enrol(s, monkeypatch, "standard")
    feed(s, monkeypatch, request_for(s, member, "guided"))
    row, = generate(s, "S07").body["decisions"]
    seller, path, current = opened(s, row)
    # GAP: there is no correction, only a sales failure.
    for body in ({"action": "reclassify"}, {"action": "close_failed", "outcome": "misclassified"}):
        call(s, seller, "POST", path, body, current.etag, expect=(422,))
    call(s, "sales-supervisor", "POST", path, {"action": "close_failed", "outcome": "unsuitable"}, current.etag,
         expect=(403,))
    call(s, seller, "POST", path, {"action": "close_failed", "outcome": "unsuitable"}, current.etag)
    # Met: the source record survives. GAP: it stays in the seller's denominator and opens no service case.
    assert call(s, "sales-supervisor", "GET", "/crm/sources/S07").body["decisions"][0]["signal_id"] == row["signal_id"]
    at(s, datetime.now(timezone.utc) + timedelta(days=8))
    cohort, = call(s, "sales-supervisor", "GET", "/crm/sources/S07/cohorts").body["cohorts"]
    assert cohort["denominator"] == 1 and cohort["salespeople"][0]["owner_id"] == s.actor(seller)
    assert not s.service("M13", "service").repository.snapshot().cases


def test_gap_e_e03_a_withdrawn_request_leaves_its_case_and_to_do_open(s, monkeypatch):
    member = enrol(s, monkeypatch, "standard")
    customer, before = member["customer_id"], originals(s, member)
    signal = request_for(s, member, "guided")
    feed(s, monkeypatch, signal)
    row, = generate(s, "S07").body["decisions"]
    seller, path, current = opened(s, row)
    planned = call(s, seller, "POST", path.removesuffix("/source-case") + "/next-actions", {
        "owner_id": s.actor(seller), "action_type": "call", "due_at": iso(s.now + timedelta(days=1)),
        "reason_code": "customer_request",
    }, current.etag)
    etag = call(s, seller, "GET", path).etag
    assert planned.etag == etag
    # GAP: withdrawal has no purpose, action or reason of its own.
    profile = call(s, "cms-operator", "GET", f"/customers/{customer}")
    proof = s.asset("合成撤回要求", customer_id=customer)
    call(s, "member-a", "POST", f"/customers/{customer}/consents", {
        "purpose": "requested_contact", "document_version": "synthetic-withdrawal", "document_sha256": proof.sha256,
        "evidence_asset_id": proof.asset_id, "granted": False,
    }, profile.etag, expect=(422,))
    call(s, seller, "POST", path, {"action": "close_failed", "outcome": "withdrawn"}, etag, expect=(422,))
    # The nearest thing is a stop on every sales contact with this customer.
    call(s, "service-agent", "POST", "/crm/suppressions", {
        "customer_id": customer, "scope": "sales_contact", "reason_category": "customer_request",
        "reason_ref": proof.asset_id, "expires_at": None,
    })
    denied = call(s, seller, "POST", path, {"action": "recommend"}, etag, expect=(409,))
    assert denied.body["code"] == "outreach_suppressed"
    # GAP: the case and its call are only hidden, not ended, and no withdrawal time is on the case.
    stopped = call(s, seller, "GET", path).body
    todo, = [w for w in work_items(s, customer) if w["opportunity_id"] == row["opportunity_id"]]
    assert stopped["opportunity"]["state"] == "open" and todo["state"] == "suppressed"
    stored = m10(s).repository.snapshot().work_items[s.world.tenant_id, todo["id"]]
    assert stored.status == "assigned"
    assert not [key for key in stopped if "withdraw" in key]
    # Met: a repeated message opens nothing and the original service is untouched.
    feed(s, monkeypatch, signal, replace(signal, id=str(uuid4()), occurred_at=datetime.now(timezone.utc)))
    repeat, = generate(s, "S07").body["decisions"]
    assert repeat["reason"] == "outreach_suppressed" and repeat["opportunity_id"] is None
    assert len(opportunities(s, customer)) == 1 and originals(s, member) == before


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


def payment_intent(s, member, invoice):
    return call(s, "finance-operator", "POST", "/finance/payment-intents", {
        "application_id": member["application_id"], "invoice_id": invoice["id"],
        "amount": {"amount": "24000.00", "currency": "TWD"}, "method": "card", "return_route": "application_progress",
    }).body


def payment_result(s, intent, status):
    return s.call("payment-adapter", "POST", "/webhooks/payments", {
        "event_id": str(uuid4()), "provider_transaction_ref": f"{status}-{intent['id']}",
        "payment_intent_id": intent["id"], "status": status, "amount": {"amount": "24000.00", "currency": "TWD"},
        "provider_occurred_at": iso(datetime.now(timezone.utc)),
        "evidence_asset_id": s.asset(f"合成續約付款 {intent['id']} {status}").asset_id,
    }, headers=s.webhook_headers("payment-provider-01")).body


def test_gap_f_e01_an_unknown_payment_can_be_charged_again(s, monkeypatch):
    member = enrol(s, monkeypatch, "standard")
    customer, before = member["customer_id"], originals(s, member)
    invoice = renewal_invoice(s, member, before[0])
    first = payment_intent(s, member, invoice)
    s.world.tick()
    # Met: CRM neither calls an unanswered payment a failure nor opens a sales case for it.
    assert not opportunities(s, customer) and not [w for w in work_items(s, customer) if w["worklist"] == "unpaid"]
    # GAP: a second checkout opens for the same invoice while the first has no answer. Expected 409 naming the first.
    second = payment_intent(s, member, invoice)
    finance = s.world.modules["M14"].repository
    held = finance.snapshot().payments
    assert second["id"] != first["id"]
    assert {held[s.world.tenant_id, row["id"]].status for row in (first, second)} == {"pending"}
    # GAP: when both answers arrive, both are accepted and the customer has paid twice.
    assert [payment_result(s, row, "paid")["status"] for row in (first, second)] == ["accepted", "accepted"]
    billed = finance.snapshot().invoices[s.world.tenant_id, invoice["id"]]
    assert (billed.total_amount, billed.paid_amount) == (24000, 48000)
    assert not finance.snapshot().reconciliation_items


def test_gap_f_e02_a_failed_charge_does_not_say_the_policy_is_undecided(s, monkeypatch):
    member = enrol(s, monkeypatch, "standard")
    customer, before = member["customer_id"], originals(s, member)
    intent = payment_intent(s, member, renewal_invoice(s, member, before[0]))
    assert payment_result(s, intent, "failed")["status"] == "accepted"
    s.world.tick()
    # Met: nothing assumes a grace period. The entitlement is neither extended nor cut, and no sales case opens.
    assert originals(s, member) == before and not opportunities(s, customer)
    # GAP: retry is declared allowed with no approved policy behind it ...
    event, = [e for e in s.world.events if e["event_type"] == "finance.payment_failed"]
    assert event["payload"]["retry_allowed"] is True
    # ... and staff get a document task. Expected a policy_pending reason with no retry or grace implied.
    todo, = [w for w in work_items(s, customer) if w["worklist"] == "unpaid"]
    assert (todo["action_type"], todo["reason_codes"]) == ("complete_documents", ["payment_not_authorized"])


def test_gap_f_e04_refusing_renewal_can_only_be_filed_as_immediate_termination(s, monkeypatch):
    member = enrol(s, monkeypatch, "standard")
    contract, items = originals(s, member)
    # GAP: neither the contract nor any published route knows about automatic renewal.
    assert "auto_renew" not in str(contract)
    assert not [name for name in published(s) if "renew" in name]
    # GAP: ending at the paid-up date takes the service away now. Expected it to stay active until then.
    evidence = s.asset("合成不續約聲明", customer_id=member["customer_id"]).asset_id
    etag = call(s, "contract-operator", "GET", f"/contracts/{member['contract_id']}").etag
    ended = call(s, "contract-operator", "POST", f"/contracts/{member['contract_id']}/termination", {
        "requested_at": iso(s.now), "effective_at": contract["service_ends_at"], "reason_code": "customer_no_renewal",
        "customer_request_evidence_id": evidence, "refund_evaluation_required": False,
    }, etag).body
    assert ended["state"] == "terminated" and ended["terminated_at"] == contract["service_ends_at"]
    assert ends_at(items) > datetime.now(timezone.utc) + timedelta(days=300)
    after = call(s, "contract-operator", "GET", f"/customers/{member['customer_id']}/entitlements").body["items"]
    assert [row["state"] for row in after] == ["revoked"]
