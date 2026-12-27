"""UX5-PROFILE acceptance: UC-01 against the published contract, for every synthetic identity.

The step by step cases of UC-01-A to D are in
tests/modules/customer_identity_application/test_ux5_profile_subflow_behavior.py and the screens in
apps/admin/tests/profile-review.test.mjs. This file checks what those two rely on.
"""
import csv
from pathlib import Path
import sys
from uuid import uuid4

from jsonschema import Draft202012Validator, FormatChecker
import pytest
import yaml

from longhao_platform.synthetic_identities import PERSONAS

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests/modules/customer_identity_application"))

from test_ux5_profile_subflow_behavior import (  # noqa: E402
    ADMIN, OPERATOR, REVIEWER, SUPERVISOR, Desk, contradictory, effects, message, missing, refused,
)

OPENAPI = yaml.safe_load((ROOT / "api/openapi.yaml").read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def desk():
    return Desk()


def valid(schema, body):
    validator = Draft202012Validator(
        {"$ref": f"#/components/schemas/{schema}", "components": OPENAPI["components"]}, format_checker=FormatChecker())
    errors = [f"{error.json_path}: {error.message[:200]}" for error in validator.iter_errors(body)]
    assert errors == [], (schema, errors)
    return body


NEW_OPERATIONS = {
    "list_legendflow_registrations", "get_registration_review", "complete_registration_review",
    "request_registration_sync_investigation", "resolve_registration_sync_investigation",
}


def test_each_identity_gets_exactly_the_published_access(desk):
    site = desk.signup()
    desk.deliver(desk.event(site))
    with (ROOT / "config/rbac-matrix.csv").open(encoding="utf-8") as source:
        rows = [row for row in csv.DictReader(source) if row["operation_id"] in NEW_OPERATIONS]
    assert {row["operation_id"] for row in rows} == NEW_OPERATIONS
    for row in rows:
        roles = set(row["roles"].split("|"))
        assert set(OPENAPI["paths"][row["path"]][row["method"].lower()]["x-allowed-roles"]) == roles
        path = "/api/v1" + row["path"].replace("{registration_id}", site.rid).replace("{investigation_id}", str(uuid4()))
        outcomes = set()
        for persona in PERSONAS:
            # An empty command is refused after the role check, so nobody changes the receipt here.
            response = desk.client.request(row["method"], path, json={} if row["method"] == "POST" else None, headers={
                "Authorization": persona.authorization, "Idempotency-Key": str(uuid4()), "If-Match": '"1"'})
            allowed = persona.actor_type == "human" and bool(persona.roles & roles)
            assert (response.status_code != 403) == allowed, (row["operation_id"], persona.key, response.text)
            outcomes.add(allowed)
        assert outcomes == {True, False}
        assert desk.client.request(row["method"], path).status_code == 401
    assert desk.review(site.rid)["reviews"] == [] and len(desk.stored(site.rid)) == 1


def test_one_registration_from_transfer_problem_to_checked_profile(desk):
    """The customer is asked once, for the content only. Every version, request and conclusion can be read back."""
    site = desk.questionnaire(desk.signup(), horizon="三年", purpose="五年後退休")
    ref, files = missing(size_bytes=len("合成原檔".encode()))
    event = desk.event(site, **files)
    valid("LegendFlowRegistration", desk.deliver(event))
    refused(desk.correct(site.rid, 1), 409, "source_check_required")
    opened = valid("SyncInvestigation", desk.investigate(site.rid, 1).json())
    desk.world.register_asset("合成原檔還原", asset_id=ref, content="合成原檔")
    valid("SyncInvestigation", desk.settle(opened["id"], "repaired").json())
    assert desk.notices == {}

    returned = desk.conclude(site.rid, 1, "not_accepted", actor=REVIEWER, item_codes=["horizon"], reason_code="期限與用途矛盾")
    valid("RegistrationReview", returned.json())
    asked = valid("RegistrationCorrectionRequest", desk.correct(site.rid, 1, fields=["horizon"], note="內部").json())
    case = message(desk, site)
    waiting = valid("RegistrationReviewWorkspace", desk.review(site.rid))
    assert [row["case_id"] for row in waiting["customer_messages"]["items"]] == [case["id"]]
    valid("RegistrationCorrectionRequest", desk.correct(site.rid, 1, fields=["horizon"], supplements_request_id=asked["id"]).json())
    assert len(desk.notices) == 2 and "內部" not in str(desk.notices)

    refused(desk.conclude(site.rid, 1), 409, "correction_awaiting_new_version")
    desk.questionnaire(site, horizon="五年", purpose="五年後退休")
    fixed = desk.event(site, 2, **files)
    desk.deliver(fixed)
    refused(desk.conclude(site.rid, 1), 412, "stale_version")
    valid("RegistrationReview", desk.conclude(site.rid, 2).json())

    view = valid("RegistrationReviewWorkspace", desk.review(site.rid))
    assert (view["review_state"], view["blockers"]) == ("checked", ["review_already_recorded"])
    assert [(row["registration_version"], row["conclusion"]) for row in view["reviews"]] == [(1, "not_accepted"), (2, "accepted")]
    assert [row["resolution"] for row in view["corrections"]] == ["resolved", "resolved"]
    assert [sheet["items"][0]["text_value"] for sheet in view["answers"]] == ["五年", "三年"]
    page = valid("Customer360", desk.read(OPERATOR, f"/customers/{site.customer}/360"))
    [profile] = [row for source in page["sources"] if source["source"] == "profile" for row in source["items"]]
    assert (profile["registration_id"], profile["registration_version"], profile["state"]) == (site.rid, 2, "checked")
    # The conclusion on the website data signs, collects and activates nothing.
    assert all(source["items"] == [] for source in page["sources"] if source["source"] in {"contracts", "portfolios"})
    listed = valid("LegendFlowRegistrationSummaryPage", desk.read(ADMIN, f"/legendflow/registrations?customer_id={site.customer}"))
    assert listed["items"][0]["review_state"] == "checked" and "has_open_correction" not in listed["items"][0]


def test_a_conflicting_event_and_an_unclear_identity_both_hold_the_conclusion(desk):
    phone = f"+{next(desk.phones)}"
    known, new = desk.arrive(phone=phone), desk.arrive(phone=phone)
    event = desk.event(new, 2)
    desk.deliver(event)
    refused(desk.conclude(new.rid, 2), 409, "identity_review_pending")
    [case] = desk.receipt(new.rid)["duplicate_review_case_ids"]
    shown = valid("MergeCase", desk.read(SUPERVISOR, f"/customer-merges/{case}"))
    assert shown["identity_evidence_required"] and shown["impact"]["blockers"] == []
    valid("MergeCase", desk.decide(case, "reject").json())

    with effects(desk, registration_conflicts=1, rejected=1):
        refused(desk.send("legendflow-adapter", "/webhooks/legendflow/registrations", {**event, "answer_sha256": "e" * 64}),
                409, "registration_event_payload_mismatch")
    view = valid("RegistrationReviewWorkspace", desk.review(new.rid))
    assert view["blockers"] == ["source_conflict_open"]
    desk.deliver(desk.event(new, 3))
    assert desk.conclude(new.rid, 3).status_code == 201
    # Different people keep their own records and their own conclusions.
    assert desk.customer(known.customer)["id"] == known.customer != desk.customer(new.customer)["id"]
    assert desk.review(known.rid)["review_state"] == "awaiting_review"


def test_a_content_question_and_a_transfer_problem_never_share_a_way_out(desk):
    """The customer is only asked about readable originals. Technical staff only get unverified ones."""
    site = desk.signup()
    desk.deliver(contradictory(desk, site))
    assert desk.review(site.rid)["allowed_actions"] == ["complete_registration_review", "request_legendflow_correction"]
    refused(desk.investigate(site.rid, 1), 409, "source_verified")
    unverified = desk.signup()
    desk.deliver(desk.event(unverified, answer_sha256="e" * 64))
    assert desk.review(unverified.rid)["allowed_actions"] == ["request_registration_sync_investigation"]
    refused(desk.correct(unverified.rid, 1), 409, "source_check_required")
    opened = desk.investigate(unverified.rid, 1).json()
    desk.deliver(desk.event(unverified, 2, answer_sha256="f" * 64))
    old, new = valid("RegistrationReviewWorkspace", desk.review(unverified.rid))["investigations"]
    assert (old["id"], old["state"], new["state"], new["registration_version"]) == (opened["id"], "superseded", "open", 2)


def test_reasons_and_open_questions_follow_the_contract(desk):
    """A shared phone takes two people, and a question outlives the application it was asked for."""
    phone = f"+{next(desk.phones)}"
    known, new = desk.arrive(phone=phone), desk.arrive(phone=phone)
    [case] = desk.receipt(new.rid)["duplicate_review_case_ids"]
    refused(desk.decide(case, "approve"), 422, "identity_evidence_required")
    assert desk.decide(case, "request_changes").status_code == 200
    asked = valid("MergeCase", desk.read(SUPERVISOR, f"/customer-merges/{case}"))
    assert (asked["status"], asked["identity_evidence_required"]) == ("evidence_requested", True)
    case = desk.merge(new.customer, known.customer, reason="網站身分驗證完成")["id"]
    assert desk.decide(case, "approve").status_code == 200
    shown = valid("MergeCase", desk.read(SUPERVISOR, f"/customer-merges/{case}"))
    assert [(row["role"], row["reason_code"]) for row in shown["statements"]] == [
        ("proposal", "網站身分驗證完成"), ("review", "synthetic_review")]

    site = desk.questionnaire(desk.signup(), horizon="三年")
    desk.deliver(desk.event(site))
    assert desk.conclude(site.rid, 1).status_code == 201
    application = desk.apply(site.customer, "new").json()
    asked = desk.correct(site.rid, 1, fields=["horizon"]).json()
    assert desk.withdraw(application["id"]).status_code == 200
    view = valid("RegistrationReviewWorkspace", desk.review(site.rid))
    assert (view["review_state"], [row["correction_request_id"] for row in view["doubts"]]) == ("doubt_unresolved", [asked["id"]])
    valid("LegendFlowRegistrationSummaryPage", desk.read(OPERATOR, "/legendflow/registrations?review_state=doubt_unresolved"))
    refused(desk.conclude(site.rid, 1, reason_code="已確認期限"), 409, "correction_awaiting_new_version")
    # A company return is the same kind of question, and names the decision it came from.
    again = desk.apply(site.customer, "new").json()
    desk.returned(again["id"])
    view = valid("RegistrationReviewWorkspace", desk.review(site.rid))
    assert (view["review_state"], view["company_returns"][0]["application_id"]) == ("awaiting_correction", again["id"])
    desk.questionnaire(site, horizon="十年")
    desk.deliver(desk.event(site, 2))
    valid("RegistrationReview", desk.conclude(site.rid, 2).json())
    assert desk.review(site.rid)["review_state"] == "checked"
