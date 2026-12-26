"""UC-18 terms that travel with one revision: claims, validity, activity evidence and policy assessment.

Mounted HTTP routes on the default synthetic composition. Dates here are examples of what an
applicant might declare. None of them is a company or statutory period.
"""
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest

from modules.compliance import service, usage_review
from modules.compliance.service import USE
from qa.test_ux_v4_compliance import (
    MARKETING, REVIEWER, SUPERVISOR, asset, checked, problem, read, schemas, target, use, write,
)
from tests.modules.compliance.test_ux5_policy_applicability import SCOPE, versions
from tests.modules.compliance.test_ux5_subflow_behavior import (
    approve, board_of, commit, desk, enacted, judged, material, policy, propose, refuse, ruling, submit, usage,
)
from tests.modules.compliance.test_ux5_usage_review_http import PLACEMENT, page

NOW = datetime.now(timezone.utc)


def stamp(at):
    return at.isoformat().replace("+00:00", "Z")


def submitted(desk, **terms):
    view, _ = commit(desk, "/materials", material(desk, **terms), MARKETING, None, status=201)
    [row] = view["versions"]
    return submit(desk, view, row), row


def claim(text, basis, source):
    return {"text": text, "kind": "performance", "performance_basis": basis, "source_ref": source, "data_as_of": "2026-11-30"}


def test_a_pool_result_cannot_come_back_as_the_customers_own(desk):
    pool = claim("合成 pool 年化報酬", "pool", "research:synthetic-pool")
    refuse(desk, "/materials", material(desk, claims=[{**pool, "performance_basis": None}]), MARKETING, None,
           422, "COMPLIANCE_CLAIM_BASIS_INVALID")
    view, row = submitted(desk, claims=[pool, claim("合成無來源績效", "model", None)], disclosure="合成揭露")
    path = f"/materials/{view['id']}"
    assert view["claim_gaps"] == [{"claim_index": 1, "code": "source_missing"}]
    refuse(desk, path + "/decisions", ruling(desk, row, "approve", "合成核准"), REVIEWER, 2, 409, "COMPLIANCE_CLAIM_UNSUPPORTED")
    finding = {"claim_index": 1, "location": "第 2 段", "category": "missing_evidence", "comment": "合成修正要求"}
    refuse(desk, path + "/decisions", {**ruling(desk, row, "return", "合成退修"), "findings": [{**finding, "claim_index": 2}]},
           REVIEWER, 2, 422, "COMPLIANCE_FINDING_CLAIM_NOT_FOUND")
    view, _ = commit(desk, path + "/decisions", {**ruling(desk, row, "return", "合成退修"), "findings": [finding]}, REVIEWER, 2)
    assert view["versions"][0]["decisions"][0]["findings"] == [finding]

    renamed = {**pool, "performance_basis": "customer_actual"}
    view, _ = commit(desk, path + "/versions", material(desk, claims=[renamed]), MARKETING, 3, status=201)
    second = view["versions"][1]
    view = submit(desk, view, second)
    assert view["claim_gaps"] == [{"claim_index": 0, "code": "performance_basis_changed"}]
    refuse(desk, path + "/decisions", ruling(desk, second, "approve", "合成核准"), REVIEWER, 5, 409, "COMPLIANCE_CLAIM_UNSUPPORTED")
    assert view["effective_revision"] is None and view["versions"][0]["claims"][0] == pool


def test_an_expired_approval_covers_no_new_use_and_is_not_inherited(desk, monkeypatch):
    period = {"valid_from": stamp(NOW - timedelta(days=1)), "valid_until": stamp(NOW + timedelta(days=30))}
    refuse(desk, "/materials", material(desk, valid_from=period["valid_until"], valid_until=period["valid_from"]), MARKETING,
           None, 422, "COMPLIANCE_VALIDITY_PERIOD_INVALID")
    refuse(desk, "/materials", material(desk, valid_from=period["valid_from"]), MARKETING, None,
           422, "COMPLIANCE_VALIDITY_PERIOD_INVALID")
    view, row = submitted(desk, **period)
    view = approve(desk, view, row)
    path = f"/materials/{view['id']}"
    assert view["approval_period"] == "in_period"
    view, _ = usage(desk, view, row, placement_ref="within-period")

    later = NOW + timedelta(days=31)
    monkeypatch.setattr(service, "utc_now", lambda: later)
    shown = read(desk.client, path).json()
    assert shown["approval_period"] == "expired" and USE not in shown["allowed_actions"] and shown["uses"] == view["uses"]
    [listed] = [item for item in read(desk.client, "/materials").json()["items"] if item["id"] == view["id"]]
    assert listed["approval_period"] == "expired"
    refuse_late(desk, path, row, view["version"])
    # Asking again with the same dates cannot extend anything. New dates need their own approval.
    view, _ = commit(desk, path + "/versions", material(desk, **period), MARKETING, view["version"], status=201)
    view = submit(desk, view, view["versions"][1])
    refuse(desk, path + "/decisions", ruling(desk, view["versions"][1], "approve", "合成延用"), REVIEWER,
           view["version"], 409, "COMPLIANCE_APPROVAL_EXPIRED")
    # A revision without dates reports that. No default period is assumed for it.
    undeclared, first = submitted(desk)
    assert approve(desk, undeclared, first)["approval_period"] == "undeclared"


def refuse_late(desk, path, row, version):
    # The channel is asked once, because a page still live after expiry would be a deviation.
    problem(write(desk.client, path + "/uses", use(desk.client, row), version=version), 409, "COMPLIANCE_APPROVAL_EXPIRED")
    assert read(desk.client, path).json()["version"] == version


def test_an_event_keeps_qualified_speakers_and_only_real_consent(desk, monkeypatch):
    view = desk.approved()
    path, row = f"/materials/{view['id']}", view["versions"][0]
    later = datetime.now(timezone.utc) + timedelta(hours=3)
    monkeypatch.setattr(service, "utc_now", lambda: later)
    held = {"held_at": stamp(later - timedelta(hours=2)), "ended_at": stamp(later - timedelta(hours=1)), "attendees": 40,
            "speakers": [{"name": "合成講者", "qualification_ref": "synthetic-qualification", "qualification_valid_until": None}],
            "consent_refs": ["contact-a", "contact-b"],
            "consent_evidence_asset_id": asset(desk.client, f"合成同意 {uuid4()}")["asset_id"]}
    expired = [{**held["speakers"][0], "qualification_valid_until": "2020-01-01"}]
    for change, status, code in (
        ({"speakers": expired}, 409, "COMPLIANCE_SPEAKER_NOT_QUALIFIED"),
        ({"ended_at": stamp(later - timedelta(hours=3))}, 422, "COMPLIANCE_ACTIVITY_TIME_INVALID"),
        ({"held_at": stamp(later - timedelta(days=2))}, 409, "COMPLIANCE_ACTIVITY_OUTSIDE_APPROVAL"),
        ({"attendees": 1}, 422, "COMPLIANCE_CONSENT_COUNT_INVALID"),
        ({"consent_evidence_asset_id": None}, 422, "COMPLIANCE_CONSENT_EVIDENCE_REQUIRED"),
    ):
        refuse(desk, path + "/uses", use(desk.client, row, activity={**held, **change}), MARKETING, 3, status, code)

    view, _ = usage(desk, view, row, placement_ref="event-1", activity=held, cost_twd_cents=900, opportunities=0, conversions=0)
    again = {**held, "consent_refs": ["contact-b", "contact-c"],
             "consent_evidence_asset_id": asset(desk.client, f"合成同意 {uuid4()}")["asset_id"]}
    view, _ = usage(desk, view, row, placement_ref="event-2", activity=again, cost_twd_cents=300, opportunities=0, conversions=0)
    [total] = view["metrics_by_source"]
    # Eighty people attended, three agreed to be contacted, and none of them is an opportunity yet.
    assert (total["consented_contacts"], total["cost_per_consented_contact_twd_cents"], total["opportunities"]) == (3, 400, 0)
    assert view["uses"][0]["consent_evidence"]["asset_id"] == held["consent_evidence_asset_id"]


def test_an_event_without_its_speakers_is_recorded_but_not_confirmed(desk, monkeypatch):
    view, row = submitted(desk, purpose="event", channel="event")
    view = approve(desk, view, row)
    path = f"/materials/{view['id']}"
    later = datetime.now(timezone.utc) + timedelta(hours=3)
    for module in (service, usage_review):
        monkeypatch.setattr(module, "utc_now", lambda: later)
    held = {"held_at": stamp(later - timedelta(hours=2)), "ended_at": stamp(later - timedelta(hours=1)), "attendees": 0,
            "speakers": [{"name": "合成講者", "qualification_ref": "synthetic-qualification", "qualification_valid_until": None}],
            "consent_refs": [], "consent_evidence_asset_id": None}
    desk.publish(view, page(placement=PLACEMENT, channel="event", purpose="event"))
    for extra in ({}, {"activity": held}):
        view, _ = usage(desk, view, row, **extra)
    review = desk.review(view["id"])
    for item in review["uses"]:
        filing = {"subject_id": item["id"], "requirement": "not_required", "basis": "合成逐案判斷", "receipt_asset_id": None}
        review, _ = commit(desk, path + "/usage-review/filings", filing, REVIEWER, review["version"])

    def confirmation(item):
        return {"use_id": item["id"], "reason": "合成確認",
                "evidence_asset_id": asset(desk.client, f"合成確認 {uuid4()}", REVIEWER)["asset_id"]}

    bare, full = review["uses"]
    assert (bare["content_status"], full["content_status"]) == ("matched", "matched")
    offered = read(desk.client, path + "/usage-review", REVIEWER).json()["allowed_actions"]
    assert [item["subject_id"] for item in offered if item["action"] == usage_review.CONFIRM] == [full["id"]]
    refuse(desk, path + "/usage-review/confirmations", confirmation(bare), REVIEWER, review["version"],
           409, "COMPLIANCE_ACTIVITY_EVIDENCE_MISSING")
    review, _ = commit(desk, path + "/usage-review/confirmations", confirmation(full), REVIEWER, review["version"])
    assert [item["confirmation"] is None for item in review["uses"]] == [True, False]


def test_a_page_still_live_after_expiry_becomes_tracked_work(desk, monkeypatch):
    view, row = submitted(desk, valid_from=stamp(NOW - timedelta(days=1)), valid_until=stamp(NOW + timedelta(days=1)))
    view = approve(desk, view, row)
    view, _ = usage(desk, view, row)
    used_id = view["uses"][0]["id"]
    # Two days later the channel still shows the approved text.
    monkeypatch.setattr(usage_review, "utc_now", lambda: NOW + timedelta(days=3))
    desk.publish(view, page(placement=PLACEMENT, age=-timedelta(days=2)))
    review, _ = commit(desk, f"/materials/{view['id']}/usage-review/use-checks", {"use_id": used_id}, MARKETING, view["version"])
    [case] = review["deviations"]
    assert case["use"]["id"] == used_id and case["targets"][0]["differences"] == ["period"] and review["new_use_blocked"]


SOURCE = {"type": "product_decision", "ref": "decision-synthetic"}
IMPACTS = [{"area": area, "affected": area == "contract", "reference": "UC-18", "detail": "合成逐項判斷"}
           for area in ("policy", "contract", "disclosure", "permission", "rule", "training")]


def test_a_change_that_does_not_apply_keeps_its_reason_and_the_version_in_force(desk):
    board = enacted(desk, ("contract",))
    [first] = versions(board)
    body = {**policy(desk, "contract", transition=None), "applies": False}
    refuse(desk, "/policies/versions", body, REVIEWER, board["version"], 422, "COMPLIANCE_CHANGE_SOURCE_REQUIRED")
    board, _ = propose(desk, board, {**body, "change_source": SOURCE})
    assert board["open_items"] == []
    board = judged(desk, board, "contract", "approve", "合成確認不適用")[0]
    kept, ruled = versions(board)
    assert kept == first and (ruled["state"], ruled["effective_at"], ruled["applicability"]) == (
        "not_applicable", None, body["applicability"])
    assert ruled["change_source"] == SOURCE and ruled["decision"]["reason"] == "合成確認不適用"


def test_named_impacts_and_the_effective_date_both_hold_a_version_back(desk, monkeypatch):
    start = NOW + timedelta(days=10)
    body = {**policy(desk, "contract"), "change_source": SOURCE, "effective_from": stamp(start)}
    board, _ = propose(desk, board_of(desk), {**body, "impacts": IMPACTS[:-1]})
    assert [(item["code"], item["responsible_role"]) for item in board["open_items"]] == [
        ("impact:training", "contract_supervisor"), ("effective_from", "compliance_supervisor")]
    row = versions(board)[0]
    refuse(desk, "/policies/decisions", ruling(desk, row, "approve", "合成核定", SUPERVISOR, service_scope=SCOPE, document="contract"),
           SUPERVISOR, board["version"], 409, "COMPLIANCE_POLICY_IMPACT_INCOMPLETE")
    board = judged(desk, board, "contract", "return")[0]
    board, _ = propose(desk, board, {**body, "impacts": IMPACTS})
    board = judged(desk, board, "contract", "approve")[0]
    waiting = versions(board)[1]
    assert waiting["state"] == "pending_effective" and [item["code"] for item in board["open_items"]] == ["effective_from"]
    confirm = {"service_scope": SCOPE, "document": "contract", **target(waiting), "reason": "合成生效查核",
               "evidence_asset_id": asset(desk.client, f"合成生效查核 {uuid4()}", SUPERVISOR)["asset_id"]}
    refuse(desk, "/policies/activations", confirm, SUPERVISOR, board["version"], 409, "COMPLIANCE_POLICY_NOT_YET_DUE")
    monkeypatch.setattr(service, "utc_now", lambda: start)
    board, _ = commit(desk, "/policies/activations", confirm, SUPERVISOR, board["version"])
    assert versions(board)[1]["state"] == "approved" and board["open_items"] == []


@pytest.mark.parametrize("document,allowed", [("contract", True), ("disclosure", False)])
def test_a_responsible_role_prepares_only_its_own_document(desk, schemas, document, allowed):
    owner = "contract-supervisor"
    board = checked(read(desk.client, "/policies", owner), 200, schemas, "CompliancePolicyBoard")
    assert board["owned_documents"] == ["contract"]
    body = policy(desk, document, actor=owner)
    if allowed:
        board, _ = propose(desk, board, body, owner)
        assert versions(board, document)[0]["state"] == "submitted"
    else:
        refuse(desk, "/policies/versions", body, owner, 1, 403, "COMPLIANCE_POLICY_DOCUMENT_ROLE_REQUIRED", denied=1)
    problem(read(desk.client, "/materials", owner), 403, "AUTHORIZATION_DENIED")
