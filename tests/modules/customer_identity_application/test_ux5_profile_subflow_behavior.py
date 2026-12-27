"""UC-01-A to D through the mounted HTTP routes: normal, refused and recovered cases.

Every state change is a request to the composed application. The store is only read, to count
what each request wrote. LegendFlow, the identity provider and the object store are synthetic.

The gaps DEV-11 recorded as expected failures are ordinary cases now, each with the refusals and
the recovery that belong to it. The numbers G1 to G24 are explained in ux5-profile-subflow-behavior.md.
"""
from contextlib import contextmanager
import json
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from longhao_platform.app import PlatformRuntime
from longhao_platform.http import create_app
from longhao_platform.synthetic_seed import SeedError, Seeder, _consent, onboard_customer, seed_configuration
from longhao_platform.synthetic_world import existing_world
from modules.customer_identity_application.domain import ActorContext, DomainError, MergeStatement
from modules.customer_identity_application.ports import VerifiedIdentity
from qa.test_ux_v4_aml import case_action, decision, post_callback
from qa.test_ux_v4_profile import _asset, _create_linked_customer, _registration, auth
from workers.tasks.customer_identity_application import tasks as correction_tasks


ADAPTER, OPERATOR, SUPERVISOR, REVIEWER = "legendflow-adapter", "cms-operator", "cms-supervisor", "kyc-reviewer"
ADMIN = "platform-admin"
INGRESS = "/webhooks/legendflow/registrations"
OPEN = {"X-Include-Open-Corrections": "true"}
ROWS = {
    "M01": ("customers", "identities", "applications", "registrations", "correction_requests", "merge_cases",
            "aliases", "jobs", "outbox", "idempotency", "registration_reviews", "registration_checks",
            "registration_conflicts", "sync_investigations", "company_returns"),
    "M03": ("submissions", "documents", "assessments", "outbox", "idempotency"),
}


class Desk:
    def __init__(self):
        self.runtime = PlatformRuntime.bootstrap()
        self.client = TestClient(create_app(self.runtime))
        self.world = existing_world(self.runtime)
        self.tenant = self.world.tenant_id
        self.repo = self.world.modules["M01"].repository
        self.notices = self.world.service("M01", "correction_adapter").requests
        self.identities = self.world.service("M01", "identity_provider")
        self.seeder = Seeder(self.client, self.world)
        self.phones = iter(range(886_911_000_000, 886_911_999_999))

    def send(self, actor, path, body, *, version=None, key=None, method="POST"):
        headers = {**auth(actor), "Idempotency-Key": key or str(uuid4())}
        if version is not None:
            headers["If-Match"] = f'"{version}"'
        return self.client.request(method, "/api/v1" + path, json=body, headers=headers)

    def read(self, actor, path, **headers):
        response = self.client.get("/api/v1" + path, headers={**auth(actor), **headers})
        assert response.status_code == 200, response.text
        return response.json()

    def deliver(self, event, *, key=None):
        response = self.send(ADAPTER, INGRESS, event, key=key)
        assert response.status_code == 202, response.text
        return response.json()

    def receipt(self, rid, actor=OPERATOR):
        return self.read(actor, f"/legendflow/registrations/{rid}", **OPEN)

    def stored(self, rid):
        """Every kept version of one receipt, exactly as stored."""
        rows = self.repo.snapshot().registrations
        return {version: row for (_, registration, version), row in rows.items() if registration == rid}

    def review(self, rid, actor=OPERATOR):
        return self.read(actor, f"/legendflow/registrations/{rid}/review")

    def conclude(self, rid, version, conclusion="accepted", *, actor=OPERATOR, key=None, **body):
        return self.send(actor, f"/legendflow/registrations/{rid}/reviews", {"conclusion": conclusion, **body},
                         version=version, key=key)

    def investigate(self, rid, version, *, actor=OPERATOR, key=None):
        return self.send(actor, f"/legendflow/registrations/{rid}/sync-investigations",
                         {"reason_code": "local_copy_missing"}, version=version, key=key)

    def settle(self, investigation, outcome, *, actor=ADMIN, version=1, key=None):
        return self.send(actor, f"/legendflow/sync-investigations/{investigation}/resolution",
                         {"outcome": outcome, "reason_code": "synthetic_repair"}, version=version, key=key)

    def questionnaire(self, site, **answers):
        """An original in the published question format, so single questions can be read and questioned."""
        site.answer = _asset(self.client, site.customer, "合成問卷", json.dumps({"answers": [
            {"question_id": name, "answer_type": "text", "text_value": value} for name, value in answers.items()
        ]}, ensure_ascii=False))
        return site

    def work(self, rid, actor=OPERATOR):
        return [row for row in self.read(actor, "/work-items")["items"] if rid in row["open_path"]]

    def sources(self, customer, actor="internal-auditor"):
        """The Customer 360 sections of one customer."""
        return {row["source"]: row["items"] for row in self.read(actor, f"/customers/{customer}/360")["sources"]}

    def proof(self, *, subject=None, email=None, phone=None):
        """A sign-up verified by LegendFlow. Contacts are unique unless a case shares them."""
        ref, now = str(uuid4()), datetime.now(timezone.utc)
        self.identities.register(ref, VerifiedIdentity(
            "legendflow", subject or ref, "https://legendflow.example.invalid", "longhao-ops", now,
            now + timedelta(hours=1), "aal2", "合成註冊者", email or f"{ref}@example.invalid",
            phone or f"+{next(self.phones)}",
        ))
        return ref

    def signup(self, **contact):
        """A website account already linked to one customer, with its original answers and file."""
        proof = self.proof(**contact)
        customer = _create_linked_customer(self.client, proof)
        return SimpleNamespace(
            proof=proof, customer=customer, rid=str(uuid4()),
            answer=_asset(self.client, customer, "合成問卷", f"合成原始答案 {customer}"),
            file=_asset(self.client, customer, "合成附件", f"合成原始附件 {customer}"),
        )

    def arrive(self, **contact):
        """A new website account whose first submission is also its first contact with M01."""
        site = self.unregistered(**contact)
        site.customer = self.deliver(self.event(site))["customer_id"]
        return site

    def unregistered(self, **contact):
        proof = self.proof(**contact)
        return SimpleNamespace(proof=proof, customer=None, rid=str(uuid4()),
                               answer=_asset(self.client, None, "合成問卷", f"合成原始答案 {proof}"),
                               file=_asset(self.client, None, "合成附件", f"合成原始附件 {proof}"))

    def event(self, site, version=1, state="submitted", **changes):
        kwargs = {"answer": site.answer, "attachment": site.file} if state == "submitted" else {}
        return {**_registration(site.rid, version, state, proof_ref=site.proof, customer_id=site.customer, **kwargs),
                **changes}

    def onboard(self, member, phone=None, *, seeder=None, **options):
        """A member's application, contract and payment, created by the published seed commands."""
        if not hasattr(self, "package"):
            self.package = seed_configuration(self.seeder)
        return onboard_customer(seeder or self.seeder, self.package, member, f"合成客戶 {member}",
                                phone or f"+{next(self.phones)}", **options)

    def merge(self, source, target, *, actor=OPERATOR, evidence=None, reason="same_person_verified"):
        """Propose that two customer records belong to one person."""
        evidence = evidence or _asset(self.client, source, "合成本人驗證", f"合成證據 {uuid4()}")["asset_id"]
        response = self.send(actor, "/customer-merges", {
            "source_customer_id": source, "target_customer_id": target, "evidence_asset_ids": [evidence],
            "reason_code": reason,
        })
        assert response.status_code == 201, response.text
        return response.json()

    def decide(self, case, decision, *, actor=SUPERVISOR, version=1, evidence=True, key=None):
        proof = [_asset(self.client, None, "合成覆核依據", f"合成依據 {uuid4()}")["asset_id"]] if evidence else []
        return self.send(actor, f"/customer-merges/{case}/decision",
                         {"decision": decision, "reason_code": "synthetic_review", "evidence_asset_ids": proof},
                         version=version, key=key)

    def apply(self, customer, intent="renewal"):
        return self.send(OPERATOR, "/applications", {
            "customer_id": customer, "package_version_id": str(uuid4()), "intent": intent,
            "service_selections": [{"service_code": "RESEARCH_ACCESS", "offer_version": "synthetic-v1", "quantity": 1,
                                    "billing_interval": "year", "quoted_price": {"amount": "1000.00", "currency": "TWD"},
                                    "tax_mapping_version": "tax-2026"}],
        })

    def customer(self, customer):
        return self.read(OPERATOR, f"/customers/{customer}")

    def withdraw(self, application, version=1):
        return self.send(OPERATOR, f"/applications/{application}/withdrawal", {"reason_code": "customer_cancelled"}, version=version)

    def correct(self, rid, version, *, actor=OPERATOR, fields=("answers_version",), reason="請回網站更正合成項目", key=None, **extra):
        return self.send(actor, f"/legendflow/registrations/{rid}/correction-requests",
                         {"requested_fields": list(fields), "reason_code": reason, **extra}, version=version, key=key)

    @contextmanager
    def undelivered(self):
        """M02 keeps the returns decided here until the block ends."""
        workers = list(self.world.workers)
        self.world.workers[:] = [row for row in workers if row[0] != "M02.company_return"]
        try:
            yield
        finally:
            self.world.workers[:] = workers

    def decided(self, application, decision="request_changes", fields=("horizon",)):
        """The acceptor's own M02 decision on an application whose conditions are all recorded."""
        response = self.decide_company(application, decision, **(
            {"correction_items": ["customer_data"], "requested_fields": list(fields)} if decision == "request_changes" else {}))
        assert response.status_code == 200, response.text
        return response.json()

    def decide_company(self, application, decision, **items):
        view = self.read(OPERATOR, f"/applications/{application}")
        return self.send("company-acceptor", f"/applications/{application}/company-acceptance", {
            "decision": decision, "reason_code": "aml_internal_detail", "payment_condition_version": "payment-terms-2026.11",
            "intended_effective_at": datetime.now(timezone.utc).isoformat(),
            **{name: view[name] for name in ("package_version_id", "customer_signature_id", "kyc_submission_id",
                                             "suitability_assessment_id", "business_clearance_id")}, **items,
        }, version=view["version"])

    def returned(self, application, fields=("horizon",), *, scopes=("m01:company_return",), principal="service", **changes):
        """What M02 hands to M01 after such a decision, through the same internal entry and identity."""
        body = {"decision_id": str(uuid4()), "decided_at": datetime.now(timezone.utc).isoformat(),
                "correction_items": ["customer_data"], "requested_fields": list(fields), **changes}
        context = ActorContext(self.tenant, self.seeder.actor("entitlement-service"), frozenset(), frozenset(scopes), principal_type=principal)
        result = self.world.service("M01", "service").request_correction_for_company_return(
            context, application, {name: value for name, value in body.items() if value is not None})
        self.world.tick()
        return result


class Interrupted(Seeder):
    """The published seed commands, with the website sending something just before one of them."""

    def call(self, persona, method, path, body=None, **options):
        if path.endswith(self.moment):
            self.moment = "\0"
            self.happens()
        self.last = path, body
        return super().call(persona, method, path, body, **options)


@pytest.fixture(scope="module")
def desk():
    """One application for the file. Cases use their own customers and compare counts."""
    return Desk()


@contextmanager
def effects(desk, module="M01", **expected):
    """The block writes exactly these rows, audits and website notices. Omitted ones are zero."""
    def seen():
        state = desk.world.modules[module].repository.snapshot()
        results = [row.result for row in state.audit_events]
        return {**{name: len(getattr(state, name)) for name in ROWS[module]}, "notices": len(desk.notices),
                "accepted": results.count("succeeded"), "rejected": results.count("rejected")}

    before = seen()
    yield
    after = seen()
    assert {name: after[name] - before[name] for name in after if after[name] != before[name]} == expected


def refused(response, status, code):
    assert (response.status_code, response.json().get("code")) == (status, code), response.text
    return response.json()


# One accepted command keeps one success audit and one idempotency receipt.
DONE = {"accepted": 1, "idempotency": 1}


# ---- UC-01-A ----------------------------------------------------------------


def test_a_n01_one_complete_submission_becomes_one_checked_receipt(desk):
    site = desk.signup()
    consent = _asset(desk.client, site.customer, "合成授權", "合成授權內容")
    event = desk.event(site, consents=[{
        "purpose": "privacy", "document_version": "privacy-v1", "document_sha256": consent["sha256"],
        "granted": True, "evidence_asset_id": consent["asset_id"],
    }], occurred_at="2026-12-01T02:03:04Z")
    # Only the website adapter can report a submission.
    for actor in (OPERATOR, "sales", "member-a"):
        with effects(desk):
            refused(desk.send(actor, INGRESS, event), 403, "forbidden")

    key = str(uuid4())
    with effects(desk, registrations=1, **DONE):
        saved = desk.deliver(event, key=key)
    audit = desk.repo.snapshot().audit_events[-1]
    assert (audit.action, audit.aggregate_id, audit.aggregate_version) == (
        "m01.receive_legendflow_registration", site.rid, 1)
    # The same command writes nothing. The same event in a new command keeps no second receipt.
    with effects(desk):
        assert desk.deliver(event, key=key) == saved
    with effects(desk, **DONE):
        assert desk.deliver(event) == saved

    view = desk.receipt(site.rid, REVIEWER)
    assert (view["state"], view["version"], view["customer_id"]) == ("validated", 1, site.customer)
    assert view["occurred_at"].startswith("2026-12-01T02:03:04") and view["created_at"] > view["occurred_at"]
    assert (view["answer_snapshot_asset_id"], view["answer_sha256"]) == (site.answer["asset_id"], site.answer["sha256"])
    assert [(row["asset_id"], row["state"]) for row in view["attachments"]] == [(site.file["asset_id"], "readable")]
    assert [row["evidence_asset_id"] for row in view["consents"]] == [consent["asset_id"]]
    assert view["inconsistency_codes"] == []
    # A clean automatic check adds one review item, no correction, and no contract, service or payment.
    [item] = desk.work(site.rid, REVIEWER)
    assert item["reason"] == "已自動檢核，仍須人工核對"
    assert desk.receipt(site.rid)["open_corrections"] == []
    linked = desk.sources(site.customer)
    assert linked["contracts"] == linked["portfolios"] == linked["finance"] == []


def test_a_n01_a_person_concludes_on_the_version_they_read(desk):
    site = desk.questionnaire(desk.signup(), horizon="三年", occupation="教師")
    desk.deliver(desk.event(site))
    # The list and the receipt never claim a human conclusion before there is one.
    assert desk.sources(site.customer)["profile"][0]["state"] == "awaiting_review"
    with effects(desk, accepted=1):
        view = desk.review(site.rid, REVIEWER)
    assert (view["review_state"], view["blockers"]) == ("awaiting_review", [])
    assert "complete_registration_review" in view["allowed_actions"]
    [sheet] = view["answers"]
    assert [(row["question_id"], row["text_value"]) for row in sheet["items"]] == [("horizon", "三年"), ("occupation", "教師")]

    for actor in (SUPERVISOR, "suitability-reviewer", ADMIN, "sales", "member-a", ADAPTER):
        with effects(desk):
            refused(desk.conclude(site.rid, 1, actor=actor), 403, "forbidden")
    with effects(desk):
        refused(desk.conclude(site.rid, 1, "not_accepted"), 422, "validation_failed")
    with effects(desk, rejected=1):
        refused(desk.conclude(site.rid, 9), 412, "stale_version")
    with effects(desk, rejected=1):
        refused(desk.conclude(site.rid, None), 428, "precondition_required")

    # Accepting signs, collects and activates nothing. It adds the conclusion and no customer row.
    key = str(uuid4())
    with effects(desk, registration_reviews=1, **DONE):
        done = desk.conclude(site.rid, 1, actor=REVIEWER, key=key)
    body = done.json()
    assert (done.status_code, body["conclusion"], body["registration_version"]) == (201, "accepted", 1), done.text
    assert body["reviewer_id"] and body["ruleset_version"] == "m01-registration-checks-v1"
    with effects(desk):
        assert desk.conclude(site.rid, 1, actor=REVIEWER, key=key).json() == body
    # A checked version is final for both conclusions, in the command and in the list of actions.
    with effects(desk, rejected=2):
        refused(desk.conclude(site.rid, 1), 409, "review_already_recorded")
        refused(desk.conclude(site.rid, 1, "not_accepted", item_codes=["horizon"], reason_code="事後疑點"), 409, "review_already_recorded")
    for actor in (OPERATOR, REVIEWER):
        assert "complete_registration_review" not in desk.review(site.rid, actor)["allowed_actions"]
    linked = desk.sources(site.customer)
    assert linked["contracts"] == linked["portfolios"] == linked["finance"] == []


def test_a_n01_a_returned_version_names_the_questions_and_can_be_accepted_later(desk):
    site = desk.questionnaire(desk.signup(), horizon="三年")
    desk.deliver(desk.event(site))
    with effects(desk, rejected=1):
        refused(desk.conclude(site.rid, 1, "not_accepted", item_codes=["no_such_question"], reason_code="矛盾"),
                422, "item_not_in_original")
    with effects(desk, registration_reviews=1, **DONE):
        assert desk.conclude(site.rid, 1, "not_accepted", item_codes=["horizon"], reason_code="期限與說明矛盾").status_code == 201
    [item] = desk.work(site.rid)
    assert "本版不接受" in item["reason"] and desk.review(site.rid)["review_state"] == "not_accepted"
    with effects(desk, registration_reviews=1, **DONE):
        assert desk.conclude(site.rid, 1).status_code == 201
    assert [row["conclusion"] for row in desk.review(site.rid)["reviews"]] == ["not_accepted", "accepted"]


def test_a_n01_later_doubt_about_a_checked_version_becomes_a_correction(desk):
    site = desk.questionnaire(desk.signup(), horizon="三年")
    desk.deliver(desk.event(site))
    assert desk.conclude(site.rid, 1).status_code == 201
    application = desk.apply(site.customer, "new").json()
    assert desk.correct(site.rid, 1, fields=["horizon"]).status_code == 202
    view = desk.review(site.rid)
    assert (view["review_state"], view["blockers"]) == ("awaiting_correction", ["correction_awaiting_new_version", "review_already_recorded"])
    assert "complete_registration_review" not in view["allowed_actions"]
    with effects(desk, rejected=1):
        refused(desk.conclude(site.rid, 1, "not_accepted", item_codes=["horizon"], reason_code="事後疑點"), 409, "review_already_recorded")
    # Without the application nobody waits for an answer, but the question itself is still open.
    assert desk.withdraw(application["id"]).status_code == 200
    view, [request] = desk.review(site.rid), desk.review(site.rid)["corrections"]
    assert (view["review_state"], view["blockers"], request["resolution"]) == (
        "doubt_unresolved", ["correction_awaiting_new_version", "review_already_recorded"], "application_withdrawn")
    assert [(row["correction_request_id"], row["item_codes"], row["reason_code"]) for row in view["doubts"]] == [
        (request["id"], ["horizon"], request["reason_code"])]
    # Every reviewer sees the question. The others only learn that a check is due.
    assert desk.review(site.rid, REVIEWER)["doubts"] == view["doubts"]
    other = desk.review(site.rid, SUPERVISOR)
    assert (other["review_state"], other["doubts"], other["corrections"]) == ("recheck_required", [], [])
    [item] = desk.work(site.rid)
    assert "疑點未釐清" in item["reason"]
    listed = desk.read(OPERATOR, f"/legendflow/registrations?customer_id={site.customer}&review_state=doubt_unresolved")
    assert [row["id"] for row in listed["items"]] == [site.rid]

    # The question was put to the customer, so nobody inside can answer it. Only a new version does.
    with effects(desk, rejected=2):
        refused(desk.conclude(site.rid, 1), 409, "correction_awaiting_new_version")
        refused(desk.conclude(site.rid, 1, actor=REVIEWER, reason_code="已向客戶確認期限無誤"), 409, "correction_awaiting_new_version")
    assert view["allowed_actions"] == ["request_legendflow_correction"]
    assert desk.correct(site.rid, 1, fields=["horizon"]).status_code == 202
    assert desk.review(site.rid)["review_state"] == "awaiting_correction"
    desk.deliver(corrected(desk, site))
    assert desk.review(site.rid)["review_state"] == "recheck_required" and desk.review(site.rid)["doubts"] == []
    assert desk.conclude(site.rid, 2, actor=REVIEWER).status_code == 201
    view = desk.review(site.rid)
    assert (view["review_state"], view["doubts"], view["blockers"]) == ("checked", [], ["review_already_recorded"])
    assert [row["resolution"] for row in view["corrections"]] == ["application_withdrawn", "resolved"]
    assert desk.work(site.rid) == []


def test_a_n01_the_customer_profile_cites_the_checked_version(desk):
    site = desk.signup()
    desk.deliver(desk.event(site))
    assert desk.conclude(site.rid, 1).status_code == 201
    [row] = desk.sources(site.customer)["profile"]
    assert (row["kind"], row["registration_id"], row["registration_version"], row["state"], row["form_version"]) == (
        "registration", site.rid, 1, "checked", "questionnaire-v1")
    assert row["recorded_at"]
    # Finished work leaves My Work, and the queue still finds it as completed.
    assert desk.work(site.rid) == desk.work(site.rid, REVIEWER) == []
    listed = desk.read(OPERATOR, f"/legendflow/registrations?customer_id={site.customer}&review_state=checked")
    assert [item["id"] for item in listed["items"]] == [site.rid]


def test_a_e01_conflicting_content_never_replaces_the_original(desk):
    site = desk.signup()
    event = desk.event(site)
    desk.deliver(event)
    kept, shown = desk.stored(site.rid), desk.receipt(site.rid)
    other = _asset(desk.client, site.customer, "合成衝突問卷", "合成衝突答案")
    changed = {"answer_snapshot_asset_id": other["asset_id"], "answer_sha256": other["sha256"]}
    # The same event with other content, then another event that claims the same version.
    for conflict, code in (
        ({**event, **changed}, "registration_event_payload_mismatch"),
        ({**event, **changed, "event_id": str(uuid4())}, "registration_version_conflict"),
    ):
        for attempt in range(2):
            # What was refused is kept once, next to the receipt it could not replace.
            with effects(desk, rejected=1, **({} if attempt else {"registration_conflicts": 1})):
                refused(desk.send(ADAPTER, INGRESS, conflict), 409, code)
            assert desk.repo.snapshot().audit_events[-1].reason_code == code
    assert desk.stored(site.rid) == kept and desk.receipt(site.rid) == shown

    # A verifiable new version passes the same checks. The first original stays as it was.
    with effects(desk, registrations=1, **DONE):
        saved = desk.deliver(desk.event(site, 2, **changed))
    assert (saved["state"], saved["version"], saved["answer_sha256"]) == ("validated", 2, other["sha256"])
    assert desk.stored(site.rid)[1] == kept[1]


def test_a_e01_the_conflict_is_kept_until_a_verifiable_version_arrives(desk):
    site = desk.signup()
    event = desk.event(site)
    desk.deliver(event)
    kept, conflict = desk.stored(site.rid), {**event, "answer_sha256": "b" * 64}
    with effects(desk, registration_conflicts=1, rejected=1):
        refused(desk.send(ADAPTER, INGRESS, conflict), 409, "registration_event_payload_mismatch")
    with effects(desk, rejected=1):  # The same refused content is kept once.
        refused(desk.send(ADAPTER, INGRESS, conflict), 409, "registration_event_payload_mismatch")
    for actor in (OPERATOR, ADMIN):
        [item] = desk.work(site.rid, actor)
        assert (item["status"], item["reason"]) == ("blocked", "來源同版內容衝突")
    [held] = desk.review(site.rid)["conflicts"]
    assert (held["answer_sha256"], held["event_id"], held["kept_version"]) == ("b" * 64, event["event_id"], 1)
    assert desk.stored(site.rid) == kept
    # Nobody can accept either content while the source has not said which one is right.
    with effects(desk, rejected=1):
        refused(desk.conclude(site.rid, 1), 409, "source_conflict_open")

    desk.deliver(desk.event(site, 2))
    view = desk.review(site.rid)
    assert view["blockers"] == [] and view["conflicts"] == [held]
    assert desk.conclude(site.rid, 2).status_code == 201


@pytest.mark.parametrize("checked", [False, True], ids=["not_checked_yet", "already_checked"])
@pytest.mark.parametrize("same_event", [True, False], ids=["same_event", "same_version"])
def test_a_e01_a_late_conflict_about_an_old_version_does_not_hold_the_new_one(desk, same_event, checked):
    site = desk.signup()
    first = desk.event(site)
    desk.deliver(first)
    assert desk.deliver(desk.event(site, 2))["state"] == "validated"
    if checked:
        assert desk.conclude(site.rid, 2).status_code == 201
    before, waiting = desk.review(site.rid), desk.work(site.rid)
    late = {**first, "answer_sha256": "b" * 64, **({} if same_event else {"event_id": str(uuid4())})}
    with effects(desk, registration_conflicts=1, rejected=1):
        refused(desk.send(ADAPTER, INGRESS, late), 409,
                "registration_event_payload_mismatch" if same_event else "registration_version_conflict")
    # The refused content is kept with the version it contradicts. Version 2 and My Work do not change.
    view = desk.review(site.rid)
    [held] = view.pop("conflicts")
    assert (held["kept_version"], held["event_version"], held["answer_sha256"]) == (1, 1, "b" * 64)
    assert before.pop("conflicts") == [] and view == before and desk.work(site.rid) == waiting
    if not checked:
        assert desk.conclude(site.rid, 2).status_code == 201
    assert desk.work(site.rid) == []


def test_a_e01_a_conflict_belongs_to_the_version_it_contradicts(desk):
    site = desk.signup()
    first = desk.event(site)
    desk.deliver(first)
    repeated = {**first, "event_id": str(uuid4())}
    desk.deliver(repeated)
    second = desk.event(site, 2)
    desk.deliver(second)

    def refuse(event):
        refused(desk.send(ADAPTER, INGRESS, event), 409, "registration_event_payload_mismatch")
        view = desk.review(site.rid)
        return view["conflicts"][-1]["kept_version"], view["blockers"]

    # An event that only repeated version 1 still belongs to it, whatever version it claims later.
    assert refuse({**repeated, "event_version": 3}) == (1, [])
    # The first event with exactly the content of version 2 contradicts version 1 only.
    assert refuse({**second, "event_id": first["event_id"]}) == (1, [])
    # Other content that claims to be version 2 does put version 2 in question.
    assert refuse({**second, "event_id": first["event_id"], "answer_sha256": "c" * 64}) == (2, ["source_conflict_open"])

    # The first contact may already be version 2. A notification of version 1 that came later is not kept.
    late = desk.signup()
    desk.deliver(desk.event(late, 2))
    old = desk.event(late, 1)
    desk.deliver(old)
    refused(desk.send(ADAPTER, INGRESS, {**old, "answer_sha256": "b" * 64}), 409, "registration_event_payload_mismatch")
    view = desk.review(late.rid)
    assert ([row["kept_version"] for row in view["conflicts"]], view["blockers"]) == ([None], [])


def test_a_e01_a_reused_command_key_does_not_hide_the_conflict(desk):
    site, key = desk.signup(), str(uuid4())
    event = desk.event(site)
    desk.deliver(event, key=key)
    with effects(desk, registration_conflicts=1, rejected=1):
        refused(desk.send(ADAPTER, INGRESS, {**event, "answer_sha256": "b" * 64}, key=key), 409, "idempotency_conflict")
    assert desk.review(site.rid)["blockers"] == ["source_conflict_open"]
    # A key reused for a different event is a sender error. Nothing about this receipt is in doubt.
    other = desk.signup()
    with effects(desk, rejected=1):
        refused(desk.send(ADAPTER, INGRESS, desk.event(other), key=key), 409, "idempotency_conflict")


def test_a_e02_a_request_prepared_on_the_old_version_is_void(desk):
    site = desk.signup()
    desk.deliver(contradictory(desk, site))
    seen = desk.receipt(site.rid)
    assert (seen["state"], seen["version"]) == ("validated", 1)
    desk.deliver(contradictory(desk, site, 2))

    # The website sends version 2 while the operator is still writing on version 1.
    with effects(desk, rejected=1):
        stale = refused(desk.correct(site.rid, seen["version"]), 412, "stale_version")
    assert stale["current_version"] == 2 and desk.receipt(site.rid)["open_corrections"] == []
    # After comparing, the operator decides again. The request belongs to version 2 only.
    with effects(desk, correction_requests=1, jobs=1, notices=1, **DONE):
        assert desk.correct(site.rid, 2).status_code == 202
    [entry] = desk.receipt(site.rid)["open_corrections"]
    assert entry["original_registration_version"] == 2
    assert entry["request"]["original_answers_version"] == "questionnaire-v2"


def test_a_e02_a_review_of_the_old_answers_cannot_be_submitted_or_carried_over(desk):
    """The only published reviewer conclusion is the KYC decision, so the race is shown there."""
    member = desk.onboard("member-a", stop_after="kyc")
    path = "/kyc-submissions/" + member["kyc_submission_id"]
    old = desk.read(REVIEWER, path)
    ruling = {"decision": "approve", "identity_verification_method": "manual_document_review",
              "verification_evidence_ids": old["document_ids"], "reason_code": "evidence_confirmed"}
    answers = {
        "form_version": old["form_version"], "document_ids": old["document_ids"],
        "declaration_consent_id": _consent(desk.seeder, member["customer_id"], "suitability_declaration", "新版聲明"),
        "answers": [{"question_id": "occupation", "answer_type": "text", "text_value": "教師"},
                    {"question_id": "identity_basis", "answer_type": "choice", "choice_codes": ["national_id"]}],
    }
    sent = desk.send("member-a", path + "/submit", answers, version=old["version"])
    assert sent.status_code == 202, sent.text
    new = sent.json()
    assert new["id"] != old["id"] and new["answer_sha256"] != old["answer_sha256"]

    with effects(desk, "M03", rejected=1):
        refused(desk.send(REVIEWER, path + "/decision", ruling, version=old["version"]), 409, "stale_submission")
    fresh = desk.read(REVIEWER, "/kyc-submissions/" + new["id"])
    assert (fresh["state"], fresh["reviewer_id"]) == ("submitted", None)
    assert desk.read(REVIEWER, path)["answer_sha256"] == old["answer_sha256"]

    decide = f"/kyc-submissions/{new['id']}/decision"
    with effects(desk, "M03", rejected=1):
        refused(desk.send(OPERATOR, decide, ruling, version=new["version"]), 403, "forbidden")
    key = str(uuid4())
    with effects(desk, "M03", outbox=1, **DONE):
        done = desk.send(REVIEWER, decide, ruling, version=new["version"], key=key)
    assert (done.json()["state"], done.json()["version"]) == ("approved", new["version"] + 1), done.text
    with effects(desk, "M03"):
        assert desk.send(REVIEWER, decide, ruling, version=new["version"], key=key).json() == done.json()
    states = {row["submission_id"]: row["state"] for row in desk.sources(member["customer_id"])["profile"]}
    assert states == {old["id"]: "submitted", new["id"]: "approved"}


def test_a_e02_an_earlier_conclusion_is_flagged_when_the_answers_change(desk):
    member = desk.onboard("member-b")
    site = desk.signup(subject="synthetic:member-b")
    assert site.customer == member["customer_id"]
    desk.deliver(desk.event(site))
    assert desk.conclude(site.rid, 1).status_code == 201

    def profile():
        return {row["kind"]: (row["state"], row.get("recheck_required")) for row in desk.sources(site.customer)["profile"]}

    contract = desk.read("contract-operator", f"/contracts/{member['contract_id']}")
    assert profile() == {"registration": ("checked", None), "kyc": ("approved", False), "suitability": ("suitable", False)}
    # The same content in a new version changes nothing a conclusion relied on.
    changed = _asset(desk.client, site.customer, "合成新版問卷", "合成新版答案")
    with effects(desk, registrations=1, outbox=1, **DONE):
        desk.deliver(desk.event(site, 2, answer_snapshot_asset_id=changed["asset_id"], answer_sha256=changed["sha256"]))
    assert profile() == {"registration": ("recheck_required", None), "kyc": ("approved", True), "suitability": ("suitable", True)}
    [item] = desk.work(site.rid)
    assert "須重新核對" in item["reason"]
    # M03 still owns its result, and the contract that was accepted on it stays in force.
    assert desk.read("contract-operator", f"/contracts/{member['contract_id']}") == contract
    assert desk.read(OPERATOR, f"/applications/{member['application_id']}")["kyc_status"] == "approved"
    assert desk.conclude(site.rid, 2).status_code == 201
    assert profile()["registration"] == ("checked", None)


def conclusions(desk, customer):
    """What Customer 360 says about each investment conclusion, and whether a new acceptance may use it."""
    return {row["kind"]: (row["state"], row["recheck_required"]) for row in desk.sources(customer)["profile"] if row["kind"] != "registration"}


@pytest.mark.parametrize("moment", ["/decision", "/aml-declarations"], ids=["before_the_kyc_decision", "after_the_kyc_decision"])
def test_c_n01_only_the_checked_latest_version_reaches_company_acceptance(moment):
    """The order of the KYC decision and the new website version makes no difference."""
    desk, seeder = Desk(), None

    def change():
        seeder.site = site = desk.signup(subject="synthetic:member-b")
        desk.deliver(desk.event(site))
        assert desk.conclude(site.rid, 1).status_code == 201
        desk.deliver(corrected(desk, site))

    seeder = Interrupted(desk.client, desk.world)
    seeder.moment, seeder.happens = moment, change
    with pytest.raises(SeedError, match="KYC has not been approved"):
        desk.onboard("member-b", seeder=seeder)
    path, body = seeder.last
    site, application = seeder.site, path.removesuffix("/company-acceptance")
    held = desk.read(OPERATOR, application)
    assert (held["state"], held["kyc_status"], held["contract_id"]) == ("customer_signed", "refresh_required", None)
    assert desk.read(OPERATOR, f"/applications?customer_id={site.customer}")["items"] == [held]
    assert desk.review(site.rid)["review_state"] == "recheck_required"
    assert conclusions(desk, site.customer) == {"kyc": ("approved", True), "suitability": ("suitable", True)}

    # Not accepting the new version keeps the hold. Accepting it lets the M03 decision count again.
    with effects(desk, registration_reviews=1, **DONE):
        assert desk.conclude(site.rid, 2, "not_accepted", item_codes=["horizon"], reason_code="仍有疑點").status_code == 201
    assert desk.read(OPERATOR, application) == held
    with effects(desk, registration_reviews=1, outbox=1, **DONE):
        assert desk.conclude(site.rid, 2).status_code == 201
    free = desk.read(OPERATOR, application)
    assert (free["kyc_status"], free["version"]) == ("approved", held["version"] + 1)
    assert conclusions(desk, site.customer) == {"kyc": ("approved", False), "suitability": ("suitable", False)}
    refused(desk.send("company-acceptor", path, body, version=held["version"]), 412, "stale_version")
    accepted = desk.send("company-acceptor", path, body, version=free["version"])
    assert accepted.status_code in {200, 201}, accepted.text

    # A signed contract keeps the conditions it was accepted with.
    signed, contract = desk.read(OPERATOR, application), "/contracts/" + accepted.json()["contract_id"]
    before = desk.read("contract-operator", contract)
    assert (signed["state"], signed["kyc_status"]) == ("accepted", "approved")
    desk.deliver(contradictory(desk, site, 3))
    assert desk.read(OPERATOR, application) == signed and desk.read("contract-operator", contract) == before


def test_c_e02_a_cancelled_application_does_not_clear_the_doubt_for_the_next_one():
    desk = Desk()
    site = desk.signup(subject="synthetic:member-b")
    desk.deliver(contradictory(desk, site))
    assert desk.conclude(site.rid, 1).status_code == 201
    cancelled = desk.apply(site.customer, "new").json()
    assert desk.correct(site.rid, 1, fields=["horizon"]).status_code == 202
    assert desk.withdraw(cancelled["id"]).status_code == 200

    # The same customer applies again with the published commands, and stops at the company acceptance.
    seeder = Interrupted(desk.client, desk.world)
    seeder.moment = "\0"
    with pytest.raises(SeedError, match="KYC has not been approved"):
        desk.onboard("member-b", seeder=seeder)
    path, body = seeder.last
    application = path.removesuffix("/company-acceptance")
    held = desk.read(OPERATOR, application)
    assert (held["customer_id"], held["kyc_status"], held["contract_id"]) == (site.customer, "refresh_required", None)
    refused(desk.send("company-acceptor", path, body, version=held["version"]), 422, "gate_not_satisfied")
    assert desk.sources(site.customer)["contracts"] == [] and len(desk.work(site.rid)) == 1
    assert conclusions(desk, site.customer) == {"kyc": ("approved", True), "suitability": ("suitable", True)}

    with effects(desk, rejected=1):
        refused(desk.conclude(site.rid, 1, reason_code="已確認期限"), 409, "correction_awaiting_new_version")
    desk.deliver(corrected(desk, site))
    assert desk.read(OPERATOR, application) == held
    with effects(desk, registration_reviews=1, outbox=1, **DONE):
        assert desk.conclude(site.rid, 2).status_code == 201
    free = desk.read(OPERATOR, application)
    assert free["kyc_status"] == "approved"
    accepted = desk.send("company-acceptor", path, body, version=free["version"])
    assert accepted.status_code in {200, 201}, accepted.text
    assert accepted.json()["contract_id"]


def test_c_n01_every_unchecked_receipt_holds_an_application_in_progress():
    desk = Desk()
    member = desk.onboard("member-b", stop_after="screening")
    path = f"/applications/{member['application_id']}"

    def waits_for():
        """The condition M02 names. Without the AML result a KYC approval that counts ends at the clearance."""
        view = desk.read(OPERATOR, path)
        body = {
            "decision": "accept", "reason_code": "gates_confirmed", "package_version_id": view["package_version_id"],
            "customer_signature_id": view["customer_signature_id"], "kyc_submission_id": member["kyc_submission_id"],
            "suitability_assessment_id": member["suitability_assessment_id"], "business_clearance_id": str(uuid4()),
            "intended_effective_at": datetime.now(timezone.utc).isoformat(), "payment_condition_version": "payment-terms-2026.11",
        }
        sent = desk.send("company-acceptor", path + "/company-acceptance", body, version=view["version"])
        detail = refused(sent, 422, "gate_not_satisfied")["detail"]
        flagged = {flag for _, flag in conclusions(desk, member["customer_id"]).values()}
        # The application, M02 and Customer 360 always agree.
        assert (view["kyc_status"], flagged, "clearance" in detail) in [("approved", {False}, True), ("refresh_required", {True}, False)]
        return "clearance" if "clearance" in detail else "website data"

    before = desk.read(OPERATOR, path)
    assert waits_for() == "clearance"  # Nothing was ever received from the website for this customer.
    site = desk.signup(subject="synthetic:member-b")
    desk.deliver(desk.event(site, 1, "unsubmitted"))
    assert waits_for() == "clearance" and desk.read(OPERATOR, path) == before
    desk.deliver(desk.event(site, 2, "sync_failed"))
    assert waits_for() == "website data"
    desk.deliver(desk.event(site, 3, answer_sha256="b" * 64))
    assert waits_for() == "website data"
    desk.deliver(contradictory(desk, site, 4))
    assert desk.correct(site.rid, 4, fields=["horizon"]).status_code == 202
    assert waits_for() == "website data"
    desk.deliver(corrected(desk, site, 5))
    assert waits_for() == "website data"
    assert desk.conclude(site.rid, 5).status_code == 201
    assert waits_for() == "clearance"
    # Doubt about a checked version is a correction request, and it holds the application again.
    with effects(desk, correction_requests=1, jobs=1, notices=1, outbox=1, **DONE):
        assert desk.correct(site.rid, 5, fields=["horizon"]).status_code == 202
    assert waits_for() == "website data"
    desk.deliver(corrected(desk, site, 6))
    assert desk.conclude(site.rid, 6).status_code == 201
    assert waits_for() == "clearance"

    # Another account of the same person brings its own unchecked data.
    other = desk.arrive()
    assert waits_for() == "clearance"
    case = desk.merge(other.customer, site.customer)
    assert desk.decide(case["id"], "approve").status_code == 200
    assert waits_for() == "website data"
    assert desk.conclude(other.rid, 1).status_code == 201
    assert waits_for() == "clearance"
    changes = [row.payload for row in desk.repo.snapshot().outbox.values() if row.event_type == "customer.profile_updated"]
    assert {(row["customer_id"], *row["changed_field_codes"]) for row in changes} == {(site.customer, "website_registration")}


def test_a_e02_the_previous_version_can_be_read_for_comparison(desk):
    site = desk.questionnaire(desk.signup(), horizon="三年")
    first = desk.deliver(desk.event(site))
    desk.questionnaire(site, horizon="五年")
    desk.deliver(desk.event(site, 2))
    view = desk.review(site.rid)
    assert [(row["version"], row["answers_version"]) for row in view["versions"]] == [(1, "questionnaire-v1"), (2, "questionnaire-v2")]
    assert view["versions"][0]["answer_sha256"] == first["answer_sha256"] != view["versions"][1]["answer_sha256"]
    assert [(row["registration_version"], row["items"][0]["text_value"]) for row in view["answers"]] == [(2, "五年"), (1, "三年")]
    with effects(desk):
        for actor in ("sales", "finance-operator", "member-a", ADAPTER):
            assert desk.client.get(f"/api/v1/legendflow/registrations/{site.rid}/review", headers=auth(actor)).status_code == 403


# ---- UC-01-B ----------------------------------------------------------------


def missing(**changes):
    """The website holds this file, but the local copy never arrived."""
    ref = str(uuid4())
    digest = sha256("合成原檔".encode()).hexdigest()
    return ref, {"attachments": [{"asset_id": ref, "attachment_version": 1, "sha256": digest,
                                  "media_type": "application/pdf", "readable": True, **changes}]}


def test_b_n01_a_missing_copy_is_repaired_at_the_source_without_asking_the_customer(desk):
    site = desk.signup()
    ref, files = missing()
    event = desk.event(site, **files)
    with effects(desk, registrations=1, **DONE):
        assert desk.deliver(event)["state"] == "attachment_unreadable"
    view = desk.receipt(site.rid)
    # The submission succeeded, and its file identity stays visible next to the local error.
    assert (view["submission_state"], view["answers_version"]) == ("submitted", "questionnaire-v1")
    [file] = view["attachments"]
    assert (file["asset_id"], file["sha256"], file["state"]) == (ref, files["attachments"][0]["sha256"], "unreadable")
    [item] = desk.work(site.rid)
    assert (item["status"], item["reason"]) == ("blocked", "文件不可讀")

    # Nobody inside can upload a replacement, change an answer or declare the file readable.
    path = f"/legendflow/registrations/{site.rid}"
    with effects(desk):
        refused(desk.send(OPERATOR, INGRESS, desk.event(site, 2)), 403, "forbidden")
        for method in ("PUT", "PATCH", "DELETE"):
            assert desk.send(OPERATOR, path, {"answers_version": "staff-v2"}, version=1, method=method).status_code == 405
        for extra in ({"answers": {"risk": "high"}}, files):
            body = {"requested_fields": ["answers_version"], "reason_code": "staff", **extra}
            refused(desk.send(OPERATOR, path + "/correction-requests", body, version=1), 422, "validation_failed")

    # A repaired copy with other content stays blocked. The original content passes under the same ID.
    desk.world.register_asset("合成錯誤還原", asset_id=ref, content="不是原檔")
    wrong = desk.deliver(desk.event(site, 2, **files))
    assert (wrong["state"], wrong["inconsistency_codes"]) == ("data_inconsistent", ["attachment_sha256_mismatch"])
    desk.world.register_asset("合成原檔還原", asset_id=ref, content="合成原檔")
    with effects(desk, registrations=1, **DONE):
        repaired = desk.deliver(desk.event(site, 3, **files))
    assert (repaired["state"], repaired["id"], repaired["customer_id"]) == ("validated", site.rid, site.customer)
    assert repaired["attachments"] == [{**file, "state": "readable"}]
    assert [row.status for row in desk.stored(site.rid).values()] == ["attachment_unreadable", "data_inconsistent", "validated"]
    assert desk.receipt(site.rid)["open_corrections"] == []


def test_b_n01_a_missing_copy_is_investigated_without_asking_the_customer(desk):
    site = desk.signup()
    ref, files = missing()
    event = desk.event(site, **files)
    desk.deliver(event)
    assert "request_registration_sync_investigation" in desk.review(site.rid)["allowed_actions"]
    # The customer already submitted this file, so nobody may ask for it again.
    with effects(desk, rejected=2):
        refused(desk.correct(site.rid, 1, fields=["attachments"]), 409, "source_check_required")
        refused(desk.conclude(site.rid, 1, "not_accepted", item_codes=["attachments"], reason_code="無法閱讀"), 409, "source_check_required")
    for actor in (REVIEWER, SUPERVISOR, "service-agent", "member-a"):
        with effects(desk):
            refused(desk.investigate(site.rid, 1, actor=actor), 403, "forbidden")

    key = str(uuid4())
    with effects(desk, sync_investigations=1, **DONE):
        opened = desk.investigate(site.rid, 1, key=key).json()
    assert (opened["state"], opened["source_event_id"], opened["asset_ids"]) == ("open", event["event_id"], [ref])
    with effects(desk):
        assert desk.investigate(site.rid, 1, key=key).json() == opened
    with effects(desk, rejected=1):
        refused(desk.investigate(site.rid, 1), 409, "investigation_already_open")
    [item] = desk.work(site.rid, ADMIN)
    assert item["status"] == "blocked" and "已轉同步調查" in item["reason"]

    # Technical staff work from identities. A claim of repair without the original is refused.
    with effects(desk):
        refused(desk.settle(opened["id"], "repaired", actor=OPERATOR), 403, "forbidden")
    with effects(desk, rejected=1):
        refused(desk.settle(opened["id"], "repaired"), 409, "source_still_unverified")
    desk.world.register_asset("合成錯誤還原", asset_id=ref, content="不是原檔")
    with effects(desk, rejected=1):
        refused(desk.settle(opened["id"], "repaired"), 409, "source_still_unverified")
    desk.world.register_asset("合成原檔還原", asset_id=ref, content="合成原檔")
    with effects(desk, registration_checks=1, **DONE):
        closed = desk.settle(opened["id"], "repaired").json()
    assert (closed["state"], closed["version"]) == ("repaired", 2)
    with effects(desk, rejected=1):
        refused(desk.settle(opened["id"], "repaired", version=2), 409, "investigation_closed")
    # Back at the same version and the same reviewer, with the first result still on record.
    view = desk.review(site.rid)
    assert (view["version"], view["state"], view["blockers"]) == (1, "validated", [])
    assert desk.stored(site.rid)[1].status == "attachment_unreadable" and view["corrections"] == []
    assert desk.conclude(site.rid, 1).status_code == 201


def test_b_n01_technical_staff_never_receive_the_answers(desk, monkeypatch):
    """A standalone platform_admin. The synthetic persona also audits, which does include the answers."""
    issuer, marker = desk.runtime.base_authenticator, auth(ADMIN)["Authorization"]
    person = replace(issuer._principals[marker], roles=frozenset({"platform_admin"}))
    monkeypatch.setattr(issuer, "_principals", {**issuer._principals, marker: person})
    site = desk.questionnaire(desk.signup(), horizon="三年")
    desk.deliver(desk.event(site))
    assert desk.conclude(site.rid, 1, "not_accepted", item_codes=["horizon"], reason_code="答三年但說明五年").status_code == 201
    desk.deliver(desk.event(site, 2, **missing()[1]))
    view = desk.review(site.rid, ADMIN)
    assert {(row["status"], len(row["items"])) for row in view["answers"]} == {("restricted", 0)}
    assert "三年" not in str(view) and view["corrections"] == view["reviews"] == []
    assert len(desk.review(site.rid)["reviews"]) == 1


def test_b_n01_the_same_version_is_checked_again_after_the_repair(desk):
    site = desk.signup()
    ref, files = missing()
    event = desk.event(site, **files)
    desk.deliver(event)
    opened = desk.investigate(site.rid, 1).json()
    with effects(desk, **DONE):  # Nothing changed yet, so no new check is recorded.
        assert desk.deliver(event)["state"] == "attachment_unreadable"
    desk.world.register_asset("合成原檔還原", asset_id=ref, content="合成原檔")
    # The website repeats its original event. The unchanged version passes and the technical work ends.
    with effects(desk, registration_checks=1, **DONE):
        assert desk.deliver(event)["state"] == "validated"
    [row] = desk.review(site.rid)["investigations"]
    assert (row["id"], row["state"]) == (opened["id"], "repaired")
    assert desk.receipt(site.rid)["state"] == "validated" and len(desk.stored(site.rid)) == 1
    with effects(desk, rejected=1):
        refused(desk.investigate(site.rid, 1), 409, "source_verified")


def test_b_e01_a_silent_source_keeps_the_evidence_and_resumes_after_verification(desk):
    site = desk.signup()
    desk.deliver(desk.event(site))
    first = desk.stored(site.rid)[1]
    with effects(desk, registrations=1, **DONE):
        assert desk.deliver(desk.event(site, 2, "sync_failed"))["state"] == "sync_failed"
    [item] = desk.work(site.rid)
    assert (item["status"], item["reason"]) == ("blocked", "網站同步失敗")
    assert desk.stored(site.rid)[1] == first and desk.receipt(site.rid)["reason_code"] == "legendflow_timeout"

    # LegendFlow cannot confirm who sent the next version, so nothing is accepted.
    event, key = desk.event(site, 3), str(uuid4())
    identity = desk.identities.verify(site.proof)
    desk.identities.fail(site.proof, "timeout")
    for _ in range(2):
        with effects(desk, rejected=1):
            problem = refused(desk.send(ADAPTER, INGRESS, event, key=key), 503, "identity_provider_timeout")
        assert problem["retryable"] is True
    desk.identities.register(site.proof, identity)

    # After recovery a skipped version and a wrong hash are both stopped before the original passes.
    with effects(desk, rejected=1):
        refused(desk.send(ADAPTER, INGRESS, desk.event(site, 4)), 409, "registration_version_gap")
    assert desk.deliver({**event, "answer_sha256": "c" * 64, "event_id": str(uuid4())})["state"] == "data_inconsistent"
    with effects(desk, registrations=1, **DONE):
        assert desk.deliver(desk.event(site, 4))["state"] == "validated"
    assert desk.stored(site.rid)[1] == first and desk.receipt(site.rid)["open_corrections"] == []


def test_b_e01_the_recovered_file_size_is_verified(desk):
    site = desk.signup()
    ref, files = missing(size_bytes=99)
    with effects(desk):
        bad = desk.event(site, **missing(size_bytes=0)[1])
        refused(desk.send(ADAPTER, INGRESS, bad), 422, "validation_failed")
    event = desk.event(site, **files)
    assert desk.deliver(event)["attachments"][0]["size_bytes"] == 99
    desk.world.register_asset("合成截斷還原", asset_id=ref, content="合成原檔")
    assert desk.deliver(event)["inconsistency_codes"] == ["attachment_size_mismatch"]
    size = len("合成原檔".encode())
    done = desk.deliver(desk.event(site, 2, attachments=[{**files["attachments"][0], "size_bytes": size}]))
    assert done["state"] == "validated"


def test_b_e01_the_customer_is_not_asked_while_the_source_is_unknown(desk):
    site = desk.signup()
    desk.deliver(desk.event(site, 1, "sync_failed"))
    with effects(desk, rejected=1):
        refused(desk.correct(site.rid, 1), 409, "source_check_required")
    assert desk.receipt(site.rid)["allowed_actions"] == []
    opened = desk.investigate(site.rid, 1).json()
    # Without a submission there is no file to report as damaged and nothing to verify.
    for outcome, code in (("repaired", "source_still_unverified"), ("source_damaged", "source_damage_not_applicable")):
        with effects(desk, rejected=1):
            refused(desk.settle(opened["id"], outcome), 409, code)
    # The verified next version ends the technical work by itself.
    with effects(desk, registrations=1, **DONE):
        assert desk.deliver(desk.event(site, 2))["state"] == "validated"
    [row] = desk.review(site.rid)["investigations"]
    assert (row["state"], row["registration_version"]) == ("repaired", 1)


@pytest.mark.parametrize("code", ["answer_sha256_mismatch", "attachment_sha256_mismatch", "attachment_size_mismatch"])
def test_b_n01_a_copy_that_differs_is_investigated_before_the_customer_is_asked(desk, code):
    site = desk.signup()
    event = desk.event(site)
    if code == "answer_sha256_mismatch":
        event["answer_sha256"] = "c" * 64
    else:
        event["attachments"][0].update({"sha256": "c" * 64} if "sha256" in code else {"size_bytes": 1})
    assert desk.deliver(event)["inconsistency_codes"] == [code]
    # The command, both lists of actions and the reason given to the reviewer say the same.
    assert desk.receipt(site.rid)["allowed_actions"] == []
    view = desk.review(site.rid)
    assert (view["allowed_actions"], view["blockers"][0]) == (["request_registration_sync_investigation"], "source_check_required")
    with effects(desk, rejected=2):
        refused(desk.correct(site.rid, 1), 409, "source_check_required")
        refused(desk.conclude(site.rid, 1, "not_accepted", item_codes=["answers_version"], reason_code="內容不同"), 409, "source_check_required")
    opened = desk.investigate(site.rid, 1).json()
    refused(desk.correct(site.rid, 1), 409, "source_check_required")
    assert desk.settle(opened["id"], "source_damaged").status_code == 200
    assert desk.receipt(site.rid)["allowed_actions"] == ["request_legendflow_correction"]
    assert desk.review(site.rid)["allowed_actions"] == ["complete_registration_review", "request_legendflow_correction"]
    with effects(desk, correction_requests=1, jobs=1, notices=1, **DONE):
        assert desk.correct(site.rid, 1).status_code == 202


@pytest.mark.parametrize("first", ["sync_failed", "missing"])
def test_b_e02_an_investigation_continues_on_the_version_that_replaced_it(desk, first):
    site = desk.signup()
    desk.deliver(desk.event(site, 1, "sync_failed") if first == "sync_failed" else desk.event(site, **missing()[1]))
    opened = desk.investigate(site.rid, 1).json()
    ref, files = missing()
    event = desk.event(site, 2, **files)
    with effects(desk, registrations=1, sync_investigations=1, **DONE):
        assert desk.deliver(event)["state"] == "attachment_unreadable"
    old, new = desk.review(site.rid)["investigations"]
    assert (old["id"], old["state"], old["registration_version"], old["resolution_reason"]) == (
        opened["id"], "superseded", 1, "new_version_received")
    assert (new["state"], new["registration_version"], new["source_event_id"], new["asset_ids"], new["requested_by"]) == (
        "open", 2, event["event_id"], [ref], opened["requested_by"])
    [item] = desk.work(site.rid, ADMIN)
    assert "已轉同步調查" in item["reason"]

    # What was found out about version 1 cannot be reported for version 2.
    with effects(desk, rejected=2):
        refused(desk.settle(opened["id"], "source_damaged"), 412, "stale_version")
        refused(desk.settle(opened["id"], "source_damaged", version=2), 409, "investigation_closed")
    assert desk.receipt(site.rid)["allowed_actions"] == []
    with effects(desk, rejected=1):
        refused(desk.settle(new["id"], "repaired"), 409, "source_still_unverified")
    with effects(desk, **DONE):
        assert desk.settle(new["id"], "source_damaged").json()["state"] == "source_damaged"
    with effects(desk, correction_requests=1, jobs=1, notices=1, **DONE):
        assert desk.correct(site.rid, 2, fields=["attachments"]).status_code == 202

    # The finding stays with version 2. The same trouble in version 3 needs its own.
    desk.deliver(desk.event(site, 3, **missing()[1]))
    assert desk.review(site.rid)["allowed_actions"] == ["request_registration_sync_investigation"]
    assert desk.investigate(site.rid, 3).status_code == 201


def test_b_e01_an_investigation_ends_when_the_customer_reopens_the_registration(desk):
    site = desk.signup()
    desk.deliver(desk.event(site, **missing()[1]))
    assert desk.investigate(site.rid, 1).status_code == 201
    desk.deliver(desk.event(site, 2, "unsubmitted"))
    assert [row["state"] for row in desk.review(site.rid)["investigations"]] == ["superseded"]


def test_b_e02_a_file_broken_at_the_source_goes_back_to_the_customer_once(desk):
    site = desk.signup()
    broken = desk.event(site)
    broken["attachments"][0]["readable"] = False
    assert desk.deliver(broken)["state"] == "attachment_unreadable"
    ask, key = {"fields": ["attachments"], "reason": "附件無法開啟，請重新提交這一份"}, str(uuid4())
    for actor in (REVIEWER, SUPERVISOR, "service-agent", "member-a"):
        with effects(desk):
            refused(desk.correct(site.rid, 1, actor=actor, **ask), 403, "forbidden")
    with effects(desk, correction_requests=1, jobs=1, notices=1, **DONE):
        asked = desk.correct(site.rid, 1, **ask, key=key)
    assert asked.status_code == 202 and asked.json()["requested_fields"] == ["attachments"]
    # Neither a repeated command nor later background runs notify the customer again.
    with effects(desk):
        assert desk.correct(site.rid, 1, **ask, key=key).json() == asked.json()
        desk.world.tick()
    [entry] = desk.receipt(site.rid)["open_corrections"]
    assert entry["request"]["state"] == "sent" and entry["request"]["provider_reference"]

    resent = _asset(desk.client, site.customer, "合成重新提交附件", "合成可讀附件")
    with effects(desk, registrations=1, **DONE):
        saved = desk.deliver({**desk.event(site, 2), "attachments": [{
            "asset_id": resent["asset_id"], "attachment_version": 2, "sha256": resent["sha256"],
            "media_type": "application/pdf", "readable": True}]})
    assert saved["state"] == "validated"
    old = desk.stored(site.rid)[1]
    assert (old.status, old.attachments[0].asset_id) == ("attachment_unreadable", site.file["asset_id"])


def test_b_e02_a_missing_copy_is_told_apart_from_a_broken_source(desk):
    local, source = desk.signup(), desk.signup()
    desk.deliver(desk.event(local, **missing()[1]))
    desk.deliver(desk.event(source, **missing(readable=False)[1]))
    assert desk.receipt(local.rid)["inconsistency_codes"] == ["attachment_unreadable"]
    assert desk.receipt(source.rid)["inconsistency_codes"] == ["attachment_source_damaged"]
    assert desk.receipt(local.rid)["allowed_actions"] == []
    assert desk.receipt(source.rid)["allowed_actions"] == ["request_legendflow_correction"]
    with effects(desk, rejected=1):
        refused(desk.investigate(source.rid, 1), 409, "source_verified")

    # When the investigation finds the original itself is broken, exactly this version may be corrected.
    opened = desk.investigate(local.rid, 1).json()
    with effects(desk, **DONE):
        assert desk.settle(opened["id"], "source_damaged").json()["state"] == "source_damaged"
    with effects(desk, correction_requests=1, jobs=1, notices=1, **DONE):
        assert desk.correct(local.rid, 1, fields=["attachments"], reason="附件損壞，請重新提交這一份").status_code == 202
    with effects(desk, rejected=1):
        refused(desk.investigate(local.rid, 1), 409, "source_damage_confirmed")


def test_b_e02_the_original_that_arrives_after_all_answers_the_damage_finding(desk):
    site = desk.signup()
    ref, files = missing()
    event = desk.event(site, **files)
    desk.deliver(event)
    opened = desk.investigate(site.rid, 1).json()
    assert desk.settle(opened["id"], "source_damaged").status_code == 200
    assert desk.review(site.rid)["blockers"] == ["content_unresolved"]
    # Another file under the same ID does not lift the finding.
    desk.world.register_asset("合成錯誤還原", asset_id=ref, content="不是原檔")
    desk.deliver(event)
    assert "source_damage_confirmed" in desk.review(site.rid)["inconsistency_codes"]
    desk.world.register_asset("合成原檔還原", asset_id=ref, content="合成原檔")
    with effects(desk, registration_checks=1, **DONE):
        assert desk.deliver(event)["state"] == "validated"
    view = desk.review(site.rid)
    assert (view["inconsistency_codes"], view["blockers"]) == ([], [])
    assert [row["state"] for row in view["investigations"]] == ["source_damaged"]  # The finding stays on record.
    assert desk.conclude(site.rid, 1).status_code == 201 and view["corrections"] == []


# ---- UC-01-C ----------------------------------------------------------------


def contradictory(desk, site, version=1):
    """The originals are readable and match their hash, but two answers exclude each other."""
    return desk.event(desk.questionnaire(site, horizon=f"{version} 年內動用", purpose="十年後退休"), version)


def corrected(desk, site, version=2):
    return desk.event(desk.questionnaire(site, horizon="十年後動用", purpose="十年後退休"), version)


def test_c_n01_one_request_covers_the_case_until_a_corrected_version_is_verified(desk):
    site = desk.signup()
    desk.deliver(contradictory(desk, site))
    view = desk.receipt(site.rid)
    # The automatic checks pass. Only a person can see that the answers exclude each other.
    assert (view["state"], view["inconsistency_codes"]) == ("validated", [])
    original = desk.stored(site.rid)[1]
    with effects(desk, correction_requests=1, jobs=1, notices=1, **DONE):
        asked = desk.correct(site.rid, 1, reason="問卷日期與文件不符，請回網站確認")
    assert asked.status_code == 202
    [notice] = [row for key, row in desk.notices.items() if key == asked.json()["id"]]
    assert (notice["original_answers_version"], notice["reason_code"]) == ("questionnaire-v1", "問卷日期與文件不符，請回網站確認")
    [item] = desk.work(site.rid)
    assert "已有未結更正要求" in item["reason"]
    # Another department's request for the same open case is refused instead of sent twice.
    with effects(desk, rejected=1):
        refused(desk.correct(site.rid, 1, fields=["purpose"], reason="另一部門要求"), 409, "correction_already_open")

    # A new version is not accepted merely because it arrived.
    desk.deliver(contradictory(desk, site, 2))
    assert desk.review(site.rid)["review_state"] == "awaiting_review"
    fixed = corrected(desk, site, 3)
    with effects(desk, registrations=1, **DONE):
        assert desk.deliver(fixed)["state"] == "validated"
    assert desk.stored(site.rid)[1] == original
    [entry] = desk.receipt(site.rid)["open_corrections"]
    assert entry["original_registration_version"] == 1 and entry["request"]["id"] == asked.json()["id"]


def test_c_n01_accepting_the_corrected_version_closes_the_request(desk):
    site = desk.signup()
    desk.deliver(contradictory(desk, site))
    asked = desk.correct(site.rid, 1, note="內部：核對日期欄位").json()
    # The internal note stays here, and the version that raised the doubt cannot be accepted.
    [notice] = [row for key, row in desk.notices.items() if key == asked["id"]]
    assert "內部" not in str(notice) and desk.review(site.rid)["corrections"][0]["note"] == "內部：核對日期欄位"
    assert "correction_awaiting_new_version" in desk.review(site.rid, REVIEWER)["blockers"]
    desk.deliver(corrected(desk, site))
    with effects(desk, registration_reviews=1, **DONE):  # Explaining why it is still not accepted keeps the request.
        assert desk.conclude(site.rid, 2, "not_accepted", item_codes=["answers_version"], reason_code="日期仍不符").status_code == 201
    assert len(desk.receipt(site.rid)["open_corrections"]) == 1
    with effects(desk, registration_reviews=1, **DONE):
        done = desk.conclude(site.rid, 2).json()
    [row] = desk.review(site.rid)["corrections"]
    assert (row["id"], row["resolution"], row["state"]) == (asked["id"], "resolved", "sent") and row["resolved_at"]
    saved = desk.repo.snapshot().correction_requests[desk.tenant, asked["id"]]
    assert (saved.resolution_ref, saved.resolved_by) == (done["id"], done["reviewer_id"])
    receipt = desk.receipt(site.rid)
    assert (receipt["open_corrections"], receipt["allowed_actions"]) == ([], ["request_legendflow_correction"])


def test_c_n01_only_an_item_of_the_original_answers_can_be_selected(desk):
    site = desk.questionnaire(desk.signup(), horizon="三年", horizon_note="五年")
    desk.deliver(desk.event(site))
    with effects(desk, rejected=2):
        for item in ("no_such_question", "consents"):  # No consent was sent with this version.
            refused(desk.correct(site.rid, 1, fields=[item]), 422, "item_not_in_original")
    with effects(desk, correction_requests=1, jobs=1, notices=1, **DONE):
        assert desk.correct(site.rid, 1, fields=["horizon", site.file["asset_id"]]).status_code == 202


def message(desk, site):
    """The signed-in customer writes to service instead of changing the answers on the website."""
    desk.world.link_customer(desk.seeder.actor("member-a"), site.customer)
    response = desk.send("member-a", "/service-cases", {
        "customer_id": site.customer, "intake_channel": "web", "category": "application",
        "subject": "已看到更正通知", "description": "合成客戶回覆：日期應該沒有錯。", "priority": "normal",
    })
    assert response.status_code == 201, response.text
    return response.json()


def test_c_e01_a_message_does_not_change_the_answers_or_close_the_request(desk):
    site = desk.signup()
    event = contradictory(desk, site)
    desk.deliver(event)
    assert desk.correct(site.rid, 1).status_code == 202
    before, kept = desk.receipt(site.rid), desk.stored(site.rid)
    with effects(desk):
        case = message(desk, site)
        # Service staff can neither answer for the customer nor send another request.
        refused(desk.send("service-agent", INGRESS, desk.event(site, 2)), 403, "forbidden")
        refused(desk.correct(site.rid, 1, actor="service-agent"), 403, "forbidden")
    with effects(desk, **DONE):
        desk.deliver(event)  # A technical resend is not a customer correction.
    assert desk.receipt(site.rid) == before and desk.stored(site.rid) == kept
    assert len(before["open_corrections"]) == 1 and desk.review(site.rid)["review_state"] == "awaiting_correction"

    assert desk.deliver(corrected(desk, site))["state"] == "validated"
    assert desk.read("service-supervisor", f"/service-cases/{case['id']}")["id"] == case["id"]


def test_c_e01_the_reply_is_shown_next_to_the_original_request(desk):
    site = desk.signup()
    desk.deliver(contradictory(desk, site))
    assert desk.review(site.rid)["customer_messages"] is None  # Nothing was asked, so nothing is a reply.
    assert desk.correct(site.rid, 1).status_code == 202
    assert desk.review(site.rid)["customer_messages"] == {"status": "available", "items": []}
    case = message(desk, site)
    view = desk.review(site.rid)
    assert [row["case_id"] for row in view["customer_messages"]["items"]] == [case["id"]]
    # Only that it exists is shown. The text stays in the service case, and the contradiction remains.
    assert "日期應該沒有錯" not in str(view) and view["review_state"] == "awaiting_correction"
    assert desk.review(site.rid, REVIEWER)["customer_messages"] is None
    binding = desk.world.modules.pop("M13")
    assert desk.review(site.rid)["customer_messages"] == {"status": "unavailable", "items": []}
    desk.world.modules["M13"] = binding


def test_c_e01_the_original_request_can_be_supplemented(desk):
    site = desk.signup()
    desk.deliver(contradictory(desk, site))
    asked = desk.correct(site.rid, 1).json()
    message(desk, site)
    reason, key = "請改問卷第三題的日期，不是文件日期", str(uuid4())
    with effects(desk, rejected=1):
        refused(desk.correct(site.rid, 1, supplements_request_id=str(uuid4())), 409, "correction_not_open")
    with effects(desk):
        refused(desk.correct(site.rid, 1, actor="service-agent", supplements_request_id=asked["id"]), 403, "forbidden")
    with effects(desk, correction_requests=1, jobs=1, notices=1, **DONE):
        more = desk.correct(site.rid, 1, reason=reason, supplements_request_id=asked["id"], key=key).json()
    with effects(desk):
        assert desk.correct(site.rid, 1, reason=reason, supplements_request_id=asked["id"], key=key).json() == more
    assert more["supplements_request_id"] == asked["id"] and desk.notices[more["id"]]["supplements_request_id"] == asked["id"]
    first, second = desk.review(site.rid)["corrections"]
    assert (first["reason_code"], second["reason_code"]) == (asked["reason_code"], reason)
    # One corrected version, once accepted, closes the whole case.
    desk.deliver(corrected(desk, site))
    assert desk.conclude(site.rid, 2).status_code == 201
    assert [row["resolution"] for row in desk.review(site.rid)["corrections"]] == ["resolved"] * 2


def test_c_e01_an_unconfirmed_notification_is_not_followed_by_another(desk):
    site = desk.signup()
    desk.deliver(contradictory(desk, site))
    adapter = desk.world.service("M01", "correction_adapter")
    adapter.failure_mode = "unknown"
    asked = desk.correct(site.rid, 1).json()
    adapter.failure_mode = None
    assert desk.receipt(site.rid)["open_corrections"][0]["request"]["state"] == "retry"
    assert "request_legendflow_correction" not in desk.review(site.rid)["allowed_actions"]
    with effects(desk, rejected=1):
        refused(desk.correct(site.rid, 1, supplements_request_id=asked["id"]), 409, "correction_notice_unconfirmed")


def cancelling(desk):
    """An active member with an effective contract, plus a second application under correction."""
    member = desk.onboard("member-b")
    site = desk.signup(subject="synthetic:member-b")
    assert site.customer == member["customer_id"]
    desk.deliver(contradictory(desk, site))
    assert desk.correct(site.rid, 1).status_code == 202
    second = desk.apply(site.customer)
    assert second.status_code == 201, second.text
    return member, site, second.json()


def test_c_e02_cancelling_one_application_leaves_the_other_contract_effective(desk):
    member, site, second = cancelling(desk)

    def others():
        return (desk.read("contract-operator", f"/contracts/{member['contract_id']}"),
                desk.read(OPERATOR, f"/applications/{member['application_id']}"),
                desk.sources(site.customer), desk.customer(site.customer), desk.stored(site.rid))

    before = others()
    assert before[0]["state"] == "effective" and before[2]["portfolios"][-1]["state"] == "active"
    path, body, key = f"/applications/{second['id']}/withdrawal", {"reason_code": "customer_cancelled"}, str(uuid4())
    with effects(desk, rejected=3):
        refused(desk.send("sales", path, body, version=1), 403, "forbidden")
        refused(desk.send("member-a", path, body, version=1), 404, "resource_not_found")
        refused(desk.send(OPERATOR, path, body, version=9), 412, "stale_version")
    with effects(desk, **DONE):
        done = desk.send(OPERATOR, path, body, version=1, key=key)
    assert (done.json()["state"], done.json()["version"]) == ("withdrawn", 2), done.text
    with effects(desk):
        assert desk.send(OPERATOR, path, body, version=1, key=key).json() == done.json()
    with effects(desk, rejected=1):
        refused(desk.send(OPERATOR, path, body, version=2), 409, "application_terminal")
    assert others() == before


def test_c_e02_cancelling_stops_the_correction_follow_up():
    desk = Desk()
    member, site, second = cancelling(desk)
    third = desk.apply(site.customer, "upgrade").json()
    path = "/applications/{}/withdrawal"
    # Another application in progress still needs the corrected answers.
    assert desk.send(OPERATOR, path.format(third["id"]), {"reason_code": "customer_cancelled"}, version=1).status_code == 200
    [entry] = desk.receipt(site.rid)["open_corrections"]
    with effects(desk, **DONE):
        assert desk.send(OPERATOR, path.format(second["id"]), {"reason_code": "customer_cancelled"}, version=1).status_code == 200
    assert desk.receipt(site.rid)["open_corrections"] == []
    [row] = desk.review(site.rid)["corrections"]
    assert (row["id"], row["resolution"]) == (entry["request"]["id"], "application_withdrawn")
    assert desk.repo.snapshot().correction_requests[desk.tenant, row["id"]].resolution_ref == second["id"]
    assert desk.read("contract-operator", f"/contracts/{member['contract_id']}")["state"] == "effective"


def test_c_e02_the_open_question_leaves_the_effective_contract_alone():
    desk = Desk()
    member = desk.onboard("member-b")
    site = desk.signup(subject="synthetic:member-b")
    desk.deliver(contradictory(desk, site))
    assert desk.conclude(site.rid, 1).status_code == 201
    second = desk.apply(site.customer).json()
    assert desk.correct(site.rid, 1, fields=["horizon"]).status_code == 202

    def signed():
        return (desk.read("contract-operator", f"/contracts/{member['contract_id']}"),
                desk.read(OPERATOR, f"/applications/{member['application_id']}"), desk.sources(site.customer)["portfolios"])

    before = signed()
    assert desk.withdraw(second["id"]).status_code == 200
    assert signed() == before and (before[0]["state"], before[1]["kyc_status"]) == ("effective", "approved")
    assert conclusions(desk, site.customer) == {"kyc": ("approved", True), "suitability": ("suitable", True)}


def test_c_e02_a_request_that_was_not_sent_yet_is_not_sent_after_the_cancellation():
    desk = Desk()
    site = desk.signup()
    desk.deliver(contradictory(desk, site))
    application = desk.apply(site.customer, "new").json()
    service, repo = desk.world.service("M01", "service"), desk.repo
    context = ActorContext(desk.tenant, str(uuid4()), frozenset({"cms_operator"}))
    # Straight to the service, so the background worker has not run between the two commands.
    service.request_legendflow_correction(context, site.rid, {"requested_fields": ["answers_version"], "reason_code": "合成"},
                                          expected_version=1, idempotency_key=str(uuid4()))
    service.withdraw_application(context, application["id"], {"reason_code": "customer_cancelled"},
                                 expected_version=1, idempotency_key=str(uuid4()))
    desk.world.tick()
    [job] = [row for row in repo.snapshot().jobs.values() if row.kind == "legendflow_correction_request"]
    assert (job.status, job.last_error_code, job.attempt_count) == ("completed", "correction_closed", 0)
    assert desk.notices == {}


@contextmanager
def stopped(status, code):
    """The same refusal for an internal call, which has no HTTP response."""
    with pytest.raises(DomainError) as error:
        yield
    assert (error.value.status, error.value.code) == (status, code), error.value.detail


def test_c_e02_a_company_return_holds_every_later_application_until_a_new_version_is_checked():
    """Return, cancel, apply again: the question about the customer's data is still there."""
    desk = Desk()
    member = desk.onboard("member-b")
    site = desk.signup(subject="synthetic:member-b")
    desk.deliver(contradictory(desk, site))
    assert desk.conclude(site.rid, 1).status_code == 201

    def signed():
        return (desk.read("contract-operator", f"/contracts/{member['contract_id']}"),
                desk.read(OPERATOR, f"/applications/{member['application_id']}"), desk.sources(site.customer)["portfolios"])

    def reach_acceptance():
        """Apply with the published commands up to the company decision, and leave that one open."""
        seeder = Interrupted(desk.client, desk.world)
        seeder.moment = "/company-acceptance"

        def stop():
            raise SeedError("before the company decision")

        seeder.happens = stop
        known = {row["id"] for row in desk.read(OPERATOR, f"/applications?customer_id={site.customer}")["items"]}
        with pytest.raises(SeedError):
            desk.onboard("member-b", seeder=seeder)
        [application] = [row["id"] for row in desk.read(OPERATOR, f"/applications?customer_id={site.customer}")["items"] if row["id"] not in known]
        return application

    before, first = signed(), reach_acceptance()
    ready = desk.read(OPERATOR, f"/applications/{first}")
    assert (ready["state"], ready["kyc_status"]) == ("customer_signed", "approved")
    # A return without the items the customer has to correct is refused before anything is recorded.
    with effects(desk, "M03"):
        for items in ({}, {"correction_items": ["customer_data"]}, {"correction_items": ["customer_data"], "requested_fields": []}):
            refused(desk.decide_company(first, "request_changes", **items), 422, "validation_failed")
    assert not desk.repo.snapshot().company_returns
    with desk.undelivered():
        decision = desk.decided(first)
    named = {"decision_id": decision["id"], "decided_at": decision["decided_at"]}
    with effects(desk, company_returns=1, correction_requests=1, jobs=1, notices=1, outbox=1, **DONE):
        done = desk.returned(first, **named)
    assert (done.status, done.data["state"], done.data["application_id"]) == (202, "correction_requested", first)
    view = desk.review(site.rid)
    [asked] = view["corrections"]
    assert view["company_returns"] == [{
        "decision_id": decision["id"], "application_id": first, "item_codes": ["horizon"], "decided_at": decision["decided_at"],
        "registration_id": site.rid, "registration_version": 1, "correction_request_id": asked["id"], "held_reason": None}]
    # The customer reads which answer to change. Why the company decided stays inside.
    notice = desk.notices[asked["id"]]
    assert (notice["requested_fields"], notice["reason_code"]) == (["horizon"], "company_return_customer_data")
    assert "aml" not in json.dumps(notice).lower()
    assert view["review_state"] == "awaiting_correction"
    assert desk.read(OPERATOR, f"/applications/{first}")["kyc_status"] == "refresh_required"

    # The cancellation ends the follow-up of this application only.
    assert desk.withdraw(first, desk.read(OPERATOR, f"/applications/{first}")["version"]).status_code == 200
    view = desk.review(site.rid)
    assert (view["review_state"], [row["correction_request_id"] for row in view["doubts"]]) == ("doubt_unresolved", [asked["id"]])
    assert signed() == before and before[0]["state"] == "effective"

    second = reach_acceptance()
    held = desk.read(OPERATOR, f"/applications/{second}")
    assert held["kyc_status"] == "refresh_required"
    with pytest.raises(AssertionError, match="gate_not_satisfied"):
        desk.decided(second, "accept")
    refused(desk.conclude(site.rid, 1, reason_code="承辦自行釐清"), 409, "correction_awaiting_new_version")
    assert desk.correct(site.rid, 1, fields=["horizon"]).status_code == 202
    desk.deliver(corrected(desk, site))
    assert desk.read(OPERATOR, f"/applications/{second}")["kyc_status"] == "refresh_required"
    assert desk.conclude(site.rid, 2).status_code == 201
    assert desk.read(OPERATOR, f"/applications/{second}")["kyc_status"] == "approved"
    assert desk.decided(second, "accept")["contract_id"]
    assert signed()[0] == before[0] and signed()[1] == before[1]
    # The decision stays readable next to the version it was made on.
    assert [row["decision_id"] for row in desk.review(site.rid)["company_returns"]] == [decision["id"]]


def test_c_e02_the_same_company_return_asks_the_customer_once(desk):
    site = desk.signup()
    desk.deliver(contradictory(desk, site))
    application = desk.apply(site.customer, "new").json()["id"]
    named = {"decision_id": str(uuid4()), "decided_at": datetime.now(timezone.utc).isoformat()}
    with effects(desk, company_returns=1, correction_requests=1, jobs=1, notices=1, **DONE):
        done = desk.returned(application, **named)
    with effects(desk):
        again = desk.returned(application, **named)
        assert (again.data, again.idempotency_replayed) == (done.data, True)
    with effects(desk, rejected=1), stopped(409, "idempotency_conflict"):
        desk.returned(application, ["purpose"], **named)
    # Another service instance, or an expired receipt, still finds the decision.
    receipts = desk.repo.snapshot()
    receipts.idempotency.clear()
    desk.repo.replace_for_test(receipts)
    with effects(desk, **DONE):
        assert desk.returned(application, **named).data == done.data
    another = desk.apply(site.customer, "upgrade").json()["id"]
    with effects(desk, rejected=1), stopped(409, "idempotency_conflict"):
        desk.returned(another, decision_id=named["decision_id"])


def test_c_e02_a_company_return_joins_the_open_request(desk):
    site = desk.signup()
    desk.deliver(contradictory(desk, site))
    application = desk.apply(site.customer, "new").json()["id"]
    asked = desk.correct(site.rid, 1, fields=["horizon"], reason="請確認期限").json()
    with effects(desk, company_returns=1, **DONE):
        assert desk.returned(application).data["correction_request_id"] == asked["id"]
    # Only the item nobody asked about yet reaches the customer, inside the same case.
    with effects(desk, company_returns=1, correction_requests=1, jobs=1, notices=1, **DONE):
        more = desk.returned(application, ["horizon", "purpose"]).data["correction_request_id"]
    assert (desk.notices[more]["requested_fields"], desk.notices[more]["supplements_request_id"]) == (["purpose"], asked["id"])
    with effects(desk, company_returns=1, **DONE):
        desk.returned(application, ["horizon", "purpose"])
    # A wrong new version is a new question, although the first request is still open.
    desk.deliver(contradictory(desk, site, 2))
    with effects(desk, company_returns=1, correction_requests=1, jobs=1, notices=1, **DONE):
        third = desk.returned(application).data
    assert third["registration_version"] == 2 and desk.notices[third["correction_request_id"]]["supplements_request_id"] == asked["id"]
    refused(desk.conclude(site.rid, 2), 409, "correction_awaiting_new_version")
    desk.deliver(corrected(desk, site, 3))
    assert desk.conclude(site.rid, 3).status_code == 201
    view = desk.review(site.rid)
    assert (view["review_state"], {row["resolution"] for row in view["corrections"]}, view["doubts"]) == ("checked", {"resolved"}, [])


def test_c_e02_a_supplement_waits_until_the_original_request_is_confirmed(desk, monkeypatch):
    # The retry waits two seconds. On a slow host the real clock made the first request due again before the end.
    now = datetime.now(timezone.utc)
    monkeypatch.setattr(correction_tasks, "utc_now", lambda: now)
    site = desk.signup()
    desk.deliver(contradictory(desk, site))
    application = desk.apply(site.customer, "new").json()["id"]
    adapter = desk.world.service("M01", "correction_adapter")
    adapter.failure_mode = "timeout"
    asked = desk.correct(site.rid, 1, fields=["horizon"]).json()
    adapter.failure_mode = None
    with effects(desk, company_returns=1, correction_requests=1, jobs=1, **DONE):  # Nothing is sent yet.
        more = desk.returned(application, ["purpose"]).data["correction_request_id"]

    def states():
        return [row["state"] for row in sorted(desk.review(site.rid)["corrections"], key=lambda row: row["id"] == more)]

    assert states() == ["retry", "queued"]
    state = desk.repo.snapshot()
    state.correction_requests[desk.tenant, asked["id"]].status = "sent"
    # A confirmed request has no open retry. Left pending, it runs again once two seconds have passed.
    for job in state.jobs.values():
        if job.payload.get("correction_request_id") == asked["id"]:
            job.status, job.next_attempt_at = "completed", None
    desk.repo.replace_for_test(state)
    desk.world.tick()
    assert states() == ["sent", "sent"] and list(desk.notices).count(more) == 1


@pytest.mark.parametrize("item", ["suitability", "contract_terms", "service_capacity", "customer_signature", "start_date"])
def test_c_e02_other_company_returns_ask_the_customer_for_nothing(desk, item):
    site = desk.signup()
    desk.deliver(contradictory(desk, site))
    assert desk.conclude(site.rid, 1).status_code == 201
    application = desk.apply(site.customer, "new").json()["id"]
    with effects(desk):
        done = desk.returned(application, correction_items=[item], requested_fields=None)
        assert (done.status, done.data["state"]) == (200, "not_applicable")
        with stopped(422, "validation_failed"):
            desk.returned(application, correction_items=[item])
    assert desk.review(site.rid)["review_state"] == "checked"
    if item == "suitability":  # A decision can name both. Only the customer's data is asked for.
        with effects(desk, company_returns=1, correction_requests=1, jobs=1, notices=1, **DONE):
            assert desk.returned(application, correction_items=[item, "customer_data"]).status == 202


def test_c_e02_a_company_return_is_refused_without_a_trace(desk):
    site = desk.signup()
    desk.deliver(contradictory(desk, site))
    application = desk.apply(site.customer, "new").json()["id"]
    with effects(desk):
        for caller in ({"principal": "staff"}, {"scopes": ()}, {"scopes": ("m01:create_customer",)}):
            with stopped(403, "forbidden"):
                desk.returned(application, **caller)
        # Free text could repeat why the company decided, so the entry does not take any.
        for body in ({"note": "疑似名單命中"}, {"reason_code": "aml_hit"}, {"requested_fields": None}, {"requested_fields": []},
                     {"decision_id": "x"}, {"decided_at": "yesterday"}, {"correction_items": []}):
            with stopped(422, "validation_failed"):
                desk.returned(application, **body)
    with effects(desk, rejected=2):
        with stopped(422, "item_not_in_original"):
            desk.returned(application, ["aml_watchlist"])
        with stopped(404, "resource_not_found"):
            desk.returned(str(uuid4()))
    # Without published questions the codes cannot be compared, so only sections and files are sent.
    plain = desk.signup()
    desk.deliver(desk.event(plain))
    other = desk.apply(plain.customer, "new").json()["id"]
    with effects(desk, rejected=1), stopped(422, "item_not_in_original"):
        desk.returned(other, ["aml_watchlist"])
    with effects(desk, company_returns=1, correction_requests=1, jobs=1, notices=1, **DONE):
        desk.returned(other, ["answers_version", plain.file["asset_id"]])


def test_c_e02_the_contract_service_reads_item_names_but_no_answers(desk):
    site = desk.signup()
    application = desk.apply(site.customer, "new").json()["id"]
    service = desk.world.service("M01", "service")

    def context(principal="service", scopes=("m01:company_return",)):
        return ActorContext(desk.tenant, desk.seeder.actor("entitlement-service"), frozenset({"cms_operator"}), frozenset(scopes), principal_type=principal)

    def items(at=None, **caller):
        return service.get_company_return_items(context(**caller), application, as_of=at or datetime.now(timezone.utc)).data

    assert items() == {"state": "no_registration", "items": [], "customer_ids": [site.customer]}
    desk.deliver(desk.event(site, 1, "unsubmitted"))
    assert items()["state"] == "no_registration"  # An account without a submission has nothing to correct.
    before = datetime.now(timezone.utc)
    desk.deliver(contradictory(desk, site, 2))
    found = items()
    assert found["state"] == "available" and {row["code"]: row["name"] for row in found["items"]} == {
        "answers_version": "問卷版本", "horizon": "題目 horizon", "purpose": "題目 purpose", "attachments": "全部附件",
        site.file["asset_id"]: "附件 1（application/pdf）"}
    assert "十年後退休" not in json.dumps(found, ensure_ascii=False)
    assert items(before)["state"] == "no_registration"  # The list belongs to the moment of the decision.

    for caller in ({"principal": "staff"}, {"scopes": ()}, {"scopes": ("m01:create_customer",)}):
        with stopped(403, "forbidden"):
            items(**caller)
        with stopped(403, "forbidden"):
            service.get_company_return(context(**caller), str(uuid4()))
    with stopped(404, "resource_not_found"):
        service.get_company_return_items(context(), str(uuid4()), as_of=before)

    # What was recorded can be looked up by its decision, without recording anything.
    decision = str(uuid4())
    with stopped(404, "resource_not_found"):
        service.get_company_return(context(), decision)
    recorded = desk.returned(application, decision_id=decision).data
    with effects(desk):
        assert service.get_company_return(context(), decision).data == recorded


@pytest.mark.parametrize("given", [{"requested_fields": []}, {"requested_fields": None}])
def test_c_e02_a_return_before_the_first_receipt_needs_no_item(desk, given):
    site = desk.signup()
    application = desk.apply(site.customer, "new").json()["id"]
    done = desk.returned(application, **given)
    assert (done.data["state"], done.data["held_reason"], done.data["item_codes"]) == ("held", "no_registration", [])
    desk.deliver(corrected(desk, site, 1))
    assert desk.repo.snapshot().returns_without_receipt(desk.tenant, {site.customer})
    # From now on there is something to name.
    with effects(desk), stopped(422, "validation_failed"):
        desk.returned(application, **given)
    assert desk.conclude(site.rid, 1).status_code == 201
    assert not desk.repo.snapshot().returns_without_receipt(desk.tenant, {site.customer})


def test_c_e02_a_company_return_is_kept_when_the_customer_cannot_be_asked(desk):
    def held(site, application, reason, **changes):
        with effects(desk, company_returns=1, **DONE):
            done = desk.returned(application, **changes)
        assert (done.status, done.data["state"], done.data["held_reason"], done.data["correction_request_id"]) == (200, "held", reason, None)
        return desk.review(site.rid)

    # The website may still hold a good original.
    site = desk.signup()
    ref, files = missing()
    desk.deliver(desk.event(desk.questionnaire(site, horizon="三年"), **files))
    application = desk.apply(site.customer, "new").json()["id"]
    view = held(site, application, "source_check_required")
    assert (view["review_state"], view["allowed_actions"]) == ("doubt_unresolved", ["request_registration_sync_investigation"])
    assert [(row["decision_id"], row["correction_request_id"], row["reason_code"]) for row in view["doubts"]] == [
        (view["company_returns"][0]["decision_id"], None, "company_return_customer_data")]
    # The repaired file does not answer the question. The operator can ask as soon as the file is known.
    desk.world.register_asset("合成原檔還原", asset_id=ref, content="合成原檔")
    desk.deliver(desk.event(site, **files))
    view = desk.review(site.rid)
    assert (view["state"], view["blockers"]) == ("validated", ["correction_awaiting_new_version"])
    assert desk.correct(site.rid, 1, fields=["horizon"]).status_code == 202
    desk.deliver(corrected(desk, site))
    assert desk.conclude(site.rid, 2).status_code == 201

    # The customer reopened the questionnaire. What they send next is the new version.
    desk.deliver(desk.event(site, 3, "unsubmitted"))
    assert held(site, application, "registration_not_submitted", fields=["attachments"])["review_state"] == "doubt_unresolved"
    desk.deliver(corrected(desk, site, 4))
    # A decision made before version 4 arrived says nothing about version 4.
    old = {"decided_at": desk.stored(site.rid)[3].created_at.isoformat(), "fields": ["attachments"]}
    assert held(site, application, "newer_version_received", **old)["review_state"] == "recheck_required"
    assert desk.conclude(site.rid, 4).status_code == 201
    assert held(site, application, "newer_version_received", **old)["review_state"] == "checked"

    # The customer cancelled before the decision reached M01.
    assert desk.withdraw(application).status_code == 200
    view = held(site, application, "application_closed")
    assert (view["review_state"], view["corrections"][-1]["resolution"]) == ("doubt_unresolved", "resolved")
    assert len(desk.work(site.rid)) == 1


def test_c_e02_a_company_return_waits_for_the_first_registration():
    """A customer entered by staff has nothing on the website to correct yet."""
    desk = Desk()
    member = desk.onboard("member-b", stop_after="screening")
    path = f"/applications/{member['application_id']}"
    assert desk.read(OPERATOR, path)["kyc_status"] == "approved"
    with effects(desk, company_returns=1, outbox=1, **DONE):
        done = desk.returned(member["application_id"], ["phone"])
    assert (done.data["state"], done.data["held_reason"], done.data["registration_id"]) == ("held", "no_registration", None)

    def shown():
        rows = desk.sources(member["customer_id"])["profile"]
        return desk.read(OPERATOR, path)["kyc_status"], [row["state"] for row in rows if row["kind"] == "registration"]

    assert shown() == ("refresh_required", ["awaiting_registration"])
    site = desk.signup(subject="synthetic:member-b")
    desk.deliver(desk.event(site, 1, "unsubmitted"))
    assert shown()[0] == "refresh_required"
    desk.deliver(corrected(desk, site))
    assert shown()[0] == "refresh_required"
    assert desk.conclude(site.rid, 2).status_code == 201
    assert shown() == ("approved", ["checked"])


def test_c_e02_the_cancellation_reason_and_reply_can_be_read_back(desk):
    second = desk.apply(desk.signup().customer).json()
    assert (second["withdrawn_at"], second["withdrawal_reason_code"], second["withdrawal_note"]) == (None, None, None)
    body = {"reason_code": "customer_cancelled", "note": "已依您的要求取消本次申辦，其他契約不受影響。"}
    assert desk.send(OPERATOR, f"/applications/{second['id']}/withdrawal", body, version=1).status_code == 200
    view = desk.read(OPERATOR, f"/applications/{second['id']}")
    assert (view["withdrawal_reason_code"], view["withdrawal_note"]) == (body["reason_code"], body["note"]) and view["withdrawn_at"]


# ---- UC-01-D ----------------------------------------------------------------


@pytest.fixture
def dual_role(desk, monkeypatch):
    """One verified person who holds both the proposing and the reviewing role."""
    issuer, marker = desk.runtime.base_authenticator, auth(OPERATOR)["Authorization"]
    person = replace(issuer._principals[marker], roles=frozenset({"cms_operator", "cms_supervisor"}))
    monkeypatch.setattr(issuer, "_principals", {**issuer._principals, marker: person})


def suspected(desk, site):
    [case] = desk.receipt(site.rid)["duplicate_review_case_ids"]
    return case


@pytest.mark.parametrize("shared", ["phone", "email"])
def test_d_n01_a_shared_contact_is_only_a_hint_and_different_people_stay_apart(desk, shared):
    contact = {"phone": f"+{next(desk.phones)}"} if shared == "phone" else {"email": f"{uuid4()}@example.invalid"}
    first = desk.arrive(**contact)
    known = desk.customer(first.customer)
    # A new account with the same contact gets its own customer and one review case.
    with effects(desk, customers=1, identities=1, registrations=1, merge_cases=1, outbox=2, **DONE):
        second = desk.arrive(**contact)
    assert second.customer != first.customer and desk.customer(first.customer) == known
    case = suspected(desk, second)
    assert suspected(desk, first) == case
    view = desk.read(SUPERVISOR, f"/customer-merges/{case}")
    assert (view["status"], view["version"]) == ("proposed", 1)
    # The new account's own page carries nothing of the other person.
    page = desk.read(OPERATOR, f"/customers/{second.customer}/360")
    assert first.customer not in str(page) and page["customer"]["merged_into_customer_id"] is None
    assert desk.receipt(second.rid, REVIEWER)["duplicate_review_case_ids"] == []

    for actor in (OPERATOR, REVIEWER, "sales", "member-a"):
        with effects(desk):
            refused(desk.decide(case, "reject", actor=actor), 403, "forbidden")
    with effects(desk, **DONE):
        done = desk.decide(case, "reject")
    assert (done.json()["status"], done.json()["version"]) == ("rejected", 2), done.text
    for site in (first, second):
        assert desk.receipt(site.rid)["customer_id"] == site.customer
        assert desk.receipt(site.rid)["duplicate_review_case_ids"] == []
        assert desk.customer(site.customer)["status"] == "prospect"


def test_d_n01_the_same_person_is_linked_only_after_another_person_reviews(desk, dual_role):
    old, new = desk.signup(), desk.signup()
    desk.deliver(desk.event(new))
    kept = desk.stored(new.rid)
    with effects(desk, merge_cases=1, **DONE):
        case = desk.merge(new.customer, old.customer)
    assert case["status"] == "proposed" and "decide_customer_merge" not in case["allowed_actions"]
    # The proposer also holds the reviewing role, and still cannot review this case.
    with effects(desk, rejected=1):
        refused(desk.decide(case["id"], "approve", actor=OPERATOR), 403, "maker_checker_violation")
    assert desk.customer(new.customer)["status"] == "prospect"

    key = str(uuid4())
    body = {"decision": "approve", "reason_code": "same_person_verified"}
    path = f"/customer-merges/{case['id']}/decision"
    with effects(desk, aliases=1, **DONE):
        done = desk.send(SUPERVISOR, path, body, version=1, key=key)
    assert (done.json()["status"], done.json()["version"]) == ("applied", 2), done.text
    assert done.json()["reviewer_id"] != done.json()["proposer_id"]
    with effects(desk):
        assert desk.send(SUPERVISOR, path, body, version=1, key=key).json() == done.json()
    with effects(desk, rejected=1):
        refused(desk.send(SUPERVISOR, path, body, version=2), 409, "merge_case_already_decided")
    # The old ID leads to the surviving customer. The receipt and its evidence are not rewritten.
    assert desk.customer(new.customer)["id"] == old.customer
    assert desk.stored(new.rid) == kept
    state = desk.repo.snapshot()
    assert state.customers[desk.tenant, new.customer].merged_into_customer_id == old.customer


def test_d_n01_the_person_who_added_evidence_cannot_approve_the_pair(desk, dual_role):
    phone = f"+{next(desk.phones)}"
    old, new = desk.arrive(phone=phone), desk.arrive(phone=phone)
    evidence = _asset(desk.client, new.customer, "合成本人驗證", f"合成證據 {uuid4()}")["asset_id"]
    with effects(desk, **DONE):
        case = desk.merge(new.customer, old.customer, evidence=evidence)
    assert (case["id"], case["version"]) == (suspected(desk, new), 2)
    view = desk.read(OPERATOR, f"/customer-merges/{case['id']}")
    assert evidence in view["evidence_asset_ids"] and len(view["evidence_asset_ids"]) == 2
    assert view["allowed_actions"] == [] and view["identity_evidence_required"] is False
    with effects(desk, rejected=1):
        refused(desk.decide(case["id"], "approve", actor=OPERATOR, version=2), 403, "maker_checker_violation")
    with effects(desk, aliases=1, **DONE):
        assert desk.decide(case["id"], "approve", version=2, evidence=False).json()["status"] == "applied"


def test_d_n01_later_submissions_reach_the_surviving_customer(desk):
    old, new = desk.signup(), desk.signup()
    desk.deliver(desk.event(new))
    kept = desk.stored(new.rid)[1]
    case = desk.merge(new.customer, old.customer)
    assert desk.decide(case["id"], "approve").status_code == 200
    # The website may still name the customer ID it was given before the merge.
    with effects(desk, registrations=1, **DONE):
        assert desk.deliver(desk.event(new, 2))["customer_id"] == old.customer
    event = desk.event(new, 3)
    del event["customer_id"]
    assert desk.deliver(event)["customer_id"] == old.customer
    fresh = {**desk.event(new), "registration_id": str(uuid4())}
    assert desk.deliver(fresh)["customer_id"] == old.customer
    stranger = desk.event(new, 4, customer_id=desk.signup().customer)
    with effects(desk, rejected=1):
        refused(desk.send(ADAPTER, INGRESS, stranger),
                409, "registration_identity_customer_mismatch")
    # One person has one queue. The first original still names the customer it arrived for.
    page = desk.read(OPERATOR, f"/legendflow/registrations?customer_id={old.customer}")
    assert {row["id"] for row in page["items"]} == {new.rid, fresh["registration_id"]}
    assert desk.stored(new.rid)[1] == kept and kept.customer_id == new.customer


def test_d_e01_an_unconfirmed_identity_is_never_merged(desk):
    phone = f"+{next(desk.phones)}"
    old, new = desk.arrive(phone=phone), desk.arrive(phone=phone)
    case = suspected(desk, new)
    path = f"/customer-merges/{case}/decision"
    unknown = {"decision": "approve", "reason_code": "looks_alike", "evidence_asset_ids": [str(uuid4())]}
    with effects(desk):
        refused(desk.send(SUPERVISOR, path, unknown, version=1), 422, "evidence_not_found")
        refused(desk.send(OPERATOR, "/customer-merges", {
            "source_customer_id": new.customer, "target_customer_id": old.customer, "evidence_asset_ids": [],
            "reason_code": "looks_alike"}), 422, "validation_failed")
    with effects(desk, **DONE):
        assert desk.decide(case, "request_changes").status_code == 200
    for site in (old, new):
        assert desk.customer(site.customer)["id"] == site.customer
        assert desk.customer(site.customer)["status"] == "prospect"

    # Evidence supplied later is a new proposal, and it is reviewed by a different person again.
    with effects(desk, merge_cases=1, **DONE):
        again = desk.merge(new.customer, old.customer)
    assert again["id"] != case and again["status"] == "proposed"
    with effects(desk, aliases=1, **DONE):
        assert desk.decide(again["id"], "approve").json()["status"] == "applied"
    assert desk.customer(new.customer)["id"] == old.customer


def test_d_e01_new_applications_wait_for_the_identity(desk):
    phone = f"+{next(desk.phones)}"
    desk.arrive(phone=phone)
    new = desk.arrive(phone=phone)
    assert suspected(desk, new)
    with effects(desk, rejected=1):
        refused(desk.apply(new.customer, "new"), 409, "identity_review_pending")


@pytest.mark.parametrize("opened_by", ["website", "staff"])
def test_d_e01_an_approval_needs_identity_evidence(desk, opened_by):
    """The hint alone never links two customers, and the reviewer cannot supply what is missing."""
    phone, enter = f"+{next(desk.phones)}", desk.arrive if opened_by == "website" else desk.signup
    old, new = enter(phone=phone), enter(phone=phone)
    if opened_by == "staff":
        desk.deliver(desk.event(new))
    case = suspected(desk, new)
    path, stranger = f"/customer-merges/{case}", desk.signup()
    before = desk.read(SUPERVISOR, path)
    assert before["identity_evidence_required"] is True
    # Without evidence, with a new file, and with the file of a third customer.
    with effects(desk, rejected=3):
        refused(desk.decide(case, "approve", evidence=False), 422, "identity_evidence_required")
        refused(desk.decide(case, "approve"), 422, "identity_evidence_required")
        refused(desk.send(SUPERVISOR, path + "/decision", {
            "decision": "approve", "reason_code": "same_phone", "evidence_asset_ids": [stranger.file["asset_id"]],
        }, version=1), 422, "identity_evidence_required")
    assert desk.read(SUPERVISOR, path) == before and desk.customer(new.customer)["status"] == "prospect"

    # Another person adds the evidence first. Then the same reviewer can decide.
    assert (desk.merge(new.customer, old.customer)["id"], desk.read(SUPERVISOR, path)["identity_evidence_required"]) == (case, False)
    with effects(desk, aliases=1, **DONE):
        assert desk.decide(case, "approve", version=2, evidence=False).json()["status"] == "applied"
    assert desk.customer(new.customer)["id"] == old.customer


@pytest.mark.parametrize("attached", [False, True], ids=["no-attachment", "reviewer-attachment"])
@pytest.mark.parametrize("opened_by", ["website", "staff"])
def test_d_e01_asking_for_evidence_does_not_turn_the_hint_into_evidence(desk, dual_role, opened_by, attached):
    """Only what a person submits for the pair counts, whatever the review writes on the case."""
    phone, enter = f"+{next(desk.phones)}", desk.arrive if opened_by == "website" else desk.signup
    old, new = enter(phone=phone), enter(phone=phone)
    if opened_by == "staff":
        desk.deliver(desk.event(new))
    case = suspected(desk, new)
    path = f"/customer-merges/{case}"

    def shown(actor=OPERATOR):
        view = desk.read(actor, path)
        return view["status"], view["identity_evidence_required"], [row["role"] for row in view["statements"]]

    cited = desk.read(OPERATOR, path)["evidence_asset_ids"]
    assert cited == [new.proof] and shown() == ("proposed", True, [])
    with effects(desk, **DONE):
        assert desk.decide(case, "request_changes", evidence=attached).json()["status"] == "evidence_requested"
    assert desk.read(OPERATOR, path)["evidence_asset_ids"] == cited
    assert shown() == shown(SUPERVISOR) == ("evidence_requested", True, ["review"])

    # The sign-up proofs are stored files too. Sending them back adds nothing about the person.
    for site in (old, new):
        desk.world.register_asset("合成註冊驗證", asset_id=site.proof, content="合成註冊驗證")
    genuine = _asset(desk.client, new.customer, "合成本人驗證", f"合成證據 {uuid4()}")["asset_id"]
    with effects(desk, rejected=3):
        for evidence in ([new.proof], [old.proof], [new.proof, genuine]):
            refused(desk.send(OPERATOR, "/customer-merges", {
                "source_customer_id": new.customer, "target_customer_id": old.customer, "evidence_asset_ids": evidence,
                "reason_code": "同一支電話"}), 422, "sign_up_proof_not_evidence")
    assert suspected(desk, new) == case and shown() == ("evidence_requested", True, ["review"])

    with effects(desk, merge_cases=1, **DONE):
        again = desk.merge(new.customer, old.customer, evidence=genuine)["id"]
    view = desk.read(OPERATOR, f"/customer-merges/{again}")
    assert (view["status"], view["identity_evidence_required"], view["evidence_asset_ids"]) == ("proposed", False, [genuine])
    assert view["allowed_actions"] == [] and shown() == ("evidence_requested", True, ["review"])
    with effects(desk, rejected=1):
        refused(desk.decide(again, "approve", actor=OPERATOR), 403, "maker_checker_violation")
    with effects(desk, aliases=1, **DONE):
        assert desk.decide(again, "approve", evidence=False).json()["status"] == "applied"


def test_d_e01_a_sign_up_proof_does_not_open_the_way_on_the_first_case(desk):
    phone = f"+{next(desk.phones)}"
    old, new = desk.arrive(phone=phone), desk.arrive(phone=phone)
    case = suspected(desk, new)
    desk.world.register_asset("合成註冊驗證", asset_id=old.proof, content="合成註冊驗證")
    with effects(desk, rejected=2):
        refused(desk.send(OPERATOR, "/customer-merges", {
            "source_customer_id": new.customer, "target_customer_id": old.customer, "evidence_asset_ids": [old.proof],
            "reason_code": "同一支電話"}), 422, "sign_up_proof_not_evidence")
        refused(desk.decide(case, "approve"), 422, "identity_evidence_required")


@contextmanager
def no_merge_writes(desk, *, rejected=1):
    """Count new records and detect updates, including nested statements, on every refusal."""
    before = desk.repo.snapshot()
    with effects(desk, **({"rejected": rejected} if rejected else {})):
        yield
    after = desk.repo.snapshot()
    for name in ("customers", "identities", "merge_cases", "link_holds", "aliases", "outbox", "contact_index"):
        assert getattr(after, name) == getattr(before, name), name
    # A snapshot deep-copies exceptions, which otherwise compare by object identity.
    assert after.idempotency.keys() == before.idempotency.keys()
    for key, saved in before.idempotency.items():
        current = after.idempotency[key]
        assert replace(current, error=None) == replace(saved, error=None)
        assert type(current.error) is type(saved.error)
        if saved.error:
            assert vars(current.error) == vars(saved.error)


def link_conflict(desk, customer, proof, *, key=None):
    response = desk.send(OPERATOR, f"/customers/{customer}/identity-links",
                         {"provider": "legendflow", "verified_proof_ref": proof}, version=1, key=key)
    refused(response, 409, "identity_link_conflict")


def held_for_identity(desk, customer, case):
    page = desk.read(OPERATOR, f"/customers/{customer}/360")
    assert page["identity_review"] == {"pending": True, "case_ids": [case]}
    assert "create_application" not in page["customer"]["allowed_actions"]
    assert "create_application" not in desk.customer(customer)["allowed_actions"]
    refused(desk.apply(customer, "new"), 409, "identity_review_pending")


@pytest.mark.parametrize("reverse", [False, True])
def test_d_n01_a_link_conflict_still_needs_identity_evidence(desk, dual_role, reverse):
    """Different contacts. A denied link leaves one system hint and no proposal statement."""
    old, new = desk.signup(), desk.signup()
    if reverse:
        old, new = new, old
    key = str(uuid4())
    with effects(desk, merge_cases=1, rejected=2, idempotency=2):
        for attempt in (key, key, str(uuid4())):
            link_conflict(desk, new.customer, old.proof, key=attempt)
    page = desk.read(OPERATOR, f"/customers/{new.customer}/360")
    [case] = page["identity_review"]["case_ids"]
    held_for_identity(desk, new.customer, case)
    view = desk.read(SUPERVISOR, f"/customer-merges/{case}")
    assert (view["source_customer_id"], view["target_customer_id"]) == (new.customer, old.customer)
    assert view["identity_evidence_required"] and view["statements"] == []
    assert view["evidence_asset_ids"] == [old.proof]
    audits = [row for row in desk.repo.snapshot().audit_events if row.aggregate_id == case
              and row.action == "m01.link_external_identity"]
    assert [(row.result, row.reason_code) for row in audits] == [("rejected", "identity_link_conflict")] * 2
    with no_merge_writes(desk):
        refused(desk.decide(case, "approve", evidence=False), 422, "identity_evidence_required")
    with no_merge_writes(desk):
        refused(desk.send(OPERATOR, f"/customers/{new.customer}/identity-links",
                          {"provider": "legendflow", "verified_proof_ref": new.proof}, version=1, key=key),
                409, "idempotency_conflict")
    link_conflict(desk, old.customer, new.proof)
    held_for_identity(desk, old.customer, case)
    with effects(desk, **DONE):
        added = desk.merge(new.customer, old.customer)
    assert (added["id"], added["version"]) == (case, 2)
    with no_merge_writes(desk):
        refused(desk.decide(case, "approve", actor=OPERATOR, version=2, evidence=False), 403, "maker_checker_violation")
    with effects(desk, aliases=1, **DONE):
        assert desk.decide(case, "approve", version=2, evidence=False).json()["status"] == "applied"
    with no_merge_writes(desk, rejected=0):
        link_conflict(desk, new.customer, old.proof, key=key)
    assert desk.apply(old.customer, "new").status_code == 201


@pytest.mark.parametrize("link_first", [True, False])
@pytest.mark.parametrize("shares", ["target", "third", "email"])
def test_d_n01_staff_link_and_receipt_keep_shared_accounts_separate(desk, dual_role, link_first, shares):
    contact = {"email": f"{uuid4()}@example.invalid"} if shares == "email" else {"phone": f"+{next(desk.phones)}"}
    known = desk.arrive(**contact)
    target = desk.arrive() if shares == "third" else known
    account = desk.unregistered(**contact)
    key = str(uuid4())
    if not link_first:
        account.customer = desk.deliver(desk.event(account))["customer_id"]
    link_conflict(desk, target.customer, account.proof, key=key)
    if link_first:
        refused(desk.send(ADAPTER, INGRESS, desk.event(account, customer_id=target.customer)),
                409, "registration_identity_customer_mismatch")
        account.customer = desk.deliver(desk.event(account))["customer_id"]
    assert account.customer not in {target.customer, known.customer}
    with effects(desk, rejected=1, idempotency=1):
        link_conflict(desk, target.customer, account.proof, key=key)
        link_conflict(desk, target.customer, account.proof)
    cases = desk.receipt(account.rid)["duplicate_review_case_ids"]
    assert len(cases) == (2 if shares == "third" else 1)
    by_target = {}
    for case in cases:
        view = desk.read(SUPERVISOR, f"/customer-merges/{case}")
        assert view["source_customer_id"] == account.customer
        assert view["identity_evidence_required"] and view["statements"] == []
        by_target[view["target_customer_id"]] = case
    assert set(by_target) == {target.customer, known.customer}
    case = by_target[target.customer]
    held_for_identity(desk, target.customer, case)
    assert all(row.get("registration_id") != account.rid for row in desk.sources(target.customer)["profile"])
    refused(desk.conclude(account.rid, 1), 409, "identity_review_pending")
    refused(desk.decide(case, "approve"), 422, "identity_evidence_required")
    if shares == "third":
        assert desk.decide(by_target[known.customer], "reject").status_code == 200
        assert desk.customer(known.customer)["id"] == known.customer
    added = desk.merge(account.customer, target.customer)
    assert (added["id"], added["version"]) == (case, 2)
    refused(desk.decide(case, "approve", actor=OPERATOR, version=2), 403, "maker_checker_violation")
    assert desk.decide(case, "approve", version=2, evidence=False).json()["status"] == "applied"
    with effects(desk, **DONE):
        again = desk.send(OPERATOR, f"/customers/{target.customer}/identity-links",
                          {"provider": "legendflow", "verified_proof_ref": account.proof}, version=1)
    assert again.status_code == 201 and again.json()["customer_id"] == target.customer
    assert desk.deliver(desk.event(account, 2))["customer_id"] == target.customer
    assert desk.conclude(account.rid, 2).status_code == 201


@pytest.mark.parametrize("actor", ["member-a", OPERATOR])
def test_d_n01_successful_link_records_contacts_and_replays_on_same_customer(desk, actor):
    phone = f"+{next(desk.phones)}"
    target = desk.arrive(phone=phone) if actor == "member-a" else desk.arrive()
    if actor == "member-a":
        desk.world.link_customer(desk.seeder.actor(actor), target.customer)
    account = desk.unregistered(phone=phone)
    path = f"/customers/{target.customer}/identity-links"
    body = {"provider": "legendflow", "verified_proof_ref": account.proof}
    key = str(uuid4())
    with effects(desk, identities=1, outbox=1, **DONE):
        first = desk.send(actor, path, body, version=1, key=key)
    assert first.status_code == 201 and first.json()["customer_id"] == target.customer
    with effects(desk):
        assert desk.send(actor, path, body, version=1, key=key).json() == first.json()
    with effects(desk, **DONE):
        assert desk.send(OPERATOR, path, body, version=2).json() == first.json()
    assert desk.deliver(desk.event(account))["customer_id"] == target.customer
    assert desk.receipt(account.rid)["duplicate_review_case_ids"] == []
    assert desk.conclude(account.rid, 1).status_code == 201
    later = desk.arrive(phone=phone)
    assert desk.read(OPERATOR, f"/customer-merges/{suspected(desk, later)}")["target_customer_id"] == target.customer


def test_d_e01_legacy_mixed_proposal_can_be_supplemented_without_rewriting_history(desk, dual_role):
    phone = f"+{next(desk.phones)}"
    old, new = desk.arrive(phone=phone), desk.arrive(phone=phone)
    case = suspected(desk, new)
    real = _asset(desk.client, new.customer, "合成本人驗證", str(uuid4()))["asset_id"]
    state = desk.repo.snapshot()
    stored = state.merge_cases[desk.tenant, case]
    stored.statements.append(MergeStatement("proposal", stored.proposer_id, "old", None,
                                            [new.proof, real], datetime.now(timezone.utc)))
    stored.evidence_asset_ids.append(real)
    stored.version += 1
    desk.repo.replace_for_test(state)
    view = desk.read(OPERATOR, f"/customer-merges/{case}")
    assert view["identity_evidence_required"] and view["statements"][0]["evidence_asset_ids"] == []
    refused(desk.decide(case, "approve", version=2), 422, "identity_evidence_required")
    added = desk.merge(new.customer, old.customer, evidence=real)
    assert (added["id"], added["version"]) == (case, 3)
    assert desk.merge(new.customer, old.customer, evidence=real)["version"] == 3
    view = desk.read(OPERATOR, f"/customer-merges/{case}")
    assert not view["identity_evidence_required"]
    assert [s["evidence_asset_ids"] for s in view["statements"]] == [[], [real]]
    assert view["evidence_asset_ids"].count(real) == 1
    refused(desk.decide(case, "approve", actor=OPERATOR, version=3), 403, "maker_checker_violation")
    assert desk.decide(case, "approve", version=3, evidence=False).json()["status"] == "applied"


@pytest.mark.parametrize("reverse", [False, True], ids=["new_links_old_proof", "old_links_new_proof"])
def test_d_e01_linking_a_sign_up_proof_after_request_changes_cannot_bypass_evidence(desk, dual_role, reverse):
    phone = f"+{next(desk.phones)}"
    old, new = desk.arrive(phone=phone), desk.arrive(phone=phone)
    case = suspected(desk, new)
    read = f"/customer-merges/{case}"
    customer, account = (old, new) if reverse else (new, old)
    path = f"/customers/{customer.customer}/identity-links"
    link = {"provider": "legendflow", "verified_proof_ref": account.proof}
    with effects(desk, rejected=1, idempotency=1):
        refused(desk.send(OPERATOR, path, link, version=1), 409, "identity_link_conflict")
    held_for_identity(desk, customer.customer, case)
    with no_merge_writes(desk):
        refused(desk.decide(case, "approve", evidence=False), 422, "identity_evidence_required")

    ask = {"decision": "request_changes", "reason_code": "仍無法確認本人"}
    key = str(uuid4())
    with effects(desk, **DONE):
        asked = desk.send(SUPERVISOR, read + "/decision", ask, version=1, key=key).json()
    assert asked["status"] == "evidence_requested"
    assert desk.repo.snapshot().merge_cases[desk.tenant, case].status == "rejected"
    with no_merge_writes(desk, rejected=0):
        assert desk.send(SUPERVISOR, read + "/decision", ask, version=1, key=key).json() == asked
    with no_merge_writes(desk):
        refused(desk.send(SUPERVISOR, read + "/decision", {**ask, "decision": "approve"}, version=1, key=key),
                409, "idempotency_conflict")

    link_key = str(uuid4())
    with effects(desk, rejected=2, idempotency=2):
        for attempt in (link_key, link_key, str(uuid4())):
            link_conflict(desk, customer.customer, account.proof, key=attempt)
    held_for_identity(desk, customer.customer, case)
    with no_merge_writes(desk):
        refused(desk.send(OPERATOR, path, link, version=9), 412, "stale_version")
    with no_merge_writes(desk, rejected=0):
        refused(desk.send(REVIEWER, path, link, version=1), 403, "forbidden")
    assert suspected(desk, new) == suspected(desk, old) == case
    view = desk.read(SUPERVISOR, read)
    assert (view["status"], view["identity_evidence_required"]) == ("evidence_requested", True)
    assert [row["role"] for row in view["statements"]] == ["review"]
    with no_merge_writes(desk):
        refused(desk.decide(case, "approve", version=2, evidence=False), 409, "merge_case_already_decided")

    genuine = _asset(desk.client, new.customer, "合成本人驗證", f"合成證據 {uuid4()}")["asset_id"]
    body = {"source_customer_id": new.customer, "target_customer_id": old.customer,
            "evidence_asset_ids": [genuine], "reason_code": "網站身分驗證完成"}
    key = str(uuid4())
    with effects(desk, merge_cases=1, **DONE):
        added = desk.send(OPERATOR, "/customer-merges", body, key=key).json()
    assert added["status"] == "proposed" and added["id"] != case
    with no_merge_writes(desk, rejected=0):
        assert desk.send(OPERATOR, "/customer-merges", body, key=key).json() == added
    with no_merge_writes(desk):
        refused(desk.decide(added["id"], "approve", actor=OPERATOR, evidence=False), 403, "maker_checker_violation")
    with effects(desk, aliases=1, **DONE):
        assert desk.decide(added["id"], "approve", evidence=False).json()["status"] == "applied"
    assert desk.customer(new.customer)["id"] == old.customer
    assert desk.receipt(new.rid)["duplicate_review_case_ids"] == []


def test_d_e01_every_proposal_and_review_rejects_account_proofs(desk):
    phone = f"+{next(desk.phones)}"
    old, new, third = desk.arrive(phone=phone), desk.arrive(phone=phone), desk.signup()
    case = suspected(desk, new)
    # A new account verification for the same subject has no external_identity row of its own.
    fresh = desk.proof(subject=old.proof)
    with effects(desk, rejected=1, idempotency=1):
        link_conflict(desk, new.customer, fresh)
    genuine = _asset(desk.client, new.customer, "合成本人驗證", f"合成證據 {uuid4()}")["asset_id"]
    for proof in (old.proof, new.proof, third.proof, fresh):
        desk.world.register_asset("合成註冊驗證", asset_id=proof, content="合成註冊驗證")
        with no_merge_writes(desk):
            refused(desk.send(OPERATOR, "/customer-merges", {
                "source_customer_id": new.customer, "target_customer_id": old.customer,
                "evidence_asset_ids": [genuine, proof.upper()], "reason_code": "補交資料",
            }), 422, "sign_up_proof_not_evidence")
    assert desk.merge(new.customer, old.customer, evidence=genuine)["version"] == 2
    for decision in ("approve", "reject", "request_changes"):
        with no_merge_writes(desk):
            refused(desk.send(SUPERVISOR, f"/customer-merges/{case}/decision", {
                "decision": decision, "reason_code": "覆核附件", "evidence_asset_ids": [genuine, old.proof],
            }, version=2), 422, "sign_up_proof_not_evidence")
    with effects(desk, **DONE):
        assert desk.decide(case, "reject", version=2, evidence=False).json()["status"] == "rejected"
    assert desk.customer(new.customer)["id"] == new.customer


def test_d_n01_every_reason_stays_readable_with_its_author_and_evidence(desk):
    phone = f"+{next(desk.phones)}"
    old, new = desk.arrive(phone=phone), desk.arrive(phone=phone)
    case, proof = suspected(desk, new), _asset(desk.client, new.customer, "合成本人驗證", f"合成證據 {uuid4()}")["asset_id"]
    added = desk.merge(new.customer, old.customer, evidence=proof, reason="網站身分驗證完成")
    path = f"/customer-merges/{case}"
    assert (added["id"], added["version"]) == (case, 2) and "網站身分驗證完成" in str(desk.read(SUPERVISOR, path))
    # Sending the same again adds nothing. Another explanation without new evidence is refused, not dropped.
    with effects(desk, **DONE):
        assert desk.merge(new.customer, old.customer, evidence=proof, reason="網站身分驗證完成")["version"] == 2
    with effects(desk, rejected=1):
        refused(desk.send(OPERATOR, "/customer-merges", {
            "source_customer_id": new.customer, "target_customer_id": old.customer, "evidence_asset_ids": [proof],
            "reason_code": "另一段說明"}), 409, "evidence_already_recorded")
    done = desk.send(SUPERVISOR, path + "/decision", {
        "decision": "request_changes", "reason_code": "證件影像不清楚", "note": "請客戶重新完成網站驗證"}, version=2)
    assert done.status_code == 200, done.text
    view = desk.read(OPERATOR, path)
    proposer, reviewer = view["statements"][0]["actor_id"], view["reviewer_id"]
    assert [(row["role"], row["actor_id"], row["reason_code"], row["note"], row["evidence_asset_ids"]) for row in view["statements"]] == [
        ("proposal", proposer, "網站身分驗證完成", None, [proof]),
        ("review", reviewer, "證件影像不清楚", "請客戶重新完成網站驗證", [])]
    assert len({proposer, reviewer, view["proposer_id"]}) == 3 and all(row["recorded_at"] for row in view["statements"])
    # A new proposal keeps its own reason, and so does the decision on it.
    again = desk.merge(new.customer, old.customer, reason="重新驗證相符")["id"]
    assert desk.decide(again, "approve").status_code == 200
    assert [row["reason_code"] for row in desk.read(SUPERVISOR, f"/customer-merges/{again}")["statements"]] == ["重新驗證相符", "synthetic_review"]


def test_d_e01_the_identity_waits_for_the_new_evidence(desk):
    phone = f"+{next(desk.phones)}"
    old, new = desk.arrive(phone=phone), desk.arrive(phone=phone)
    case = suspected(desk, new)
    assert desk.decide(case, "request_changes").json()["status"] == "evidence_requested"
    # Still visible where the reviewer left it, still without a conclusion, and still blocking.
    assert suspected(desk, new) == case
    page = desk.read(OPERATOR, f"/customers/{new.customer}/360")
    assert page["identity_review"] == {"pending": True, "case_ids": [case]}
    assert desk.read(REVIEWER, f"/customers/{new.customer}/360")["identity_review"] == {"pending": True, "case_ids": []}
    assert desk.read(OPERATOR, f"/customers/{old.customer}/360")["identity_review"] == {"pending": False, "case_ids": [case]}
    desk.deliver(desk.event(new, 2))
    with effects(desk, rejected=2):
        refused(desk.conclude(new.rid, 2), 409, "identity_review_pending")
        refused(desk.apply(new.customer, "new"), 409, "identity_review_pending")
    again = desk.merge(new.customer, old.customer)
    assert suspected(desk, new) == again["id"]
    assert desk.decide(again["id"], "reject").status_code == 200
    assert desk.read(OPERATOR, f"/customers/{new.customer}/360")["identity_review"] == {"pending": False, "case_ids": []}
    assert desk.conclude(new.rid, 2).status_code == 201


@pytest.fixture
def contracted():
    """Two customers with an effective contract and a payment each, later proposed as one person.

    A shared phone would stop the second application, so the question is raised after both contracts.
    """
    desk = Desk()
    old, new = (desk.onboard(member) for member in ("member-a", "member-b"))
    assert desk.read(SUPERVISOR, "/customer-merges")["items"] == []
    case = desk.merge(new["customer_id"], old["customer_id"])
    return desk, case["id"], old, new


def test_d_e02_a_blocked_merge_leaves_both_customers_and_contracts_as_they_were(contracted):
    desk, case, old, new = contracted

    def both():
        return [(desk.customer(row["customer_id"]), desk.sources(row["customer_id"]),
                 desk.read("contract-operator", f"/contracts/{row['contract_id']}")) for row in (old, new)]

    before = both()
    assert [row[2]["state"] for row in before] == ["effective", "effective"]
    assert [row[2]["customer_id"] for row in before] == [old["customer_id"], new["customer_id"]]
    # The retention or legal-hold policy is the only published source that can stop a merge.
    policy = desk.world.service("M01", "service").evidence.blocked_merges
    view = desk.read(SUPERVISOR, f"/customer-merges/{case}")
    policy.add((desk.tenant, view["source_customer_id"], view["target_customer_id"]))
    for _ in range(2):
        with effects(desk, rejected=1):
            refused(desk.decide(case, "approve"), 409, "merge_retention_blocked")
    held = desk.read(SUPERVISOR, f"/customer-merges/{case}")
    assert held.pop("impact")["blockers"] == [*view.pop("impact")["blockers"], "merge_retention_blocked"]
    assert held == view and both() == before

    policy.clear()
    with effects(desk, **DONE):
        assert desk.decide(case, "reject").json()["status"] == "rejected"
    # Different people: the only change is that the proposed duplicate may apply again.
    after = both()
    offered, resumed = before[1][0].pop("allowed_actions"), after[1][0].pop("allowed_actions")
    assert "create_application" not in offered and resumed == sorted([*offered, "create_application"])
    assert after == before


def test_d_e02_the_review_shows_what_the_merge_affects(contracted):
    desk, case, old, new = contracted
    impact = desk.read(SUPERVISOR, f"/customer-merges/{case}")["impact"]
    assert impact["blockers"] == ["merge_ownership_unresolved"]
    for side, row in zip(impact["customers"], (new, old), strict=True):
        assert side["customer_id"] == row["customer_id"]
        assert [(item["contract_id"], item["state"]) for item in side["contracts"]] == [(row["contract_id"], "effective")]
        assert side["portfolios"] and side["consents"] and side["applications"]
        # The reviewer may not read M14. Only whether something is unsettled is shown.
        assert side["unsettled_money"] is True and not any(key in str(side) for key in ("amount", "payment_id", "currency"))
    binding = desk.world.modules.pop("M14")
    impact = desk.read(SUPERVISOR, f"/customer-merges/{case}")["impact"]
    assert impact["blockers"] == ["merge_impact_unavailable"] and impact["customers"][0]["unsettled_money"] is None
    desk.world.modules["M14"] = binding
    policy = desk.world.service("M01", "service").evidence.blocked_merges
    policy.add((desk.tenant, new["customer_id"], old["customer_id"]))
    assert "merge_retention_blocked" in desk.read(SUPERVISOR, f"/customer-merges/{case}")["impact"]["blockers"]
    policy.clear()


def test_d_e02_unassigned_contracts_stop_the_merge(contracted):
    desk, case, *_ = contracted

    def kept():
        state = desk.repo.snapshot()
        return state.customers, state.merge_cases, state.aliases, state.applications

    before, history = kept(), desk.repo.snapshot().audit_events
    with effects(desk, rejected=1):
        refused(desk.decide(case, "approve"), 409, "merge_ownership_unresolved")
    # Both customers and the case keep their versions. The refusal is added after the earlier audits.
    assert kept() == before
    *earlier, refusal = desk.repo.snapshot().audit_events
    assert earlier == history
    assert (refusal.action, refusal.result, refusal.reason_code) == (
        "m01.decide_customer_merge", "rejected", "merge_ownership_unresolved")


def test_d_e02_the_merged_contract_stays_visible_on_the_surviving_customer():
    desk = Desk()
    member, surviving = desk.onboard("member-a"), desk.signup().customer
    before = desk.sources(member["customer_id"])
    case = desk.merge(member["customer_id"], surviving)
    assert desk.decide(case["id"], "approve").status_code == 200
    # Either ID leads to the same person with everything that was signed and paid before.
    for customer in (member["customer_id"], surviving):
        assert {name: before[name] for name in before} == desk.sources(customer)
    assert desk.read("contract-operator", f"/contracts/{member['contract_id']}")["customer_id"] == member["customer_id"]
    # A source that fails for one of the records is not shown as a shorter list.
    binding = desk.world.modules.pop("M02")
    rows = {row["source"]: row for row in desk.read("internal-auditor", f"/customers/{surviving}/360")["sources"]}
    assert (rows["contracts"]["source_status"], rows["contracts"]["items"]) == ("degraded", None)
    desk.world.modules["M02"] = binding


# ---- S00.2 restricted handling ------------------------------------------------


def handled(desk, customer, actor=OPERATOR):
    return desk.read(actor, f"/customers/{customer}/360")["specialist_handling"]


def settle_aml_case(desk, application, outcome):
    """The AML officer and the supervisor conclude the case behind one application."""
    s = desk.seeder
    [case] = s.call("aml-officer", "GET", f"/aml/cases?reference={application}").body["items"]
    note = s.asset(f"restricted note {uuid4()}", content="synthetic note", classification="aml_restricted").asset_id
    opened = s.call("aml-officer", "GET", f"/aml/cases/{case['id']}")
    ready = case_action(s, case["id"], opened.etag, "escalate", note)
    return decision(s, case["id"], ready.etag, outcome, note).body["decision"]


@pytest.mark.parametrize("result", ["possible_match", "edd_required", "clear"])
def test_s00_2_only_an_unreleased_answer_shows_restricted_handling(result):
    desk = Desk()
    entry, other = desk.onboard("member-a", stop_after="screening"), desk.signup()
    customer, application = entry["customer_id"], entry["application_id"]
    # Requested and not answered: pending is only the default here.
    view = desk.read(OPERATOR, f"/applications/{application}")
    assert (view["business_clearance"], view["business_clearance_id"]) == ("pending", None)
    before = desk.read(OPERATOR, f"/customers/{customer}/360")
    assert before["specialist_handling"] is False

    evidence = post_callback(desk.seeder, entry["screening_id"], result)
    view = desk.read(OPERATOR, f"/applications/{application}")
    assert view["business_clearance_id"]
    after = desk.read(OPERATOR, f"/customers/{customer}/360")
    if result == "clear":
        assert (view["business_clearance"], after["specialist_handling"]) == ("approved", False)
        return
    assert (view["business_clearance"], after["specialist_handling"]) == ("pending", True)
    # The flag is the whole difference. The customer is not restricted, and nothing explains why.
    assert set(after) == {"customer", "sources", "identity_review", "specialist_handling"}
    assert (after["customer"], after["identity_review"]) == (before["customer"], before["identity_review"])
    assert [(row["source"], row["source_status"], row["items"]) for row in after["sources"]] == [
        (row["source"], row["source_status"], row["items"]) for row in before["sources"]]
    [case] = desk.seeder.call("aml-officer", "GET", f"/aml/cases?reference={application}").body["items"]
    for secret in (view["business_clearance_id"], entry["screening_id"], case["id"], evidence.asset_id, result, "clearance", "aml"):
        assert secret not in json.dumps(after), secret
    # Every 360 reader gets the same neutral answer, and nobody else's page changes.
    assert all(handled(desk, customer, actor) for actor in (REVIEWER, "finance-operator", "internal-auditor"))
    assert handled(desk, other.customer) is False

    assert settle_aml_case(desk, application, "approve") == "approved"
    assert handled(desk, customer) is False


def test_s00_2_restricted_handling_ends_with_the_application_and_not_with_a_refusal():
    desk = Desk()
    entry, second = (desk.onboard(member, stop_after="screening") for member in ("member-a", "member-b"))
    for row in (entry, second):
        post_callback(desk.seeder, row["screening_id"], "possible_match")
    # The unit refuses the release. The application is still open, so the notice stays and says no more than before.
    assert settle_aml_case(desk, second["application_id"], "deny") == "denied"
    assert handled(desk, second["customer_id"]) is True
    desk.decided(second["application_id"], "reject")
    assert desk.read(OPERATOR, f"/applications/{second['application_id']}")["state"] == "rejected"
    assert handled(desk, second["customer_id"]) is False

    version = desk.read(OPERATOR, f"/applications/{entry['application_id']}")["version"]
    assert desk.withdraw(entry["application_id"], version).status_code == 200
    assert handled(desk, entry["customer_id"]) is False


def test_s00_2_restricted_handling_follows_a_merged_customer():
    desk = Desk()
    entry, surviving = desk.onboard("member-a", stop_after="screening"), desk.signup().customer
    post_callback(desk.seeder, entry["screening_id"], "edd_required")
    assert (handled(desk, entry["customer_id"]), handled(desk, surviving)) == (True, False)
    case = desk.merge(entry["customer_id"], surviving)
    assert desk.decide(case["id"], "approve").status_code == 200
    # The application keeps the customer it was made for. Either ID leads to the same person.
    assert desk.read(OPERATOR, f"/applications/{entry['application_id']}")["customer_id"] == entry["customer_id"]
    assert (handled(desk, entry["customer_id"]), handled(desk, surviving)) == (True, True)
    assert settle_aml_case(desk, entry["application_id"], "approve") == "approved"
    assert (handled(desk, entry["customer_id"]), handled(desk, surviving)) == (False, False)
