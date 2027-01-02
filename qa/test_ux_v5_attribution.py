"""UC-12-A to F through the composed application: what this task added, with refusals and recovery.

Providers, clocks and customers are synthetic. Permissions, versions, transactions and receipts are
the product's. Flows that already passed are in tests/modules/ownership_pool/
test_ux5_attribution_subflow_behavior.py and are not repeated here. Days, counts and rates are test
values; the company has not decided them.
"""
from __future__ import annotations

from collections import Counter
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

from jsonschema import Draft202012Validator, FormatChecker
import pytest
import yaml

from longhao_platform.synthetic_seed import iso, onboard_customer, seed_configuration
from tests.modules.ownership_pool.test_ux5_attribution_subflow_behavior import (  # noqa: F401 (desk and clock are fixtures)
    ASSIGNED, CHANGED, CHECKER, DECIDED, ENTERED, S01, SALES, SUPERVISOR, approve_and_send, claimed, clock, confirmed,
    confirmed_callback, desk, earned_refund_window, refund_body, send_callback, source_deal,
)

ROOT = Path(__file__).resolve().parents[1]
GENERATED = "crm.source_generation_recorded"
EVALUATIONS = "/ownership/pool-evaluations"


def utc():
    return datetime.now(timezone.utc)


def case_of(desk, row, actor=None):
    path = f"/crm/opportunities/{row['opportunity_id']}/source-case"
    return path, desk.call(actor or desk.seller(row), "GET", path)


def context(desk, actor, opportunity):
    return desk.read(actor, opportunity + "/conversion-context")


# ---------------------------------------------------------------------------- UC-12-A
def test_a_capacity_leaves_the_rest_waiting_and_the_same_batch_continues(desk, clock):
    page = desk.read(SUPERVISOR, S01)
    loads = {row["owner_id"]: row for row in page["workloads"]}
    assert set(loads) == {desk.actor(name) for name in SALES}
    assert sum(row["proposed"] for row in loads.values()) == 6 and all(row["open"] == 0 for row in loads.values())
    assert all(sum(row["proposed_segments"].values()) == row["proposed"] for row in loads.values())
    assert desk.read("sales", S01)["workloads"] == []  # A salesperson never sees the others' load.

    path, limits = S01 + "/generations", {desk.actor("sales"): 1, desk.actor("sales-2"): 2}
    desk.refused("sales", path, {"number": 1, "capacity": limits}, '"1"', 403, "forbidden")
    desk.refused(SUPERVISOR, path, {"number": 1, "capacity": {str(uuid4()): 1}}, '"1"', 422, "validation_failed")
    first = desk.done("M10", SUPERVISOR, path, {"number": 1, "capacity": limits}, '"1"', events=[CHANGED] * 3 + [GENERATED])
    assert Counter(desk.seller(row) for row in first.body["decisions"]) == {"sales": 1, "sales-2": 2}
    waiting = {row["signal_id"] for row in desk.read(SUPERVISOR, S01)["preview"]}
    assert set(first.body["pending_signal_ids"]) == waiting and len(waiting) == 3
    second = desk.done("M10", SUPERVISOR, path, {"number": 1}, '"1"', events=[CHANGED] * 3 + [GENERATED])
    assert {row["signal_id"] for row in second.body["decisions"]} == waiting
    batch, = desk.cohorts()
    assert batch["assigned"] == 6


def test_a_a_departed_owner_hands_over_the_case_and_keeps_the_record(desk):
    desk.policy()
    row = desk.generate()[0]
    seller = desk.seller(row)
    other = SALES[1 - SALES.index(seller)]
    path, case = case_of(desk, row)
    noted = desk.done("M10", seller, path, {
        "action": "record_outcome", "outcome": "deferred", "next_step": "下週回電",
        "next_step_due_at": iso(utc() + timedelta(days=7))}, case.etag, events=[CHANGED])
    assert [work["next_action"] for work in noted.body["open_work"]] == ["下週回電"] and noted.body["transferees"] == []
    batch = desk.cohorts()

    desk.call("hr-operator", "POST", "/ownership/departures", {
        "employee_id": desk.actor(seller), "effective_at": iso(utc()), "reason_code": "resignation",
        "hr_evidence_asset_id": desk.asset("合成離職證明").asset_id})
    desk.call(seller, "GET", path, expect=(403,))  # Access ends with the departure, not with the handover.
    page = desk.read(SUPERVISOR, S01)
    assert page["unavailable_owner_ids"] == [desk.actor(seller)]
    waiting = desk.call(SUPERVISOR, "GET", path)
    assert waiting.body["owner_available"] is False and waiting.body["transferees"] == [desk.actor(other)]
    move = {"action": "transfer", "owner_id": desk.actor(other), "reason": "原承辦離職"}
    desk.refused(other, path, move, waiting.etag, 403, "forbidden")
    desk.refused(SUPERVISOR, path, {**move, "owner_id": desk.actor(seller)}, waiting.etag, 409, "invalid_transferee")
    moved = desk.done("M10", SUPERVISOR, path, move, waiting.etag, events=[CHANGED])
    desk.refused(SUPERVISOR, path, move, waiting.etag, 412, "stale_version")

    record, = moved.body["transfers"]
    assert (record["from"], record["to"], record["reason"]) == (desk.actor(seller), desk.actor(other), "原承辦離職")
    assert (moved.body["original_owner_id"], moved.body["owner_available"]) == (desk.actor(seller), True)
    assert [(work["next_action"], work["owner_id"]) for work in moved.body["open_work"]] == [("下週回電", desk.actor(other))]
    assert desk.read(other, path)["contacts"] == noted.body["contacts"]
    shown = next(item for item in desk.read(SUPERVISOR, S01)["decisions"] if item["signal_id"] == row["signal_id"])
    assert (shown["owner_id"], shown["current_owner_id"]) == (desk.actor(seller), desk.actor(other))
    assert desk.read(SUPERVISOR, S01)["unavailable_owner_ids"] == (
        [desk.actor(seller)] if any(desk.seller(item) == seller and item["signal_id"] != row["signal_id"]
                                    for item in desk.read(SUPERVISOR, S01)["decisions"]) else [])
    assert desk.cohorts() == batch  # The batch still belongs to the person it was given to.


def test_a_a_duplicate_leaves_the_denominator_only_after_an_independent_review(desk, clock):
    row, other = desk.generate()[:2]
    seller = desk.seller(row)
    path, case = case_of(desk, row)
    ask = {"action": "request_correction", "classification": "confirmed_duplicate", "reason": "同一申請重複匯入"}
    desk.refused("marketing", path, ask, case.etag, 403, "forbidden")
    asked = desk.done("M10", seller, path, ask, case.etag, events=[CHANGED])
    assert (asked.body["correction"]["state"], asked.body["opportunity"]["state"]) == ("pending", "open")
    assert not {"close_failed", "reclassify"} & set(asked.body["allowed_actions"])
    desk.refused(seller, path, {"action": "close_failed", "outcome": "declined"}, asked.etag, 409, "correction_pending")
    desk.refused(SUPERVISOR, path, ask, asked.etag, 409, "correction_pending")
    clock.advance(days=8)
    batch, = desk.cohorts()
    assert (batch["original_denominator"], batch["denominator"]) == (6, 6)  # Asking changes nothing.

    # Turned down once, then asked by one supervisor and approved by the other.
    desk.refused(seller, path, {"action": "reject_correction", "reason": "x"}, asked.etag, 403, "forbidden")
    turned = desk.done("M10", SUPERVISOR, path, {"action": "reject_correction", "reason": "兩筆需求不同"}, asked.etag, events=[CHANGED])
    assert (turned.body["correction"]["state"], turned.body["correction"]["review_reason"]) == ("rejected", "兩筆需求不同")
    again = desk.done("M10", SUPERVISOR, path, {**ask, "reason": "補上匯入批次後確認重複"}, turned.etag, events=[CHANGED])
    approve = {"action": "reclassify", "classification": "confirmed_duplicate", "reason": "核對匯入批次屬實"}
    desk.refused(SUPERVISOR, path, approve, again.etag, 403, "forbidden")
    done = desk.done("M10", CHECKER, path, approve, again.etag, events=[CHANGED])
    assert (done.body["correction"]["state"], done.body["correction"]["reviewed_by"]) == ("approved", desk.actor(CHECKER))
    batch, = desk.cohorts()
    assert (batch["original_denominator"], batch["denominator"], batch["misclassified"], batch["assigned"]) == (6, 5, 1, 6)
    assert next(item["count"] for item in batch["outcomes"] if item["outcome"] == "reclassified") == 1

    # A lost case is a result, not a duplicate to remove afterwards.
    path, case = case_of(desk, other)
    lost = desk.done("M10", desk.seller(other), path, {"action": "close_failed", "outcome": "declined"}, case.etag, events=[CHANGED])
    desk.refused(SUPERVISOR, path, ask, lost.etag, 409, "opportunity_terminal")


# ---------------------------------------------------------------------------- UC-12-B
def promise(desk, seller, row, destination="supervisor"):
    path, case = case_of(desk, row)
    ready = confirmed(desk, seller, path, case)
    body = {"activity_type": "meeting", "occurred_at": iso(utc()), "needs_summary": "承諾每週一對一諮詢", "next_action": "送審",
            "activity_evidence_asset_id": desk.asset("合成會談紀錄").asset_id, "customer_response_evidence_id": desk.asset("合成客戶回覆").asset_id,
            "next_action_due_at": iso(utc() + timedelta(days=1)), "outcome": "proposal_requested", "promise_review": destination}
    made = desk.done("M10", seller, path.replace("/source-case", "/activities"), body, ready.etag, events=[CHANGED])
    return path, made, f"/crm/activities/{made.body['id']}/promise-review"


def test_b_a_promise_beyond_the_service_is_corrected_approved_and_agreed_again(desk):
    row = desk.generate()[0]
    seller = desk.seller(row)
    path, made, review = promise(desk, seller, row)
    assert (made.body["review_state"], made.body["review_role"], made.body["qualifies_for_attribution"]) == (
        "pending", "sales_supervisor", False)
    desk.refused(seller, path, {"action": "recommend"}, made.etag, 409, "promise_review_pending")
    desk.refused(seller, review, {"action": "approve", "content": "x"}, made.etag, 403, "forbidden")
    consent = {"action": "consent", "consent_evidence_id": desk.asset("合成重新同意").asset_id}
    desk.refused(seller, review, consent, made.etag, 409, "promise_step_unavailable")

    returned = desk.done("M10", SUPERVISOR, review, {"action": "return", "note": "方案不含一對一"}, made.etag, events=[CHANGED])
    corrected = desk.done("M10", seller, review, {"action": "correct", "content": "每月線上說明"}, returned.etag, events=[CHANGED])
    approved = desk.done("M10", SUPERVISOR, review, {"action": "approve", "content": "每月線上說明一次"}, corrected.etag, events=[CHANGED])
    # An approved wording is still not the customer's answer to it.
    desk.refused(seller, path, {"action": "recommend"}, approved.etag, 409, "promise_review_pending")
    desk.refused(seller, review, {**consent, "consent_evidence_id": str(uuid4())}, approved.etag, 422, "evidence_not_found")
    agreed = desk.done("M10", seller, review, consent, approved.etag, events=[CHANGED])
    assert [step["state"] for step in agreed.body["promise_steps"]] == ["pending", "returned", "pending", "approved", "consented"]
    assert agreed.body["promise_steps"][0]["content"] == "承諾每週一對一諮詢" and agreed.body["renewed_consent_required"] is False
    offered = desk.done("M10", seller, path, {"action": "recommend"}, agreed.etag, events=[CHANGED])
    assert offered.body["opportunity"]["state"] == "proposal"


def test_b_the_undecided_compliance_desk_keeps_a_promise_waiting(desk):
    row = desk.generate()[0]
    _path, made, review = promise(desk, desk.seller(row), row, "compliance")
    assert made.body["review_role"] == "TBD"
    desk.refused(SUPERVISOR, review, {"action": "approve", "content": "x"}, made.etag, 409, "promise_reviewer_undecided")


# ---------------------------------------------------------------------------- UC-12-C
def test_c_a_claim_is_chosen_from_formal_transactions_and_returned_for_named_evidence(desk):
    deal = source_deal(desk)
    opportunity, seller, other = deal["opportunity"], deal["seller"], deal["other"]
    shown = context(desk, seller, opportunity)
    transaction, = shown["transactions"]
    assert (transaction["application_id"], transaction["contract_id"], transaction["finance_transaction_ref"]) == (
        deal["application_id"], deal["contract_service_id"], deal["payment_id"])
    assert transaction["established"] and transaction["blockers"] == [] and transaction["conversion_id"] is None
    assert [row["id"] for row in shown["activities"]] == [deal["activity"].body["id"]] and shown["conversion"] is None
    assert (shown["commission_policy_state"], shown["review_block"]) == ("TBD", "supervisor_required")
    desk.call(other, "GET", opportunity + "/conversion-context", expect=(403,))
    desk.call("marketing", "GET", opportunity + "/conversion-context", expect=(403,))

    claim, decision = claimed(desk, deal)
    ask, path = {"missing": ["客戶回覆原件"]}, decision.replace("/decision", "/evidence-requests")
    desk.refused(seller, path, ask, claim.etag, 403, "forbidden")
    desk.refused(SUPERVISOR, path, {"missing": []}, claim.etag, 422, "validation_failed")
    asked = desk.done("M10", SUPERVISOR, path, ask, claim.etag)
    desk.refused(SUPERVISOR, path, ask, asked.etag, 409, "evidence_already_requested")
    assert asked.body["evidence_request"]["missing"] == ["客戶回覆原件"] and asked.body["state"] == "claimed"

    # The same activity again adds nothing. One recorded after the payment is kept but never counts.
    etag = desk.call(seller, "GET", opportunity).etag
    body = desk.claim_body(seller, deal, deal["activity"].body["id"])
    desk.refused(seller, opportunity + "/conversion-claims", body, etag, 422, "evidence_not_added")
    late = desk.activity(seller, opportunity, etag)
    assert late.body["attribution_review_reason"] == "late_entry_pending_approval"
    answer = desk.done("M10", seller, opportunity + "/conversion-claims", {**body, "sales_activity_ids": [late.body["id"]]}, late.etag)
    assert answer.body["evidence_request"]["answered_by"] == desk.actor(seller)
    shown = context(desk, SUPERVISOR, opportunity)
    assert [row["activity_ids"] for row in shown["claims"]] == [[deal["activity"].body["id"]], [late.body["id"]]]
    assert shown["review_block"] is None and shown["transactions"][0]["conversion_id"] == claim.body["id"]
    only_late = {**desk.ruling("approve", seller), "qualifying_activity_ids": [late.body["id"]]}
    desk.refused(SUPERVISOR, decision, only_late, answer.etag, 422, "evidence_insufficient")
    desk.done("M10", SUPERVISOR, decision, desk.ruling("approve", seller), answer.etag, events=[CHANGED, DECIDED])
    shown = context(desk, SUPERVISOR, opportunity)
    assert (shown["facilitator_id"], shown["review_block"], shown["commission"]) == (
        desk.actor(seller), "conversion_already_decided", {"state": "none", "recipient_ids": []})


def test_c_an_unanswered_payment_is_listed_with_what_is_missing(desk):
    deal = source_deal(desk, hold_payment=True)
    transaction, = context(desk, deal["seller"], deal["opportunity"])["transactions"]
    assert transaction["established"] is False and transaction["paid_at"] is None
    assert {"payment_result_unknown", "contract_not_effective"} <= set(transaction["blockers"])
    desk.call("payment-adapter", "POST", "/webhooks/payments", deal["callback"], headers=desk.webhook_headers("payment-provider-01"))
    settled, = context(desk, deal["seller"], deal["opportunity"])["transactions"]
    assert settled["established"] and settled["finance_transaction_ref"] == transaction["finance_transaction_ref"]


def test_c_a_refund_shows_the_original_deal_its_amount_and_the_commission_step(desk):
    deal = source_deal(desk)
    claim, decision = claimed(desk, deal)
    desk.done("M10", SUPERVISOR, decision, desk.ruling("approve", deal["seller"]), claim.etag, events=[CHANGED, DECIDED])
    with earned_refund_window():
        _closed, entries = desk.month_close(deal["business"])
    before = context(desk, SUPERVISOR, deal["opportunity"])
    assert before["commission"] == {"state": "approved", "recipient_ids": [desk.actor(deal["seller"])]} and before["refunds"] == []
    request = refund_body(desk, deal, 500, recognition=entries[0]["calculation"]["recognition_id"], earned=500)
    _path, refund, _key = approve_and_send(desk, request)
    assert send_callback(desk, confirmed_callback(desk, refund, 500)[0])["status"] == "accepted"
    after = context(desk, SUPERVISOR, deal["opportunity"])
    shown, = after["refunds"]
    assert (shown["refund_id"], Decimal(shown["amount"]["amount"]), bool(shown["confirmed_at"])) == (refund, 500, True)
    assert after["conversion"]["finance_transaction_ref"] == deal["payment_id"] and after["claims"] == before["claims"]


# ---------------------------------------------------------------------------- UC-12-D
def test_d_the_whole_batch_is_shown_by_result_and_money_stays_apart(desk):
    deal = source_deal(desk)
    claim, decision = claimed(desk, deal)
    desk.done("M10", SUPERVISOR, decision, desk.ruling("approve", deal["seller"]), claim.etag, events=[CHANGED, DECIDED])
    rest = [row for row in desk.read(SUPERVISOR, S01)["decisions"] if row["opportunity_id"] not in deal["opportunity"]]
    for row, body in zip(rest, ({"action": "close_failed", "outcome": "declined"},
                                {"action": "record_outcome", "outcome": "unreachable", "next_step": "改日再撥"})):
        path, case = case_of(desk, row)
        desk.done("M10", desk.seller(row), path, body, case.etag, events=[CHANGED])
    early, = desk.cohorts()
    assert (early["denominator"], early["success_rate"]) == (0, None) and early["matures_through"] > iso(utc())
    later = utc() + timedelta(days=8)
    desk.m10._clock = lambda: later
    batch, = desk.cohorts()
    counted = {row["outcome"]: row["count"] for row in batch["outcomes"]}
    assert counted == {"converted_new_subscription": 1, "declined": 1, "unreachable": 1, "uncontacted": 3}
    assert sum(counted.values()) == batch["assigned"] == len(batch["cases"]) == 6
    assert batch["unreported_outcomes"] == ["price_reduced_retention"]  # Said, not shown as zero.
    money = batch["realized"]
    assert Decimal(money["collected"]) > 0 and Decimal(money["recognized"]) == Decimal(money["refunded"]) == 0
    assert (money["cost"], money["contribution"], money["cost_state"], money["expected_state"]) == (None, None, "unsettled", "TBD")
    shared, = desk.cohorts("marketing")
    assert shared["realized"] is None and shared["cases"] == [] and shared["outcomes"] == batch["outcomes"]


# ---------------------------------------------------------------------------- UC-12-E
def test_e_a_stopped_rule_sends_out_nothing_more_and_keeps_what_it_sent(desk, clock):
    sent = desk.generate()
    stop = {"action": "stop", "number": 1, "reason": "誤派原服務問題"}
    desk.refused("sales", S01 + "/rules", stop, '"1"', 403, "forbidden")
    stopped = desk.done("M10", SUPERVISOR, S01 + "/rules", stop, '"1"', events=["crm.source_rule_changed"])
    assert (stopped.body["stop"]["reason"], stopped.body["stop"]["actor_id"]) == ("誤派原服務問題", desk.actor(SUPERVISOR))
    desk.leads(1, clock.now)
    desk.refused(SUPERVISOR, S01 + "/generations", {"number": 1}, stopped.etag, 409, "dispatch_stopped")
    page = desk.read(SUPERVISOR, S01)
    assert (page["assignable"], page["blockers"], len(page["decisions"])) == (False, ["dispatch_stopped"], len(sent))


# ---------------------------------------------------------------------------- UC-12-F
def test_f_the_list_tells_a_served_self_service_customer_from_a_lapsed_or_held_one(desk):
    desk.policy()
    deal = onboard_customer(desk, seed_configuration(desk), "member-a", "合成客戶甲", "+886900000101")
    customer, now = deal["customer_id"], utc()
    desk.contract_event(customer, now - timedelta(days=40), now - timedelta(days=10))
    entry, path, etag = desk.available(customer)
    assert (entry["entry_reason"], entry["hold"], entry["coverage"]["active"]) == ("unassigned_web", None, True)
    assert sorted(row["active"] for row in entry["coverage"]["services"]) == [False, True]
    assert entry["coverage"]["ends_at"] == max(row["ends_at"] for row in entry["coverage"]["services"])

    restriction = desk.m11.restriction
    restriction.restrict(desk.world.tenant_id, customer, source="aml")
    held, = desk.entries(customer)
    assert (held["state"], held["hold"], held["allowed_actions"]) == ("suppressed", "restricted", [])
    assert "aml" not in str(held)
    desk.refused("sales", path, desk.pool_claim("sales"), etag, 409, "pool_entry_not_available")
    restriction.clear(desk.world.tenant_id, customer)
    assert desk.entries(customer)[0]["state"] == "available"


def test_f_a_supervisor_previews_then_returns_only_the_named_customer(desk):
    desk.policy()
    customer, now = desk.customer(), utc()
    desk.contract_event(customer, now - timedelta(days=40), now - timedelta(days=10))
    desk.assign(customer, "sales")
    at = utc()
    history = desk.history(customer)
    preview = desk.done("M11", SUPERVISOR, EVALUATIONS, desk.evaluation(customer, at, dry_run=True))
    row, = preview.body["candidates"]
    assert (row["outcome"], row["reason"]) == ("eligible", "all_paid_services_lapsed") and desk.history(customer) == history
    sweep = {key: value for key, value in desk.evaluation(customer, at, dry_run=False).items() if key != "customer_ids"}
    desk.refused(SUPERVISOR, EVALUATIONS, sweep, None, 422, "validation_failed")
    desk.refused("sales", EVALUATIONS, desk.evaluation(customer, at, dry_run=False), None, 403, "forbidden")
    returned = desk.done("M11", SUPERVISOR, EVALUATIONS, desk.evaluation(customer, at, dry_run=False), events=[ASSIGNED, ASSIGNED, ENTERED])
    assert returned.body["eligible_count"] == 1
    entry, _path, _etag = desk.available(customer)
    assert (entry["entry_reason"], entry["coverage"]["active"]) == ("paid_service_lapse", False)


def test_f_a_draft_policy_never_moves_a_customer(desk):
    draft = desk.policy(approved=False).body["policy_version"]
    customer, now = desk.customer(), utc()
    desk.contract_event(customer, now - timedelta(days=40), now - timedelta(days=10))
    body = desk.evaluation(customer, now, dry_run=True, version=draft)
    assert desk.done("M11", SUPERVISOR, EVALUATIONS, body).body["rule_status"] == "proposed"
    desk.refused(SUPERVISOR, EVALUATIONS, {**body, "dry_run": False}, None, 422, "policy_not_approved")


def test_f_only_the_claimant_sees_a_way_to_open_work_and_others_see_a_count(desk):
    desk.policy()
    customer, now = desk.customer(), utc()
    desk.contract_event(customer, now - timedelta(days=40), now - timedelta(days=10))
    entry, path, etag = desk.available(customer)
    view = f"/crm/customers/{customer}/redevelopment"
    assert desk.read("sales", view)["blockers"] == ["claim_not_current"]
    desk.call("marketing", "GET", view, expect=(403,))
    desk.done("M11", "sales", path, desk.pool_claim("sales"), etag, events=[ASSIGNED])
    mine = desk.read("sales", view)
    assert mine["blockers"] == [] and mine["pool_entry_id"] == entry["id"] and mine["opportunities"] == []
    body = {"customer_id": customer, "type": "reactivation", "service_code": mine["contactable_services"][0], "reason_code": "pool_redevelopment",
            "owner_id": desk.actor("sales"), "due_at": iso(now + timedelta(days=5)), "source_pool_entry_id": entry["id"]}
    desk.refused("sales-2", "/crm/opportunities", {**body, "owner_id": desk.actor("sales-2")}, None, 409, "claim_owner_mismatch")
    opened = desk.done("M10", "sales", "/crm/opportunities", body, events=[CHANGED])
    desk.refused("sales", "/crm/opportunities", body, None, 409, "duplicate_open_opportunity")
    assert [row["id"] for row in desk.read("sales", view)["opportunities"]] == [opened.body["id"]]
    theirs = desk.read("sales-2", view)
    assert theirs["opportunities"] == [] and theirs["other_open"] == 1 and "claim_not_current" in theirs["blockers"]


# ---------------------------------------------------------------------------- published contract
def test_the_answers_of_this_task_follow_the_published_contract(desk):
    components = yaml.safe_load((ROOT / "api/openapi.yaml").read_text(encoding="utf-8"))["components"]

    def check(name, body):
        Draft202012Validator({"$ref": f"#/components/schemas/{name}", "components": components},
                             format_checker=FormatChecker()).validate(body)

    desk.policy()
    deal = source_deal(desk)
    claim, decision = claimed(desk, deal)
    asked = desk.call(SUPERVISOR, "POST", decision.replace("/decision", "/evidence-requests"), {"missing": ["原件"]}, etag=claim.etag)
    check("Conversion", asked.body)
    check("ConversionContext", context(desk, SUPERVISOR, deal["opportunity"]))
    check("CrmSourceView", desk.read(SUPERVISOR, S01))
    check("CrmSourceCase", desk.read(SUPERVISOR, deal["opportunity"] + "/source-case"))
    check("CrmSourceCohorts", desk.read(SUPERVISOR, S01 + "/cohorts"))
    check("PoolEntryPage", desk.read(SUPERVISOR, "/ownership/company-pool"))
    check("CustomerRedevelopment", desk.read(SUPERVISOR, f"/crm/customers/{deal['customer_id']}/redevelopment"))
    preview = desk.evaluation(deal["customer_id"], utc(), dry_run=True)
    check("PoolEvaluationResult", desk.call(SUPERVISOR, "POST", EVALUATIONS, preview, expect=(202,)).body)
