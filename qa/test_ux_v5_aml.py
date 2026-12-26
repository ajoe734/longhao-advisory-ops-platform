"""UX5-AML: UC-17 through the real HTTP routes, S17.1 to S17.3 server side.

Covers what this card added on top of the merged UX5-AML-DEV work. The difference table in
tests/modules/aml_cft/ux5-aml-acceptance.md maps every step to these and the earlier tests.
All data, providers and filing channels are synthetic.
"""
from datetime import timedelta
import json
from pathlib import Path
from uuid import uuid4

from jsonschema import Draft202012Validator, FormatChecker
import pytest

from longhao_platform.event_ordering import requires_contiguous_sequence
from longhao_platform.synthetic_seed import iso, onboard_customer
from modules.aml_cft.domain import ActorContext, ForbiddenError, utc_now
from qa.test_ux_v4_aml import (  # noqa: F401
    auth, case_action, check_status, decision, response_validator, scenario, validate_response,
)
from tests.modules.aml_cft.test_ux5_subflow_behavior import (
    BUSINESS_ROLES, cases_for, clearance_events, clearances, denied_payment_case, read_case, refer, report, restricted,
    screen, state_of,
)
from workers.tasks.aml_cft import tasks

ROOT = Path(__file__).resolve().parents[1]
CONDITIONS = ["合成條件：付款關係經核實", "合成條件：資金來源有原件"]


def act(s, case_id, action, *, etag=None, expect=(200,), key=None, **fields):
    return s.call("aml-officer", "POST", f"/aml/cases/{case_id}/actions", {
        "action": action, "reason_code": f"synthetic_{action}",
        "restricted_note_asset_id": fields.pop("note", None) or restricted(s, f"合成筆記 {action}"), **fields,
    }, etag=etag or read_case(s, case_id).etag, expect=expect, headers={"Idempotency-Key": key} if key else None)


def decide(s, case_id, outcome, *, expect=(200,), **fields):
    return s.call("aml-supervisor", "POST", f"/aml/cases/{case_id}/decision", {
        "decision": outcome, "risk_level": "standard", "reason_code": f"synthetic_{outcome}",
        "restricted_evidence_ids": [restricted(s, f"合成核決依據 {outcome}")], **fields,
    }, etag=read_case(s, case_id).etag, expect=expect)


def screenings(s, application_id=None, persona="aml-officer"):
    query = f"?application_id={application_id}" if application_id else ""
    return s.call(persona, "GET", f"/aml/screenings{query}").body["items"]


def filings(s, view=None):
    return s.call("aml-officer", "GET", f"/aml/filings{f'?view={view}' if view else ''}").body["items"]


def no_filing(s, case_id, *, persona="aml-supervisor", etag=None, expect=(200,), key=None, reason="合成理由：改採關係限制"):
    current = read_case(s, case_id)
    return s.call(persona, "POST", f"/aml/cases/{case_id}/filing", {
        "action": "no_filing", "reason": reason, "restricted_evidence_ids": current.body["restricted_evidence_ids"][:1],
    }, etag=etag or current.etag, expect=expect, headers={"Idempotency-Key": key} if key else None)


def close(s, case_id, due):
    no_filing(s, case_id)
    return act(s, case_id, "close_case", due_at=iso(due)).body


def restricted_case(s, config, member="member-a", name="合成付款甲", phone="+886900000101"):
    entry = onboard_customer(s, config, member, name, phone)
    refer(s, entry["payment_id"])
    return entry, cases_for(s, entry["payment_id"])[0]["id"]


# ---- UC-17-A / S17.1 ----------------------------------------------------------


@pytest.mark.parametrize("failure", ["timeout", "error"])
def test_s17_1_unfinished_check_is_found_then_rechecked_without_touching_it(scenario, response_validator, failure):
    s, config = scenario
    entry = onboard_customer(s, config, "member-a", "合成中斷甲", "+886900000101")
    application = entry["application_id"]
    assert screenings(s) == []  # A clean check is nobody's work item ...
    kept, = screenings(s, application)  # ... but stays in the restricted history.
    assert kept["state"] == "clear" and kept["list_version"] and kept["allowed_actions"] == []

    provider = s.service("M04", "screening")
    provider.failure_mode = "timeout" if failure == "timeout" else None
    failed = screen(s, entry, policy="policy-v2")["id"]
    provider.failure_mode = None
    if failure == "error":
        report(s, failed, "error", list_version="list-v18")
    page = s.call("aml-supervisor", "GET", "/aml/screenings").body
    validate_response(response_validator, "AmlScreeningList", page)
    row, = page["items"]
    assert (row["id"], row["state"], row["manual_required"], row["reason_code"]) == (failed, "error", True, "periodic_review")
    assert row["dispatch_error_code"] == ("screening_provider_timeout" if failure == "timeout" else None)
    assert row["allowed_actions"] == []  # The supervisor reads; only an officer starts a check.
    original, = screenings(s)
    assert original["allowed_actions"] == ["start_aml_screening"]
    assert check_status(s, "sales", application) == "pending"
    assert cases_for(s, application) == []

    # The recheck is a new check from the same submission, under the policy version valid now.
    again = s.call("aml-officer", "POST", "/aml/screenings", {
        "application_id": application, "customer_id": original["customer_id"],
        "kyc_submission_id": original["kyc_submission_id"], "scope": original["scope"],
        "restricted_identity_asset_id": original["restricted_identity_asset_id"],
        "screening_policy_version": "policy-v3", "reason_code": "provider_recovered",
    }, expect=(202,)).body["id"]
    waiting, = screenings(s)
    assert (waiting["id"], waiting["state"]) == (again, "pending")
    report(s, again, "clear", list_version="list-v19")
    assert screenings(s) == [] and check_status(s, "sales", application) == "approved"
    history = screenings(s, application)
    assert [item["id"] for item in history] == [again, failed, kept["id"]]
    assert history[1] == {**original, "allowed_actions": []} and history[2] == kept
    assert not s.world.failures


def test_s17_1_views_name_the_trigger_and_put_customer_data_beside_the_match(scenario, response_validator):
    s, config = scenario
    paid, payment_case = restricted_case(s, config)
    entry = onboard_customer(s, config, "member-b", "合成命中乙", "+886900000102", stop_after="screening")
    identity = restricted(s, "合成客戶核實資料：姓名甲、出生年 1980")
    report(s, entry["screening_id"], "clear", list_version="list-v17")
    checked = screen(s, entry, policy="policy-v2", identity=identity)["id"]
    _status, hit = report(s, checked, "possible_match", list_version="list-v18")
    match_case = cases_for(s, entry["application_id"])[0]["id"]

    def view(name, persona="aml-officer"):
        return [row["id"] for row in s.call(persona, "GET", f"/aml/cases?view={name}").body["items"]]

    assert view("new_match") == [match_case] and view("payment_exception") == [payment_case]
    assert view("data_conflict") == view("review_due") == view("awaiting_supervisor") == []
    act(s, match_case, "escalate", recommendation="exclude_match")
    assert view("awaiting_supervisor", "aml-supervisor") == [match_case]
    s.call("aml-officer", "GET", "/aml/cases?view=everything", expect=(422,))

    detail = read_case(s, match_case).body
    validate_response(response_validator, "AmlCase", detail)
    row, = detail["screenings"]
    assert (row["identity_asset_id"], row["identity_preview"]) == (identity, "合成客戶核實資料：姓名甲、出生年 1980")
    assert (row["result_asset_id"], row["result_preview"]) == (hit.asset_id, hit.content)
    assert (row["trigger"], row["list_version"], row["policy_version"]) == ("periodic_review", "list-v18", "policy-v2")
    assert detail["triggers"] == ["new_match"] and detail["actions"][-1]["recommendation"] == "exclude_match"
    assert detail["state"] == "escalated"  # A recommendation is not a decision.
    assert check_status(s, "sales", entry["application_id"]) == "pending"
    assert paid["application_id"] != entry["application_id"]


def test_restricted_lists_are_closed_to_everyone_else(scenario):
    s, config = scenario
    entry, case_id = restricted_case(s, config)
    provider = s.service("M04", "screening")
    provider.failure_mode = "timeout"
    failed = screen(s, entry, policy="policy-v2")["id"]
    provider.failure_mode = None
    note = restricted(s, "合成申報附件")
    draft = act(s, case_id, "record_investigation", note=note)
    s.call("aml-officer", "POST", f"/aml/cases/{case_id}/filing", {
        "action": "draft", "content": "合成申報全文", "restricted_evidence_ids": [note]}, etag=draft.etag)
    paths = ("/aml/screenings", f"/aml/screenings?application_id={entry['application_id']}", "/aml/filings",
             "/aml/filings?view=awaiting_decision", "/aml/cases?view=payment_exception")
    for persona in (*BUSINESS_ROLES, "worker"):
        for path in paths:
            denied = s.call(persona, "GET", path, expect=(403,)).body
            assert denied["code"] == "forbidden"
            assert not [x for x in (failed, case_id, note, "合成申報全文") if x in str(denied)]
    other = auth("aml-supervisor", other_tenant=True)
    for path in paths:
        assert s.client.get(f"/api/v1{path}", headers=other).json()["items"] == []
    refused = [row for row in state_of(s).audit_events if row.result == "rejected"]
    assert {"m04.list_aml_screenings", "m04.list_aml_filings", "m04.list_aml_cases"} <= {row.action for row in refused}

    # A time-boxed audit grant opens one case. It never adds filing progress or the original decision.
    service = s.service("M04", "service")
    auditor = ActorContext(s.world.tenant_id, str(uuid4()), frozenset({"internal_auditor"}))
    supervisor = ActorContext(s.world.tenant_id, s.actor("aml-supervisor"), frozenset({"aml_supervisor"}))
    service.grant_case_read(supervisor, case_id, auditor.actor_id, reason_code="synthetic", expires_at=utc_now() + timedelta(hours=1))
    granted = service.get_aml_case(auditor, case_id).data
    assert not {"original_decision", "neutral_status"} & set(granted) and granted["available_case_actions"] == []
    assert "合成申報全文" not in str(granted)
    assert "filing" not in str(service.list_aml_cases(auditor).data["items"])


# ---- UC-17-B / S17.2 ----------------------------------------------------------


def test_s17_2_request_restrict_and_leave_other_services_alone(scenario, response_validator):
    s, config = scenario
    entry, case_id = restricted_case(s, config)
    other = onboard_customer(s, config, "member-b", "合成無關乙", "+886900000102")
    due = iso(s.now + timedelta(days=3))
    requested = act(s, case_id, "request_edd", requested_items=["payer_relationship", "source_of_funds"], due_at=due)
    assert requested.body["state"] == "under_review" and requested.body["next_review_due_at"][:19] == due[:19]
    event, = [row for row in s.world.events if row["event_type"] == "application.information_requested"]
    assert (event["aggregate_type"], event["aggregate_id"]) == ("information_request", event["payload"]["information_request_id"])
    assert event["payload"] == {
        "information_request_id": read_case(s, case_id).body["actions"][-1]["id"],
        "clearance_id": clearances(s, entry["application_id"])[-1].id, "application_id": entry["application_id"],
        "requested_items": ["payer_relationship", "source_of_funds"], "due_at": requested.body["next_review_due_at"],
    }
    assert event["classification"] == "customer_confidential" and case_id not in str(event)
    schema = json.loads((ROOT / "events/schemas/application.information_requested.v1.schema.json").read_text())
    Draft202012Validator(schema, format_checker=FormatChecker()).validate(event)

    act(s, case_id, "escalate", recommendation="restrict", restriction_scope=["payment_refund"])
    returned = decide(s, case_id, "request_information", requested_items=["source_of_funds"])
    assert returned.body["decision"] == "pending"
    act(s, case_id, "escalate", recommendation="restrict", restriction_scope=["payment_refund"])
    decide(s, case_id, "deny", restriction_scope=["payment_refund"], release_conditions=CONDITIONS)

    detail = s.call("aml-officer", "GET", f"/aml/cases/{case_id}").body
    validate_response(response_validator, "AmlCase", detail)
    assert [(row["action"], row["recommendation"], row["requested_items"], row["restriction_scope"]) for row in detail["actions"]] == [
        ("request_edd", None, ["payer_relationship", "source_of_funds"], []),
        ("escalate", "restrict", [], ["payment_refund"]),
        ("decision_request_information", None, ["source_of_funds"], []),
        ("escalate", "restrict", [], ["payment_refund"]),
        ("decision_deny", None, [], ["payment_refund"]),
    ]
    assert detail["actions"][-1]["release_conditions"] == CONDITIONS
    assert detail["neutral_status"]["decision"] == "denied"
    assert detail["available_case_actions"] == ["open_related_review", "close_case"]
    # The supervisor's return goes back to the officer. Only the officer's request is a customer event.
    assert len([row for row in s.world.events if row["event_type"] == "application.information_requested"]) == 1
    for persona in ("sales", "service-agent", "finance-operator"):
        body = s.call(persona, "GET", f"/aml/check-statuses?application_id={entry['application_id']}").body
        assert body["items"] == [{"application_id": entry["application_id"], "status": "denied"}]
        assert not [text for text in ("payment_refund", *CONDITIONS, "source_of_funds") if text in str(body)]
    assert check_status(s, "sales", other["application_id"]) == "approved"
    assert not s.world.failures


def test_s17_2_requests_never_take_a_number_from_the_clearance_stream(scenario):
    s, config = scenario
    entry, original_id = restricted_case(s, config)
    act(s, original_id, "request_edd", requested_items=["source_of_funds"])
    decide(s, original_id, "deny")
    review_id = act(s, original_id, "open_related_review").body["id"]
    # Under a standing denial both requests point at the same clearance.
    for item in ("payer_relationship", "source_of_funds"):
        act(s, review_id, "request_information", requested_items=[item])

    rows = [row for row in s.world.events if row["producer"] == "M04"]
    requests = [row for row in rows if row["event_type"] == "application.information_requested"]
    assert len({row["aggregate_id"] for row in requests}) == 3
    assert [(row["aggregate_version"], row["sequence_no"]) for row in requests] == [(1, 1)] * 3
    assert requests[1]["payload"]["clearance_id"] == requests[2]["payload"]["clearance_id"]
    # M01 and M02 can only notice a lost decision while they receive every event of this stream.
    assert all(requires_contiguous_sequence(consumer, "M04", "business_clearance") for consumer in ("M01", "M02"))
    assert {row["event_type"] for row in rows if row["aggregate_type"] == "business_clearance"} == {"business_clearance.changed"}
    decide(s, review_id, "approve")
    assert check_status(s, "sales", entry["application_id"]) == "approved" and not s.world.failures


def test_s17_2_customer_supplement_reaches_the_case_without_being_adopted(scenario, response_validator):
    s, config = scenario
    entry, case_id = restricted_case(s, config)
    application = entry["application_id"]
    act(s, case_id, "request_edd", requested_items=["source_of_funds"], due_at=iso(s.now + timedelta(days=3)))
    requested = read_case(s, case_id)
    filed = state_of(s).declarations[(s.world.tenant_id, state_of(s).declaration_by_application[(s.world.tenant_id, application)])]
    supplement = restricted(s, "合成客戶補件：資金來源說明")
    s.call("member-a", "POST", f"/applications/{application}/aml-declarations", {
        "form_version": filed.form_version, "declaration_consent_id": filed.declaration_consent_id,
        "restricted_answer_asset_id": filed.restricted_answer_asset_id, "restricted_document_ids": [supplement],
        "customer_signature_id": filed.customer_signature_id,
    }, etag=f'"{filed.version}"')

    current = read_case(s, case_id)
    validate_response(response_validator, "AmlCase", current.body)
    submission = current.body["customer_submission"]
    assert (submission["version"], submission["state"]) == (filed.version + 1, "received")
    assert submission["received_at"] > requested.body["actions"][-1]["occurred_at"]
    assert submission["documents"][-1] == {"asset_id": supplement, "text": "合成客戶補件：資金來源說明"}
    # Arriving is not adopting: an officer still has to cite it, and nothing was decided.
    assert current.etag == requested.etag and supplement not in current.body["restricted_evidence_ids"]
    assert check_status(s, "sales", application) == "pending"
    act(s, case_id, "record_investigation", note=supplement)
    assert supplement in read_case(s, case_id).body["restricted_evidence_ids"]
    for persona in ("sales", "service-agent", "finance-operator"):
        s.call(persona, "GET", f"/aml/cases/{case_id}", expect=(403,))


@pytest.mark.parametrize(("command", "body", "field"), [
    ("action", {"action": "record_investigation", "requested_items": ["source_of_funds"]}, "requested_items"),
    ("action", {"action": "request_edd", "requested_items": ["suspicious_transaction"]}, "requested_items"),
    ("action", {"action": "request_edd", "requested_items": ["source_of_funds", "source_of_funds"]}, "requested_items"),
    ("action", {"action": "request_edd", "recommendation": "restrict"}, "recommendation"),
    ("action", {"action": "escalate", "recommendation": ["restrict"]}, "recommendation"),
    ("action", {"action": "escalate", "recommendation": "maintain", "restriction_scope": ["payment_refund"]}, "restriction_scope"),
    ("action", {"action": "close_case"}, "due_at"),
    ("action", {"action": "close_case", "due_at": "2020-01-01T00:00:00Z"}, "due_at"),
    ("decision", {"decision": "deny", "restriction_scope": ["every_service"]}, "restriction_scope"),
    ("decision", {"decision": "deny", "release_conditions": [" "]}, "release_conditions"),
    ("decision", {"decision": "approve", "release_conditions": CONDITIONS}, "restriction_scope"),
    ("decision", {"decision": "approve", "requested_items": ["source_of_funds"]}, "requested_items"),
])
def test_s17_2_fields_that_do_not_belong_are_refused(scenario, command, body, field):
    s, config = scenario
    _entry, case_id = restricted_case(s, config)
    before = state_of(s)
    if command == "action":
        refused = act(s, case_id, body["action"], expect=(422,), **{k: v for k, v in body.items() if k != "action"})
    else:
        refused = decide(s, case_id, body["decision"], expect=(422,), **{k: v for k, v in body.items() if k != "decision"})
    assert refused.body["field_errors"][0]["field"] == field
    after = state_of(s)
    assert (after.cases, after.case_actions, after.clearances) == (before.cases, before.case_actions, before.clearances)


# ---- UC-17-D / S17.1, S17.2 -----------------------------------------------------


def test_d_linked_review_carries_the_original_restriction_until_a_new_decision(scenario, response_validator):
    s, config = scenario
    entry, original_id = restricted_case(s, config)
    act(s, original_id, "escalate", recommendation="restrict", restriction_scope=["payment_refund", "new_relationship"])
    decide(s, original_id, "deny", restriction_scope=["payment_refund", "new_relationship"], release_conditions=CONDITIONS)
    application = entry["application_id"]
    original, history, published = read_case(s, original_id), clearances(s, application), len(clearance_events(s, application))

    note, key = restricted(s, "合成新證據"), f"review:{uuid4()}"
    opened = act(s, original_id, "open_related_review", note=note, key=key)
    review_id = opened.body["id"]
    assert review_id != original_id and opened.body["state"] == "open" and opened.body["version"] == 1
    replay = s.client.post(f"/api/v1/aml/cases/{original_id}/actions", headers={
        **auth("aml-officer"), "If-Match": original.etag, "Idempotency-Key": key,
    }, json={"action": "open_related_review", "reason_code": "synthetic_open_related_review", "restricted_note_asset_id": note})
    assert replay.headers["Idempotency-Replayed"] == "true" and replay.json() == opened.body
    assert act(s, original_id, "open_related_review", expect=(409,)).body["code"] == "review_already_open"
    assert act(s, review_id, "open_related_review", expect=(409,)).body["code"] == "case_not_decided"
    after = read_case(s, original_id)
    assert after.body == original.body and after.etag == original.etag

    detail = read_case(s, review_id).body
    validate_response(response_validator, "AmlCase", detail)
    assert detail["triggers"] == ["related_review"]
    assert detail["original_decision"] == {
        "case_id": original_id, "decision": "deny", "reason_code": "synthetic_deny",
        "decided_at": original.body["actions"][-1]["occurred_at"],
        "restriction_scope": ["payment_refund", "new_relationship"], "release_conditions": CONDITIONS,
    }

    # Missing evidence sends the case back. It neither lifts nor weakens the standing restriction.
    act(s, review_id, "request_information", requested_items=["source_of_funds"])
    act(s, review_id, "escalate", recommendation="unable_to_complete")
    assert decide(s, review_id, "request_information", requested_items=["source_of_funds"]).body["decision"] == "denied"
    assert clearances(s, application) == history and len(clearance_events(s, application)) == published
    assert s.service("M02", "gates").clearance_port().current(s.world.tenant_id, application).decision == "denied"
    request = [row for row in s.world.events if row["event_type"] == "application.information_requested"][-1]
    assert request["payload"]["clearance_id"] == history[-1].id
    s.call("aml-officer", "POST", f"/aml/cases/{review_id}/decision", {
        "decision": "approve", "risk_level": "low", "reason_code": "renewal_value", "restricted_evidence_ids": [note],
    }, etag=read_case(s, review_id).etag, expect=(403,))

    released = decide(s, review_id, "approve")
    assert released.body["decision"] == "approved" and check_status(s, "sales", application) == "approved"
    assert clearances(s, application)[:len(history)] == history and len(clearances(s, application)) == len(history) + 1
    assert read_case(s, original_id).body == {**original.body, "neutral_status": read_case(s, review_id).body["neutral_status"]}
    assert not s.world.failures


def test_d_maker_of_a_linked_review_cannot_decide_it(scenario):
    s, config = scenario
    _entry, original_id = denied_payment_case(s, config)
    review_id = act(s, original_id, "open_related_review").body["id"]
    officer = ActorContext(s.world.tenant_id, s.actor("aml-officer"), frozenset({"aml_officer", "aml_supervisor"}))
    review = state_of(s).cases[(s.world.tenant_id, review_id)]
    assert "decide_aml_case" not in s.service("M04", "service")._case_actions(review, officer)


def test_d_e02_detail_separates_the_decision_from_its_delivery(scenario):
    s, config = scenario
    _entry, case_id = denied_payment_case(s, config)
    repository = s.world.modules["M04"].repository
    bus = tasks.LocalEventBus()
    bus.failure_mode = "timeout"
    publisher = tasks.OutboxPublisher(repository, bus, max_attempts=1)

    def delivery():
        status = read_case(s, case_id).body["neutral_status"]
        assert status["decision"] == "denied"
        return status["delivery"]

    assert delivery() == "pending"
    publisher.run_once("synthetic", tenant_id=s.world.tenant_id)
    assert delivery() == "failed"
    bus.failure_mode = None
    for row in publisher.dead_letters(s.world.tenant_id):
        publisher.redrive(s.world.tenant_id, row.event_id, operator_id=s.actor("aml-supervisor"), reason_code="synthetic")
    publisher.run_once("synthetic", tenant_id=s.world.tenant_id)
    assert delivery() == "published"


# ---- UC-17-C / S17.3 and closing ------------------------------------------------


@pytest.mark.parametrize("outcome", ["approve", "deny"])
def test_s17_3_lost_receipt_blocks_closing_and_the_due_date_opens_a_review(scenario, response_validator, monkeypatch, outcome):
    s, config = scenario
    entry, case_id = restricted_case(s, config)
    application, path = entry["application_id"], f"/aml/cases/{case_id}/filing"
    proof = restricted(s, "合成申報附件")
    noted = act(s, case_id, "record_investigation", note=proof)
    draft = s.call("aml-officer", "POST", path, {
        "action": "draft", "content": "合成申報全文", "restricted_evidence_ids": [proof]}, etag=noted.etag)
    validate_response(response_validator, "AmlFilingSummary", draft.body)
    assert [row["case_id"] for row in filings(s, "awaiting_decision")] == [case_id]
    ready = s.call("aml-supervisor", "POST", path, {
        "action": "approve", "revision": 1, "document_sha256": draft.body["document_sha256"], "reason": "合成核准"}, etag=draft.etag)
    assert filings(s, "awaiting_decision") == [] and [row["state"] for row in filings(s, "awaiting_submission")] == ["approved"]

    channel, submit = s.service("M04", "filing_provider"), {
        "action": "submit", "revision": 1, "approval_sha256": ready.body["approval_sha256"]}
    channel.failure_mode = "lost_response"
    headers = {**auth("aml-officer"), "If-Match": ready.etag, "Idempotency-Key": f"filing:{uuid4()}"}
    sent = s.client.post(f"/api/v1{path}", json=submit, headers=headers)
    assert sent.status_code == 202 and sent.json()["state"] == "pending"
    assert [row["state"] for row in filings(s, "awaiting_receipt")] == ["pending"]
    decide(s, case_id, outcome)
    due = s.now + timedelta(days=30)
    assert act(s, case_id, "close_case", due_at=iso(due), expect=(409,)).body["code"] == "filing_unresolved"

    channel.failure_mode = None
    found = s.client.post(f"/api/v1{path}", json=submit, headers=headers)
    assert found.status_code == 200 and found.json()["state"] == "accepted" and len(channel.submissions) == 1
    page = s.call("aml-supervisor", "GET", "/aml/filings?view=monitoring").body
    validate_response(response_validator, "AmlFilingWorkList", page)
    assert [row["case_id"] for row in page["items"]] == [case_id]
    validate_response(response_validator, "AmlFilingHistory", s.call("aml-officer", "GET", path).body)

    status, history = check_status(s, "sales", application), clearances(s, application)
    closed = act(s, case_id, "close_case", due_at=iso(due))
    assert closed.body["state"] == "closed" and closed.body["next_review_due_at"]
    assert act(s, case_id, "close_case", due_at=iso(due), expect=(409,)).body["code"] == "case_already_resolved"
    assert clearances(s, application) == history and check_status(s, "sales", application) == status
    assert s.call("aml-officer", "GET", path).body["revisions"][0]["state"] == "accepted"

    # A closed case still blocks after a denial, and never after its own release.
    report(s, screen(s, entry, policy="policy-v3")["id"], "clear", list_version="list-v19")
    assert check_status(s, "sales", application) == status

    s.world.tick()
    assert len(state_of(s).cases) == 1  # Not due yet.
    monkeypatch.setattr(tasks, "utc_now", lambda: due + timedelta(hours=1))
    s.world.tick()
    s.world.tick()
    # The review opens in the synthetic future, so the live work list does not show it yet.
    review_id, = [ref for _tenant, ref in state_of(s).cases if ref != case_id]
    detail = read_case(s, review_id).body
    assert detail["triggers"] == ["related_review"] and detail["original_decision"]["case_id"] == case_id
    assert detail["actions"][0]["reason_code"] == "scheduled_review"
    assert detail["allowed_actions"] == ["decide_aml_case"]  # The scheduler is not the maker of the investigation.
    assert check_status(s, "sales", application) == status
    assert not s.world.failures


def test_s17_3_undecided_case_cannot_be_closed(scenario):
    s, config = scenario
    _entry, case_id = restricted_case(s, config)
    refused = act(s, case_id, "close_case", due_at=iso(s.now + timedelta(days=30)), expect=(409,))
    assert refused.body["code"] == "case_not_decided"
    s.call("aml-supervisor", "POST", f"/aml/cases/{case_id}/actions", {
        "action": "close_case", "reason_code": "synthetic", "due_at": iso(s.now + timedelta(days=30)),
        "restricted_note_asset_id": restricted(s, "合成結案"),
    }, etag=read_case(s, case_id).etag, expect=(403,))


@pytest.mark.parametrize("later", ["not_closed", "closed_with_a_later_date", "decided_after_the_date"])
def test_d_a_later_decision_replaces_the_earlier_review_date(scenario, monkeypatch, later):
    """The finding: the first case's date reopened a restriction that a supervisor had already released."""
    s, config = scenario
    entry, first = restricted_case(s, config)
    application = entry["application_id"]
    decide(s, first, "deny", restriction_scope=["payment_refund"], release_conditions=CONDITIONS)
    due, next_due = s.now + timedelta(days=30), s.now + timedelta(days=180)
    close(s, first, due)

    def cases():
        return {ref for _tenant, ref in state_of(s).cases}

    def review_due(at):
        return [row["id"] for row in s.call("aml-officer", "GET", f"/aml/cases?view=review_due&as_of={iso(at)}").body["items"]]

    def tick(at):
        monkeypatch.setattr(tasks, "utc_now", lambda: at)
        s.world.tick()

    passed = due + timedelta(hours=1)
    assert review_due(due - timedelta(days=1)) == [] and review_due(passed) == [first]  # Nothing later yet: still due.
    second = act(s, first, "open_related_review").body["id"]
    assert review_due(passed) == []
    if later == "decided_after_the_date":
        tick(passed)
        assert cases() == {first, second}
        monkeypatch.setattr(s.service("M04", "service"), "_clock", lambda: passed)
    decide(s, second, "approve")
    assert (clearances(s, application)[-1].decided_at > due) == (later == "decided_after_the_date")
    if later == "closed_with_a_later_date":
        close(s, second, next_due)
    history = clearances(s, application)
    for _ in range(2):
        tick(passed)
    assert cases() == {first, second} and review_due(passed) == []
    assert clearances(s, application) == history and check_status(s, "sales", application) == "approved"

    if later != "closed_with_a_later_date":
        close(s, second, next_due)
    assert review_due(next_due + timedelta(hours=1)) == [second]
    for _ in range(2):
        tick(next_due + timedelta(hours=1))
    third, = cases() - {first, second}
    assert read_case(s, third).body["original_decision"]["case_id"] == second
    assert not s.world.failures


# ---- UC-17-C steps 2 and 4: closing needs a filing judgement ----------------------


@pytest.mark.parametrize("outcome", ["approve", "deny"])
def test_s17_3_closing_needs_a_supervisor_decision_not_to_file(scenario, response_validator, outcome):
    s, config = scenario
    entry, case_id = restricted_case(s, config)
    application, path, due = entry["application_id"], f"/aml/cases/{case_id}/filing", iso(s.now + timedelta(days=30))
    note = restricted(s, "合成調查筆記")
    act(s, case_id, "record_investigation", note=note)
    assert no_filing(s, case_id, expect=(409,)).body["code"] == "case_not_decided"
    assert filings(s) == []
    decide(s, case_id, outcome)
    waiting, = filings(s, "awaiting_decision")
    assert (waiting["case_id"], waiting["revision"], waiting["state"]) == (case_id, None, "undecided")

    before = state_of(s)
    assert act(s, case_id, "close_case", due_at=due, expect=(409,)).body["code"] == "filing_undecided"
    no_filing(s, case_id, persona="aml-officer", expect=(403,))
    for persona in (*BUSINESS_ROLES, "worker"):
        no_filing(s, case_id, persona=persona, expect=(403,))
    after = state_of(s)
    assert (after.cases, after.case_actions, after.clearances) == (before.cases, before.case_actions, before.clearances)

    etag, key, status = read_case(s, case_id).etag, f"no-filing:{uuid4()}", check_status(s, "sales", application)
    shown = read_case(s, case_id).body
    published = len(clearance_events(s, application))
    decided = no_filing(s, case_id, etag=etag, key=key)
    validate_response(response_validator, "AmlFilingResult", decided.body)
    assert (decided.body["state"], decided.body["revision"], decided.body["reviewer_id"], decided.body["reason"]) == (
        "no_filing", None, s.actor("aml-supervisor"), "合成理由：改採關係限制")
    assert decided.etag == f'"{shown["version"] + 1}"'
    replay = no_filing(s, case_id, etag=etag, key=key)
    assert replay.body == decided.body
    assert no_filing(s, case_id, expect=(409,)).body["code"] == "filing_already_settled"
    history = s.call("aml-officer", "GET", path).body
    validate_response(response_validator, "AmlFilingHistory", history)
    assert (history["revisions"], history["no_filing_decisions"]) == ([], [decided.body])
    page = s.call("aml-supervisor", "GET", "/aml/filings?view=monitoring").body
    validate_response(response_validator, "AmlFilingWorkList", page)
    assert [row["state"] for row in page["items"]] == ["no_filing"] and filings(s, "awaiting_decision") == []

    # Only the restricted filing read carries it: not the case view, an audit grant, an event or a business role.
    current = read_case(s, case_id).body
    assert current["actions"] == shown["actions"]
    service, auditor = s.service("M04", "service"), ActorContext(s.world.tenant_id, str(uuid4()), frozenset({"internal_auditor"}))
    service.grant_case_read(ActorContext(s.world.tenant_id, s.actor("aml-supervisor"), frozenset({"aml_supervisor"})), case_id,
                            auditor.actor_id, reason_code="synthetic", expires_at=utc_now() + timedelta(hours=1))
    secrets = ("no_filing", "不申報", decided.body["reason"])
    for seen in (service.get_aml_case(auditor, case_id).data, s.world.events):
        assert not [text for text in secrets if text in str(seen)]
    for persona in (*BUSINESS_ROLES, "worker"):
        denied = s.call(persona, "GET", path, expect=(403,)).body
        assert not [text for text in secrets if text in str(denied)]
    assert check_status(s, "sales", application) == status and len(clearance_events(s, application)) == published

    assert act(s, case_id, "close_case", due_at=due).body["state"] == "closed"
    assert filings(s) == []
    assert s.call("aml-officer", "GET", path).body["no_filing_decisions"] == [decided.body]
    assert not s.world.failures


def test_s17_3_a_new_draft_reopens_the_judgement_and_a_handler_cannot_make_it(scenario):
    s, config = scenario
    _entry, case_id = restricted_case(s, config)
    path, due = f"/aml/cases/{case_id}/filing", iso(s.now + timedelta(days=30))
    proof = restricted(s, "合成申報附件")
    act(s, case_id, "record_investigation", note=proof)
    decide(s, case_id, "deny")

    def draft(content):
        return s.call("aml-officer", "POST", path, {"action": "draft", "content": content, "restricted_evidence_ids": [proof]},
                      etag=read_case(s, case_id).etag)

    first = no_filing(s, case_id).body
    returned = draft("合成申報稿一")
    assert act(s, case_id, "close_case", due_at=due, expect=(409,)).body["code"] == "filing_unresolved"
    assert [row["state"] for row in filings(s, "awaiting_decision")] == ["draft"]
    s.call("aml-supervisor", "POST", path, {"action": "return", "revision": 1, "reason": "合成退回",
           "document_sha256": returned.body["document_sha256"]}, etag=returned.etag)
    assert act(s, case_id, "close_case", due_at=due, expect=(409,)).body["code"] == "filing_unresolved"
    second = no_filing(s, case_id).body
    assert second["revision"] == 1 and [row["state"] for row in filings(s, "monitoring")] == ["no_filing"]
    assert filings(s, "correction") == []

    # The same person with both roles handled this case, or wrote one of its drafts.
    service, tenant = s.service("M04", "service"), s.world.tenant_id
    both = ActorContext(tenant, s.actor("aml-officer"), frozenset({"aml_officer", "aml_supervisor"}))
    drafter = ActorContext(tenant, str(uuid4()), frozenset({"aml_officer", "aml_supervisor"}))
    version = read_case(s, case_id).body["version"]
    service.command_aml_filing(drafter, case_id, {"action": "draft", "content": "合成申報稿二", "restricted_evidence_ids": [proof]},
                               expected_version=version, idempotency_key=str(uuid4()))
    for handler in (both, drafter):
        with pytest.raises(ForbiddenError) as refused:
            service.command_aml_filing(handler, case_id, {"action": "no_filing", "reason": "合成", "restricted_evidence_ids": [proof]},
                                       expected_version=version + 1, idempotency_key=str(uuid4()))
        assert refused.value.code == "maker_checker_violation"

    third = no_filing(s, case_id).body
    # A decision not to file also withdraws the draft it judged.
    s.call("aml-supervisor", "POST", path, {"action": "approve", "revision": 2, "reason": "合成", "document_sha256":
           s.call("aml-officer", "GET", path).body["revisions"][1]["document_sha256"]}, etag=read_case(s, case_id).etag, expect=(409,))
    assert s.call("aml-officer", "GET", path).body["no_filing_decisions"] == [first, second, third]
    assert act(s, case_id, "close_case", due_at=due).body["state"] == "closed"


@pytest.mark.parametrize("answer", ["lost_response", "correction_required"])
def test_s17_3_a_sent_filing_cannot_be_declared_unnecessary(scenario, answer):
    s, config = scenario
    _entry, case_id = restricted_case(s, config)
    path, proof = f"/aml/cases/{case_id}/filing", restricted(s, "合成申報附件")
    act(s, case_id, "record_investigation", note=proof)
    decide(s, case_id, "deny")
    drafted = s.call("aml-officer", "POST", path, {
        "action": "draft", "content": "合成申報全文", "restricted_evidence_ids": [proof]}, etag=read_case(s, case_id).etag)
    ready = s.call("aml-supervisor", "POST", path, {"action": "approve", "revision": 1, "reason": "合成核准",
                   "document_sha256": drafted.body["document_sha256"]}, etag=drafted.etag)
    channel = s.service("M04", "filing_provider")
    if answer == "lost_response":
        channel.failure_mode = answer
    else:
        channel.outcome = answer
    s.call("aml-officer", "POST", path, {"action": "submit", "revision": 1, "approval_sha256": ready.body["approval_sha256"]},
           etag=ready.etag, expect=(200, 202))
    assert no_filing(s, case_id, expect=(409,)).body["code"] == "filing_unresolved"
    assert act(s, case_id, "close_case", due_at=iso(s.now + timedelta(days=30)), expect=(409,)).body["code"] == "filing_unresolved"
    if answer == "correction_required":  # An unfinished correction does not hide what the channel asked for.
        s.call("aml-officer", "POST", path, {"action": "correct", "correction_of": 1, "content": "合成補正稿",
               "restricted_evidence_ids": [proof]}, etag=read_case(s, case_id).etag)
        assert no_filing(s, case_id, expect=(409,)).body["code"] == "filing_unresolved"
