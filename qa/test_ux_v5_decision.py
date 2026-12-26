"""UC-05 repair, version choice, closure and impact, through the normal routes.

These cases complete tests/modules/decision/test_ux5_subflow_behavior.py. Every case starts at the
signed ``POST /decision-events``. A test only changes what the synthetic source answers. Stores are
read to count effects and never written.
"""
from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timedelta
from functools import cache
import json
from types import SimpleNamespace
from uuid import uuid4

from jsonschema import Draft202012Validator, FormatChecker
import pytest
import yaml

from longhao_platform.app import SyntheticAuthenticator
from longhao_platform.contracts import ROOT
from longhao_platform.synthetic_identities import PERSONAS_BY_KEY
from longhao_platform.synthetic_seed import SERVICE_CODE, Seeder, onboard_customer, seed_configuration
from longhao_platform.types import utc_now
from modules.pantheon_intake.domain import wire_time
from qa.test_ux_v4_decision import CASES, action, event_from, identity, platform, post_event  # noqa: F401
from qa.test_ux_v4_research import publish_decision, review, upload, workspace
from tests.modules.decision.test_ux5_subflow_behavior import (
    ANALYST_ID, SUPERVISOR, assign, authority_of, commit, confirm, effects, fresh_evidence, handed_off, in_queue,
    notify, opened_for, problem, read, receive, refuse, replay, review_path, shared_report, subscribe,
)

SUPERVISOR_ID = str(PERSONAS_BY_KEY[SUPERVISOR].id)


def status_of(client, case_id, actor=SUPERVISOR):
    response = client.get(f"{CASES}/{case_id}/source-status", headers=identity(actor))
    assert response.status_code == 200, response.text
    return response.json()


def later(**offset):
    return wire_time(utc_now() + timedelta(**offset))


def isolate(client, world, event, **change):
    """The source sends other content under the same event number."""
    other = {**event, **change}
    with effects(world, audits=1, events=1, intake_keys=1):
        problem(post_event(client, other), 409, "DECISION_HASH_CONFLICT")
    return other


def reviewed(client, path, content, **options):
    """One draft with both reviews approved, so only its publication scope is still open."""
    uploaded = upload(client, path, workspace(client, path), content, **options)
    assert uploaded.status_code == 201, uploaded.text
    draft = uploaded.json()["versions"][0]
    first = review(client, path, draft, "approve").json()["versions"]
    draft = next(row for row in first if row["id"] == draft["id"])
    second = review(client, path, draft, "approve", actor="compliance-reviewer", kind="compliance")
    assert second.status_code == 201, second.text
    return draft["id"], second.headers["etag"]


def set_scope(client, path, draft):
    now = utc_now()
    version_id, etag = draft
    return client.post(f"{path}/research-versions/{version_id}/publication-scope", json={
        "action": "entry", "rationale": "依已覆核研究建立（合成）", "signal_text": "【2330】合成對客訊號，請依適用受眾規則閱覽。",
        "template_version": "ux4-formal-signal-v1",
        "audience_policy": {"policy_id": str(uuid4()), "policy_version": "audience-ux4-v1", "service_codes": [SERVICE_CODE],
                            "restriction_policy_version": "restriction-ux4-v1"},
        "valid_from": wire_time(now), "valid_until": wire_time(now + timedelta(days=30)),
    }, headers={**identity(), "If-Match": etag, "Idempotency-Key": f"scope:{uuid4()}"})


def unanswered(*_):
    raise TimeoutError


# ---- UC-05-A: who holds the work, and until when --------------------------------


def test_the_queue_names_the_owner_the_next_step_and_only_an_approved_deadline(platform):
    client, world = platform
    event = event_from(client, "model")
    record = read(client, receive(client, world, event)["decision_case_id"])

    def row():
        (found,) = in_queue(client, event)["items"]
        return found["owner_actor_id"], found["assigned_analyst_id"], found["next_step"], found["due_at"]

    # BIZ-RES-01 is not approved, so the platform derives no limit of its own.
    assert row() == (None, None, "take", None) and record.json()["deadline"] is None
    taken = commit(client, world, record, "take")
    assert row() == (ANALYST_ID, None, "select_research", None)

    due = later(days=2)
    refuse(client, world, taken, "set_deadline", 403, "DECISION_SUPERVISOR_REQUIRED", due_at=due)
    refuse(client, world, taken, "set_deadline", 422, "DECISION_DUE_AT_INVALID", SUPERVISOR, due_at=later(minutes=-1))
    refuse(client, world, taken, "set_deadline", 422, "DECISION_ACTION_INVALID", SUPERVISOR)
    refuse(client, world, taken, "supplement", 422, "DECISION_ACTION_INVALID", due_at=due)
    limited = commit(client, world, taken, "set_deadline", SUPERVISOR, due_at=due, reason="本案核定兩日（合成）")
    deadline = limited.json()["deadline"]
    assert (deadline["due_at"], deadline["approved_by"], deadline["reason"]) == (due, SUPERVISOR_ID, "本案核定兩日（合成）")
    assert limited.json()["state"] == "opened" and row() == (ANALYST_ID, None, "select_research", due)

    handed = commit(client, world, read(client, record.json()["id"]), "supplement", handoff=True)
    assert row()[2] == "assign_research"
    assign(client, world, handed)
    assert row() == (ANALYST_ID, ANALYST_ID, "continue_research", due)


def test_stopped_work_leads_the_queue_and_closed_work_ends_it(platform):
    client, world = platform
    closed, waiting, stopped = (event_from(client, "model") for _ in range(3))
    for event in (stopped, closed, waiting):
        receive(client, world, event)
    commit(client, world, read(client, in_queue(client, closed)["items"][0]["id"], SUPERVISOR), "decline", SUPERVISOR)
    isolate(client, world, stopped, rationale="不同內容（合成）")
    listed = client.get(CASES, params={"portfolio_kind": "model", "limit": 100}, headers=identity()).json()["items"]
    order = [row["event_id"] for row in listed]
    assert order.index(stopped["event_id"]) < order.index(waiting["event_id"]) < order.index(closed["event_id"])


# ---- UC-05-B: one event, several contents ---------------------------------------


def test_each_resend_adds_a_receipt_with_its_own_time_and_no_work(platform):
    client, world = platform
    event = event_from(client, "model")
    accepted = receive(client, world, event)
    before = read(client, accepted["decision_case_id"]).json()
    for _ in range(2):
        with effects(world, intake_keys=1):
            assert post_event(client, event).json() == {**accepted, "status": "duplicate"}
    with effects(world):
        status = status_of(client, before["id"])
    assert status["receipt_count"] == 3
    assert [row["kind"] for row in status["receipts"]] == ["original", "duplicate", "duplicate"]
    times = [row["received_at"] for row in status["receipts"]]
    assert times == sorted(set(times)) and times[0] == accepted["received_at"]
    assert read(client, before["id"]).json() == before


def test_the_original_event_can_be_queried_without_deciding(platform, monkeypatch):
    client, world = platform
    event = event_from(client, "model")
    accepted, assigned = handed_off(client, world, event)
    path = review_path(assigned)
    with monkeypatch.context() as source:
        source.setattr(authority_of(world), "lookup", unanswered)
        problem(post_event(client, {**event, "rationale": "待查內容（合成）"}), 503, "DECISION_SOURCE_QUERY_UNKNOWN")
        record = read(client, accepted["decision_case_id"], SUPERVISOR)
        assert record.json()["next_step"] == "query_source"
        # No answer is an answer to record. It is not "does not exist", and it decides nothing.
        asked = commit(client, world, record, "query_source", SUPERVISOR, key="b-query-unknown")
        (row,) = asked.json()["conflicts"]
        assert (row["query_state"], row["query_reason"], row["resolved_at"]) == (None, "DECISION_SOURCE_QUERY_UNKNOWN", None)
        assert not workspace(client, path).json()["allowed_upload"]
        refuse(client, world, read(client, assigned.json()["id"]), "query_source", 409, "DECISION_ACTION_UNAVAILABLE")

    confirm(world, event)
    known = commit(client, world, asked, "query_source", SUPERVISOR)
    (row,) = known.json()["conflicts"]
    assert (row["query_state"], row["resolved_at"], known.json()["next_step"]) == ("digest_mismatch", None, "resolve_conflict")
    assert known.json()["event"] == assigned.json()["event"] and "adopt_version" not in known.json()["allowed_actions"]
    replay(client, world, record, "query_source", "b-query-unknown", asked, SUPERVISOR)
    commit(client, world, known, "retain_original", SUPERVISOR)
    assert workspace(client, path).json()["allowed_upload"]


def anomaly(record, target=None):
    (found,) = [row for row in record.json()["anomalies"] if row["target_payload_sha256"] == target]
    return found["system_classes"], [note["anomaly_class"] for note in found["added"]], found["open"]


@pytest.mark.parametrize("found", ["content", "missing", "time", "entity"])
def test_each_conflict_is_classified_by_the_system_and_a_person_only_adds_to_it(platform, found):
    client, world = platform
    event = event_from(client, "model")
    case_id = receive(client, world, event)["decision_case_id"]
    change, system = {
        "content": ({}, []),
        "missing": ({"evidence": [{"asset_id": str(uuid4()), "sha256": "0" * 64}]}, ["missing_field"]),
        "time": ({"data_at": wire_time(datetime.fromisoformat(event["decided_at"]) + timedelta(seconds=1))}, ["time_reversed"]),
        "entity": ({"portfolio": {**event["portfolio"], "owner_ref": "OTHER-COMPANY-SYN"}}, ["entity_mismatch"]),
    }[found]
    isolate(client, world, event, event_version=2, rationale="不同內容（合成）", **change)
    record = read(client, case_id, SUPERVISOR)
    (conflict,) = record.json()["conflicts"]
    target, system = conflict["payload_sha256"], ["content_conflict", *system]
    assert anomaly(record, target) == (system, [], True)

    added = next(name for name in ("entity_mismatch", "time_reversed") if name not in system)
    refuse(client, world, read(client, case_id), "classify_anomaly", 409, "DECISION_ACTION_UNAVAILABLE",
           anomaly_class=added, target_payload_sha256=target)
    refuse(client, world, record, "classify_anomaly", 422, "DECISION_ACTION_INVALID", SUPERVISOR, target_payload_sha256=target)
    refuse(client, world, record, "classify_anomaly", 422, "DECISION_SCHEMA_INVALID", SUPERVISOR,
           anomaly_class="content_conflict", target_payload_sha256=target)
    for wrong in ({}, {"target_payload_sha256": "f" * 64}):
        refuse(client, world, record, "classify_anomaly", 409, "DECISION_ANOMALY_TARGET_UNAVAILABLE", SUPERVISOR,
               anomaly_class=added, **wrong)
    fields = {"anomaly_class": added, "target_payload_sha256": target, "reason": "人工比對原始文件（合成）"}
    noted = commit(client, world, record, "classify_anomaly", SUPERVISOR, key=f"b-classify-{found}", **fields)
    assert anomaly(noted, target) == (system, [added], True)
    # Naming the anomaly settles nothing and rewrites nothing.
    for name in ("event", "conflicts", "conflict_pending", "next_step", "state", "allowed_actions"):
        assert noted.json()[name] == record.json()[name], name
    note = next(row for row in noted.json()["anomalies"] if row["target_payload_sha256"] == target)["added"][0]
    assert (note["recorded_by"], note["reason"]) == (SUPERVISOR_ID, "人工比對原始文件（合成）")
    audit = world.service("M05", "delivery_decisions").repository.snapshot().audit_events[-1]
    assert (audit["action"], audit["anomaly_class"], audit["target_payload_sha256"]) == ("classify_anomaly", added, target)
    for known in (added, system[-1]):
        if known != "content_conflict":
            refuse(client, world, noted, "classify_anomaly", 409, "DECISION_ANOMALY_RECORDED", SUPERVISOR,
                   anomaly_class=known, target_payload_sha256=target)
    kept = commit(client, world, noted, "retain_original", SUPERVISOR)
    assert anomaly(kept, target) == (system, [added], False)
    replay(client, world, record, "classify_anomaly", f"b-classify-{found}", noted, SUPERVISOR, **fields)


def test_the_time_order_class_does_not_depend_on_the_source_answering(platform, monkeypatch):
    client, world = platform
    event = event_from(client, "member")
    case_id = receive(client, world, event)["decision_case_id"]
    intake = world.service("M05", "delivery_decisions").intake
    monkeypatch.setattr(intake._member_lookup, "lookup", unanswered)
    late = wire_time(datetime.fromisoformat(event["decided_at"]) + timedelta(seconds=1))
    problem(post_event(client, {**event, "data_at": late}), 503, "DECISION_SOURCE_QUERY_UNKNOWN")
    record = read(client, case_id, SUPERVISOR)
    (conflict,) = record.json()["conflicts"]
    assert conflict["query_state"] is None
    assert anomaly(record, conflict["payload_sha256"]) == (["content_conflict", "time_reversed"], [], True)


def test_a_confirmed_version_is_adopted_on_the_same_research_and_the_old_one_is_kept(platform):
    client, world = platform
    event = event_from(client, "model")
    accepted, assigned = handed_off(client, world, event)
    case_id, path = accepted["decision_case_id"], review_path(assigned)
    old_draft = reviewed(client, path, "依第 1 版完成並覆核的草稿")

    supplied = {**event, "event_version": 2, "rationale": "來源更正後的理由（合成）",
                "evidence": [*event["evidence"], fresh_evidence(world, "adopt")]}
    confirm(world, supplied)
    isolate(client, world, supplied)
    record = read(client, case_id, SUPERVISOR)
    refuse(client, world, record, "adopt_version", 403, "DECISION_SUPERVISOR_REQUIRED")
    adopted = commit(client, world, record, "adopt_version", SUPERVISOR, key="b-adopt-version", reason="來源權威已核驗第 2 版")
    detail = adopted.json()
    assert (detail["event"]["event_version"], detail["event"]["evidence"]) == (2, supplied["evidence"])
    assert (detail["id"], detail["review_case_id"], detail["state"]) == (case_id, assigned.json()["review_case_id"], "handed_off")
    assert detail["received_at"] == accepted["received_at"] < detail["event_received_at"]
    (row,) = detail["conflicts"]
    assert (row["resolution"], row["resolved_by"], row["resolution_reason"]) == ("adopted", SUPERVISOR_ID, "來源權威已核驗第 2 版")
    (old,) = detail["superseded_versions"]
    assert old["event"] == assigned.json()["event"] and old["received_at"] == accepted["received_at"]

    # Work reviewed for version 1 stays readable, but cannot be signed as if it answered version 2.
    opened = workspace(client, path)
    assert opened.json()["decision"]["event_sha256"] == detail["event"]["payload_sha256"]
    assert [row["id"] for row in opened.json()["versions"]] == [old_draft[0]]
    with effects(world):
        stale = set_scope(client, path, old_draft)
    problem(stale, 409, "decision_version_changed")
    renewed = set_scope(client, path, reviewed(client, path, "依第 2 版重新完成並覆核的草稿", base=old_draft[0]))
    assert renewed.status_code == 201, renewed.text
    formal = next(row for row in renewed.json()["versions"] if row["decision_scope"])
    assert formal["decision_scope"]["event_sha256"] == detail["event"]["payload_sha256"]

    # Both versions are known content now. Neither opens a second case or a new conflict.
    for known, received in ((event, accepted["received_at"]), (supplied, detail["event_received_at"])):
        with effects(world, intake_keys=1):
            again = post_event(client, known).json()
        assert (again["status"], again["decision_case_id"], again["received_at"]) == ("duplicate", case_id, received)
    assert read(client, case_id, SUPERVISOR).json() == detail
    replay(client, world, record, "adopt_version", "b-adopt-version", adopted, SUPERVISOR, reason="來源權威已核驗第 2 版")


@pytest.mark.parametrize("answer", ["absent", "older"])
def test_only_a_version_the_source_confirms_and_not_an_older_one_can_be_adopted(platform, answer):
    client, world = platform
    event = {**event_from(client, "model"), "event_version": 2}
    accepted = receive(client, world, event)
    other = {**event, "event_version": 1 if answer == "older" else 3, "rationale": "未核驗內容（合成）"}
    if answer == "older":
        confirm(world, other)
    isolate(client, world, other)
    record = read(client, accepted["decision_case_id"], SUPERVISOR)
    assert record.json()["conflicts"][0]["query_state"] == ("confirmed" if answer == "older" else "not_found")
    assert "adopt_version" not in record.json()["allowed_actions"]
    refuse(client, world, record, "adopt_version", 409, "DECISION_ACTION_UNAVAILABLE", SUPERVISOR)
    kept = commit(client, world, record, "retain_original", SUPERVISOR)
    assert kept.json()["event"]["event_version"] == 2 and kept.json()["superseded_versions"] == []


def test_a_member_case_already_in_research_never_changes_version(platform):
    client, world = platform
    event = event_from(client, "member")
    accepted, _ = handed_off(client, world, event)
    supplied = {**event, "event_version": 2, "rationale": "會員來源新版（合成）"}
    confirm(world, supplied)
    isolate(client, world, supplied)
    record = read(client, accepted["decision_case_id"], SUPERVISOR)
    assert record.json()["conflicts"][0]["query_state"] == "confirmed"
    refuse(client, world, record, "adopt_version", 409, "DECISION_ACTION_UNAVAILABLE", SUPERVISOR)
    closed = commit(client, world, record, "decline", SUPERVISOR)
    assert (closed.json()["state"], closed.json()["conflicts"][0]["resolution"]) == ("declined", "declined")


# ---- UC-05-C: missing, lapsed and withdrawn sources -----------------------------


def test_missing_items_are_named_and_the_supplied_version_returns_to_the_same_case(platform):
    client, world = platform
    event = event_from(client, "model")
    record = read(client, receive(client, world, event)["decision_case_id"])
    taken = commit(client, world, record, "take")
    items = [{"field": "risks", "data_period": "2026-11", "note": "風險假設來源"}, {"field": "evidence", "reference": "EVD-SYN-1"}]
    due = later(days=1)
    refuse(client, world, taken, "request_evidence", 422, "DECISION_DUE_AT_INVALID", items=items, due_at=later(hours=-1))
    vague = action(client, taken, "request_evidence", items=[{"note": "請補件"}], due_at=due)
    problem(vague, 422, "DECISION_SCHEMA_INVALID")
    asked = commit(client, world, taken, "request_evidence", items=items, due_at=due, reason="補齊後重驗")
    (request,) = asked.json()["evidence_requests"]
    assert [(row["field"], row["data_period"], row["reference"]) for row in request["items"]] == [
        ("risks", "2026-11", None), ("evidence", None, "EVD-SYN-1")]
    assert (request["due_at"], request["requested_by"], request["resolved_at"]) == (due, ANALYST_ID, None)
    assert asked.json()["next_step"] == "await_source"

    supplied = {**event, "event_version": 2, "evidence": [*event["evidence"], fresh_evidence(world, "supplied")]}
    confirm(world, supplied)
    isolate(client, world, supplied)
    adopted = commit(client, world, read(client, record.json()["id"], SUPERVISOR), "adopt_version", SUPERVISOR)
    assert (adopted.json()["state"], adopted.json()["owner_actor_id"]) == ("opened", ANALYST_ID)
    assert adopted.json()["evidence_requests"][0]["resolved_at"]
    # The original clocks stay with the original version.
    assert adopted.json()["superseded_versions"][0]["event"]["data_at"] == event["data_at"]
    handed = commit(client, world, read(client, record.json()["id"]), "supplement", handoff=True)
    assert handed.json()["id"] == record.json()["id"]


def test_the_holder_classifies_a_case_whose_own_source_is_in_question(platform):
    client, world = platform
    record = read(client, receive(client, world, event_from(client, "model"))["decision_case_id"])
    taken = commit(client, world, record, "take")
    assert taken.json()["anomalies"] == []
    refuse(client, world, taken, "classify_anomaly", 409, "DECISION_ACTION_UNAVAILABLE", anomaly_class="time_reversed")
    asked = commit(client, world, taken, "request_evidence", items=[{"field": "evidence"}], due_at=later(days=1))
    assert anomaly(asked) == (["missing_field"], [], True)
    refuse(client, world, asked, "classify_anomaly", 403, "DECISION_CASE_OWNER_REQUIRED", "analyst-2", anomaly_class="time_reversed")
    refuse(client, world, asked, "classify_anomaly", 403, "DECISION_ACCESS_DENIED", "sales", anomaly_class="time_reversed")
    noted = commit(client, world, asked, "classify_anomaly", anomaly_class="time_reversed", reason="附件日期晚於決策（合成）")
    assert anomaly(noted) == (["missing_field"], ["time_reversed"], True)
    # The source still owes the reply, so the work does not come back to the analyst.
    assert noted.json()["timeline"][-1]["next_role"] == "pantheon_adapter"
    returned = commit(client, world, noted, "return_to_source")
    assert anomaly(returned) == ([], ["time_reversed"], True)
    reopened = commit(client, world, returned, "reopen")
    assert anomaly(reopened) == ([], ["time_reversed"], False)
    assert "classify_anomaly" not in reopened.json()["allowed_actions"]


def test_a_source_refused_before_any_case_carries_its_class(platform):
    client, world = platform
    event = event_from(client, "model")
    refused = {**event, "portfolio": {**event["portfolio"], "owner_ref": "OTHER-COMPANY-SYN"}}
    with effects(world, audits=1, intake_keys=1, quarantine=1):
        problem(post_event(client, refused), 403, "DECISION_SOURCE_SCOPE")
    (row,) = in_queue(client, event, SUPERVISOR)["source_quarantine"]
    assert row["system_classes"] == ["entity_mismatch"]


def without(event, *names):
    return {name: value for name, value in event.items() if name not in names}


def reweighted(event, weight):
    return [{**event["after"][0], "weight_pct": weight}, *event["after"][1:]]


# What the source sends, the refusal it still gets, its class, and what the source has to send again.
REFUSED_CONTENT = {
    "blank_rationale": (lambda e: {**e, "rationale": "   "}, "DECISION_RATIONALE_REQUIRED", ["missing_field"], ["rationale"]),
    "evidence_mismatch": (lambda e: {**e, "evidence": [{**e["evidence"][0], "sha256": "0" * 64}]},
                          "DECISION_EVIDENCE_INVALID", ["missing_field"], ["evidence"]),
    "future_data": (lambda e: {**e, "data_at": later(hours=1), "research_at": None}, "DECISION_TIME_ORDER", ["time_reversed"],
                    ["data_at", "decided_at", "executed_at"]),
    "direction": (lambda e: {**e, "decision_type": "exit"}, "DECISION_DIRECTION_MISMATCH", [],
                  ["decision_type", "before", "after"]),
    "weights": (lambda e: {**e, "after": reweighted(e, "101")}, "DECISION_HOLDINGS_INVALID", [], ["before", "after"]),
    "no_rationale": (lambda e: without(e, "rationale"), "DECISION_SCHEMA_INVALID", ["missing_field"], ["rationale"]),
    "null_rationale": (lambda e: {**e, "rationale": None}, "DECISION_SCHEMA_INVALID", ["missing_field"], ["rationale"]),
    "no_evidence": (lambda e: {**e, "evidence": []}, "DECISION_SCHEMA_INVALID", ["missing_field"], ["evidence"]),
    "several": (lambda e: {**without(e, "data_at", "rationale"), "after": [without(e["after"][0], "weight_pct")]},
                "DECISION_SCHEMA_INVALID", ["missing_field"], ["after", "data_at", "rationale"]),
}


@cache
def inbox_page_contract():
    schemas = yaml.safe_load((ROOT / "api/openapi.yaml").read_text(encoding="utf-8"))["components"]["schemas"]
    return Draft202012Validator({"$ref": "#/components/schemas/DecisionInboxPage", "components": {"schemas": schemas}},
                                format_checker=FormatChecker())


def quarantined(client, event):
    """The rows only a research supervisor sees, and how many are still open across the whole queue."""
    rows = in_queue(client, event, SUPERVISOR)["source_quarantine"]
    page = client.get(CASES, headers=identity(SUPERVISOR)).json()
    inbox_page_contract().validate(page)
    return rows, page["counts"]["quarantined"]


@pytest.mark.parametrize("name", REFUSED_CONTENT)
def test_refused_content_is_kept_until_the_source_corrects_it(platform, name):
    client, world = platform
    change, code, classes, fields = REFUSED_CONTENT[name]
    event = event_from(client, "model")
    refused = change(event)
    open_before = quarantined(client, event)[1]
    with effects(world, audits=1, quarantine=1):
        problem(post_event(client, refused, key="refused-then-corrected"), 422, code)
    with effects(world):
        for key in ("refused-then-corrected", None):
            problem(post_event(client, refused, key=key), 422, code)
    (row,), count = quarantined(client, event)
    assert (row["reason_code"], row["system_classes"], row["correction_fields"]) == (code, classes, fields)
    assert (row["resolved_at"], row["event_version"], row["portfolio_kind"], count) == (None, 1, "model", open_before + 1)
    assert in_queue(client, event, SUPERVISOR)["items"] == in_queue(client, event)["source_quarantine"] == []

    # The source corrects the content under its original key. One case opens and the receipt stays.
    with effects(world, cases=1, audits=1, events=1, intake_keys=1):
        accepted = post_event(client, event, key="refused-then-corrected")
    assert accepted.status_code == 202, accepted.text
    (resolved,), count = quarantined(client, event)
    assert resolved["resolved_at"] and {**resolved, "resolved_at": None} == row and count == open_before
    with effects(world, intake_keys=1):
        assert post_event(client, event).json() == {**accepted.json(), "status": "duplicate"}


def test_member_content_refused_before_a_case_stays_with_the_supervisor(platform):
    client, world = platform
    event = event_from(client, "member")
    with effects(world, audits=1, quarantine=1):
        problem(post_event(client, {**event, "executed_at": event["decided_at"]}), 422, "DECISION_TIME_ORDER")
    (row,), _ = quarantined(client, event)
    assert (row["portfolio_kind"], row["system_classes"]) == ("member", ["time_reversed"])
    for actor in ("analyst", "analyst-2", "analyst-reviewer"):
        page = in_queue(client, event, actor)
        assert (page["source_quarantine"], page["counts"]["quarantined"]) == ([], 0)


def test_another_tenant_cannot_read_a_refused_receipt(platform, monkeypatch):
    client, world = platform
    event = event_from(client, "model")
    problem(post_event(client, without(event, "rationale")), 422, "DECISION_SCHEMA_INVALID")
    foreign = replace(PERSONAS_BY_KEY[SUPERVISOR].principal(), tenant_id=uuid4())

    class TwoTenantAuthenticator(SyntheticAuthenticator):
        def authenticate(self, request):
            return foreign if request.headers.get("authorization") == "test-foreign-tenant" else super().authenticate(request)

    monkeypatch.setattr(client.app.state.runtime, "authenticator", TwoTenantAuthenticator())
    page = client.get(CASES, headers={"Authorization": "test-foreign-tenant"}).json()
    assert (page["items"], page["source_quarantine"], page["counts"]["quarantined"]) == ([], [], 0)
    assert len(quarantined(client, event)[0]) == 1


@pytest.mark.parametrize("change", [
    lambda e: without(e, "event_id"), lambda e: without(e, "event_version"), lambda e: without(e, "portfolio"),
    lambda e: {**e, "portfolio": without(e["portfolio"], "kind")}, lambda e: {**e, "event_id": e["event_id"].upper()},
    lambda e: {**e, "event_id": "not-a-uuid"}, lambda e: {**e, "event_version": 0}, lambda e: {**e, "decision_type": "hold"},
    lambda e: {**e, "extra": "未定義欄位"}, lambda e: {**e, "after": [{}] * 5_000},
], ids=["no_id", "no_version", "no_portfolio", "no_kind", "id_form", "bad_id", "bad_version", "bad_direction", "extra",
        "oversized"])
def test_an_unidentified_or_malformed_event_is_returned_and_not_kept(platform, change):
    client, world = platform
    with effects(world):
        problem(post_event(client, change(without(event_from(client, "model"), "rationale"))), 422, "DECISION_SCHEMA_INVALID")


def test_unverified_or_unanswered_content_is_not_kept(platform, monkeypatch):
    client, world = platform
    event = event_from(client, "model")
    incomplete = without(event, "rationale")
    with effects(world):
        problem(post_event(client, incomplete, signed=False), 401, "INTEGRATION_SIGNATURE_INVALID")
        # The digest is absent, belongs to other content, or cannot be computed at all.
        problem(post_event(client, without(incomplete, "payload_sha256"), rehash=False), 422, "DECISION_SCHEMA_INVALID")
        problem(post_event(client, incomplete, rehash=False), 422, "DECISION_SCHEMA_INVALID")
        problem(post_event(client, [incomplete], rehash=False), 422, "DECISION_SCHEMA_INVALID")
        with monkeypatch.context() as sender:
            sender.setattr("qa.test_ux_v4_decision.json", SimpleNamespace(dumps=lambda body, **_: json.dumps(body)))
            broken_text = {**event, "rationale": "\ud800", "evidence": []}
            problem(post_event(client, broken_text, rehash=False), 422, "DECISION_SCHEMA_INVALID")
        problem(post_event(client, {**event, "rationale": "  "}, rehash=False), 422, "DECISION_HASH_MISMATCH")
        with monkeypatch.context() as source:
            source.setattr(world.service("M05", "delivery_decisions").intake, "_evidence_exists", unanswered)
            problem(post_event(client, event), 503, "DECISION_SOURCE_QUERY_UNKNOWN")


def test_an_incomplete_resend_of_an_open_case_adds_no_receipt_before_intake(platform):
    client, world = platform
    event = event_from(client, "model")
    receive(client, world, event)
    with effects(world):
        problem(post_event(client, without(event, "rationale")), 422, "DECISION_SCHEMA_INVALID")


@pytest.mark.parametrize("kind", ["model", "member"])
def test_a_corrected_company_or_member_resolves_the_earlier_receipt(platform, kind):
    client, world = platform
    event = event_from(client, kind)
    open_before = quarantined(client, event)[1]
    refused = {**event, "portfolio": {**event["portfolio"], "owner_ref": str(uuid4())}}
    with effects(world, audits=1, intake_keys=1, quarantine=1):
        assert post_event(client, refused).status_code == (403 if kind == "model" else 409)
    (row,), count = quarantined(client, event)
    assert (row["system_classes"], row["correction_fields"], count) == (["entity_mismatch"], [], open_before + 1)
    with effects(world, cases=1, audits=1, events=1, intake_keys=1):
        assert post_event(client, event).status_code == 202
    (resolved,), count = quarantined(client, event)
    assert resolved["resolved_at"] and {**resolved, "resolved_at": None} == row and count == open_before


def test_one_corrected_event_resolves_every_receipt_of_that_event_only(platform):
    client, world = platform
    event, other = event_from(client, "model"), event_from(client, "model")
    company = {"portfolio": {**event["portfolio"], "owner_ref": "OTHER-COMPANY-SYN"}}
    open_before = quarantined(client, event)[1]
    for sent in (event, other):
        problem(post_event(client, {**sent, **company}), 403, "DECISION_SOURCE_SCOPE")
    problem(post_event(client, {**event, "rationale": " "}), 422, "DECISION_RATIONALE_REQUIRED")
    pending, count = quarantined(client, event)
    assert (len(pending), count) == (2, open_before + 3)
    with effects(world, cases=1, audits=1, events=1, intake_keys=1):
        assert post_event(client, event).status_code == 202
    resolved, count = quarantined(client, event)
    assert all(row["resolved_at"] for row in resolved) and count == open_before + 1
    assert [{**row, "resolved_at": None} for row in resolved] == pending
    assert quarantined(client, other)[0][0]["resolved_at"] is None


def test_a_receipt_names_what_still_blocks_the_same_content(platform, monkeypatch):
    client, world = platform
    event = {**event_from(client, "model"), "rationale": " "}
    intake = world.service("M05", "delivery_decisions").intake
    with monkeypatch.context() as source:
        source.delitem(intake._sources, (world.tenant_id, event["portfolio"]["portfolio_ref"]))
        problem(post_event(client, event), 403, "DECISION_SOURCE_SCOPE")
    (first,), count = quarantined(client, event)
    # The portfolio is listed now, so the same content is refused for its own gap instead.
    with effects(world, audits=1):
        problem(post_event(client, event), 422, "DECISION_RATIONALE_REQUIRED")
    (row,), after = quarantined(client, event)
    assert (row["reason_code"], row["correction_fields"], after) == ("DECISION_RATIONALE_REQUIRED", ["rationale"], count)
    assert row["received_at"] == first["received_at"]


def test_the_status_view_tells_missing_from_unknown_and_records_nothing(platform, monkeypatch):
    client, world = platform
    event = event_from(client, "model")
    case_id = receive(client, world, event)["decision_case_id"]
    asset_id = event["evidence"][0]["asset_id"]
    intake = world.service("M05", "delivery_decisions").intake
    assert status_of(client, case_id)["evidence"][0]["state"] == "available"
    with effects(world):
        with monkeypatch.context() as source:
            source.delitem(world.assets, asset_id)
            assert status_of(client, case_id)["evidence"][0] == {**event["evidence"][0], "state": "missing"}
        with monkeypatch.context() as source:
            source.setattr(intake, "_evidence_exists", unanswered)
            source.setattr(authority_of(world), "condition", unanswered)
            unknown = status_of(client, case_id)
        assert (unknown["evidence"][0]["state"], unknown["source"]["state"]) == ("unknown", "unknown")
        assert client.get(f"{CASES}/{case_id}/source-status", headers=identity("sales")).status_code == 403
        assert client.get(f"{CASES}/{case_id}/source-status").status_code == 401
    member = receive(client, world, event_from(client, "member"))["decision_case_id"]
    assert client.get(f"{CASES}/{member}/source-status", headers=identity("analyst-2")).status_code == 404


@pytest.mark.parametrize("ending", ["expired", "withdrawn"])
def test_a_source_notice_closes_open_work_once_without_anyone_opening_it(platform, ending):
    client, world = platform
    event = event_from(client, "model")
    case_id = receive(client, world, event)["decision_case_id"]
    notice = notify(world, event, ending)
    inbox = world.service("M05", "delivery_decisions")
    with effects(world, audits=1, events=1):
        assert inbox.apply_source_notices() == 1
    with effects(world):
        assert inbox.apply_source_notices() == 0
    closed = read(client, case_id).json()
    assert (closed["state"], closed["next_step"], closed["allowed_actions"]) == (f"source_{ending}", "closed", [])
    assert closed["source_block"]["source_time"] == wire_time(notice.source_time)


def test_a_source_that_does_not_answer_closes_nothing(platform, monkeypatch):
    client, world = platform
    case_id = receive(client, world, event_from(client, "model"))["decision_case_id"]
    monkeypatch.setattr(authority_of(world), "condition", unanswered)
    with effects(world):
        assert world.service("M05", "delivery_decisions").apply_source_notices() == 0
    assert read(client, case_id).json()["state"] == "received"


def test_a_withdrawn_source_stops_drafting_signing_and_publication(platform, monkeypatch):
    client, world = platform
    event = event_from(client, "model")
    accepted, assigned = handed_off(client, world, event)
    path = review_path(assigned)
    opened = workspace(client, path)
    with monkeypatch.context() as source:
        # "Cannot tell" stops the work as well, and says that it can be retried.
        source.setattr(authority_of(world), "condition", unanswered)
        with effects(world):
            unknown = upload(client, path, opened, "來源未回覆時的草稿")
        assert not unknown.is_success, unknown.text
    drafted = upload(client, path, opened, "來源有效時的草稿")
    assert drafted.status_code == 201, drafted.text

    current = workspace(client, path)
    assert current.json()["allowed_upload"]
    notify(world, event, "withdrawn")
    assert not workspace(client, path).json()["allowed_upload"]
    reports = len(world.modules["M07"].repository.snapshot().versions)
    late = upload(client, path, current, "撤銷後補寫的草稿", base=drafted.json()["versions"][0]["id"])
    assert late.status_code in {404, 409}, late.text
    assert len(world.modules["M07"].repository.snapshot().versions) == reports
    with pytest.raises(AssertionError):
        publish_decision(client, world, assigned.json(), SERVICE_CODE)
    assert world.modules["M08"].repository.snapshot().publications == {}
    impact = status_of(client, accepted["decision_case_id"])["impact"]
    assert (impact["state"], impact["signed_reports"], impact["unsigned_reports"]) == ("none", 0, 1)


def test_a_withdrawal_after_publication_names_what_customers_received(platform):
    client, world = platform
    seeder = Seeder(client, world)
    customer = onboard_customer(seeder, seed_configuration(seeder), "member-a", "合成會員甲", "+886900008720")
    event = event_from(client, "model")
    subscribe(world, seeder, customer, event["portfolio"]["portfolio_ref"])
    accepted, assigned = handed_off(client, world, event)
    formal = publish_decision(client, world, assigned.json(), SERVICE_CODE)
    (publication,) = world.modules["M08"].repository.snapshot().publications.values()
    notify(world, event, "withdrawn")
    world.service("M05", "delivery_decisions").apply_source_notices()

    status = status_of(client, accepted["decision_case_id"], "analyst")
    assert (status["source"]["state"], status["impact"]["state"]) == ("withdrawn", "affected")
    (sent,) = status["impact"]["publications"]
    assert (sent["publication_id"], sent["report_version_id"], sent["recipient_count"]) == (publication.id, formal["id"], 1)
    assert sent["event_sha256"] == assigned.json()["event"]["payload_sha256"]
    # The record of what was sent is for UC-08 to correct. Closing the case removes none of it.
    (kept,) = world.modules["M08"].repository.snapshot().publications.values()
    assert (kept.id, kept.recipient_count, kept.published_at) == (publication.id, 1, publication.published_at)


def test_a_declined_case_has_a_clear_end_and_only_a_new_event_starts_again(platform):
    client, world = platform
    event = event_from(client, "model")
    record = read(client, receive(client, world, event)["decision_case_id"])
    # Nobody ends work they have not taken, and a colleague cannot end it either.
    refuse(client, world, record, "decline", 409, "DECISION_ACTION_UNAVAILABLE")
    taken = commit(client, world, record, "take")
    refuse(client, world, taken, "decline", 403, "DECISION_CASE_OWNER_REQUIRED", "analyst-2")
    refuse(client, world, taken, "decline", 403, "DECISION_ACCESS_DENIED", "sales")
    closed = commit(client, world, taken, "decline", key="c-decline", reason="時點已不適用（合成）")
    detail = closed.json()
    assert (detail["state"], detail["next_step"], detail["allowed_actions"]) == ("declined", "closed", [])
    assert (detail["timeline"][-1]["reason"], detail["timeline"][-1]["next_role"]) == ("時點已不適用（合成）", None)
    for name in ("take", "reopen", "supplement"):
        refuse(client, world, closed, name, 409, "DECISION_SOURCE_CLOSED", SUPERVISOR)
    with effects(world, intake_keys=1):
        assert post_event(client, event).json()["status"] == "duplicate"
    assert read(client, detail["id"]).json() == detail
    replay(client, world, taken, "decline", "c-decline", closed, reason="時點已不適用（合成）")


# ---- UC-05-D: the same instrument is not enough ---------------------------------


def test_a_usable_report_shows_what_it_supports_and_the_link_keeps_it(platform):
    client, world = platform
    shared_report(client, world)
    opened = opened_for(client, world, "model", "analyst")
    (candidate,) = opened.json()["formal_research"]
    support = candidate["support"]
    assert support["direction"] == "long" and opened.json()["event"]["decision_type"] in support["supported_decision_types"]
    assert support["assumptions"] and support["risks"]
    assert datetime.fromisoformat(support["as_of"]) < utc_now() < datetime.fromisoformat(support["valid_until"])
    linked = commit(client, world, opened, "link_research", handoff=True, report_version_id=candidate["report_version_id"])
    assert linked.json()["linked_research"] == candidate


@pytest.mark.parametrize("unfit,reason", [
    ({"direction": "short"}, "方向與本次決策相反"),
    ({"assumption_valid_until_offset": timedelta(minutes=-5)}, "重要假設已過期或失效"),
], ids=["opposite_direction", "expired_assumption"])
def test_an_excluded_report_is_listed_with_its_reason(platform, unfit, reason):
    client, world = platform
    old = shared_report(client, world, **unfit)
    opened = opened_for(client, world, "model", "analyst")
    assert opened.json()["formal_research"] == []
    (row,) = status_of(client, opened.json()["id"], "analyst")["excluded_research"]
    assert (row["report_version_id"], row["reasons"]) == (old["report_version_id"], [reason])
    refused = action(client, opened, "link_research", report_version_id=old["report_version_id"])
    problem(refused, 409, "DECISION_RESEARCH_UNAVAILABLE")
    assert reason in refused.json()["detail"]
