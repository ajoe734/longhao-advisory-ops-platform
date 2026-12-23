"""UC-01-A to D through the mounted HTTP routes: normal, refused and recovered cases.

Every state change is a request to the composed application. The store is only read, to count
what each request wrote. LegendFlow, the identity provider and the object store are synthetic.

A ``product_gap`` case states what the design requires and is expected to fail today. It only
counts as that gap when ``required`` reports it. Any other error, or an unexpected pass, fails
the suite. The gaps are explained in ux5-profile-subflow-behavior.md.
"""
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from longhao_platform.app import PlatformRuntime
from longhao_platform.http import create_app
from longhao_platform.synthetic_seed import Seeder, _consent, onboard_customer, seed_configuration
from longhao_platform.synthetic_world import existing_world
from modules.customer_identity_application.ports import VerifiedIdentity
from qa.test_ux_v4_profile import _asset, _create_linked_customer, _registration, auth


ADAPTER, OPERATOR, SUPERVISOR, REVIEWER = "legendflow-adapter", "cms-operator", "cms-supervisor", "kyc-reviewer"
INGRESS = "/webhooks/legendflow/registrations"
OPEN = {"X-Include-Open-Corrections": "true"}
ROWS = {
    "M01": ("customers", "identities", "applications", "registrations", "correction_requests", "merge_cases",
            "aliases", "jobs", "outbox", "idempotency"),
    "M03": ("submissions", "documents", "assessments", "outbox", "idempotency"),
}


class GapObserved(Exception):
    """The product does not yet do what the design requires."""


def product_gap(number, reason):
    return pytest.mark.xfail(strict=True, raises=GapObserved, reason=f"{number} {reason}")


def required(met, actual):
    if not met:
        raise GapObserved(actual)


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

    def event(self, site, version=1, state="submitted", **changes):
        kwargs = {"answer": site.answer, "attachment": site.file} if state == "submitted" else {}
        return {**_registration(site.rid, version, state, proof_ref=site.proof, customer_id=site.customer, **kwargs),
                **changes}

    def onboard(self, member, phone=None, **options):
        """A member's application, contract and payment, created by the published seed commands."""
        if not hasattr(self, "package"):
            self.package = seed_configuration(self.seeder)
        return onboard_customer(self.seeder, self.package, member, f"合成客戶 {member}",
                                phone or f"+{next(self.phones)}", **options)

    def correct(self, rid, version, *, actor=OPERATOR, fields=("answers_version",), reason="請回網站更正合成項目", key=None):
        return self.send(actor, f"/legendflow/registrations/{rid}/correction-requests",
                         {"requested_fields": list(fields), "reason_code": reason}, version=version, key=key)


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
    assert (response.status_code, response.json()["code"]) == (status, code), response.text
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


@product_gap("G1", "沒有完成本次核對的操作")
def test_a_n01_gap_a_reviewer_can_complete_the_required_check(desk):
    site = desk.signup()
    desk.deliver(desk.event(site))
    readers = (OPERATOR, SUPERVISOR, REVIEWER, "suitability-reviewer")
    offered = {action for actor in readers for action in desk.receipt(site.rid, actor)["allowed_actions"]}
    required(offered - {"request_legendflow_correction"}, offered)


@product_gap("G2", "核對後沒有綁定收件版本的有效 Profile 結論")
def test_a_n01_gap_the_customer_profile_cites_the_checked_version(desk):
    site = desk.signup()
    desk.deliver(desk.event(site))
    profile = desk.sources(site.customer)["profile"]
    required(site.rid in str(profile), profile)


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
        for _ in range(2):
            with effects(desk, rejected=1):
                refused(desk.send(ADAPTER, INGRESS, conflict), 409, code)
            assert desk.repo.snapshot().audit_events[-1].reason_code == code
    assert desk.stored(site.rid) == kept and desk.receipt(site.rid) == shown

    # A verifiable new version passes the same checks. The first original stays as it was.
    with effects(desk, registrations=1, **DONE):
        saved = desk.deliver(desk.event(site, 2, **changed))
    assert (saved["state"], saved["version"], saved["answer_sha256"]) == ("validated", 2, other["sha256"])
    assert desk.stored(site.rid)[1] == kept[1]


@product_gap("G3", "衝突內容沒有保留，也沒有待釐清工作")
def test_a_e01_gap_the_conflict_is_kept_for_clarification(desk):
    site = desk.signup()
    event = desk.event(site)
    desk.deliver(event)

    def visible():
        return desk.receipt(site.rid), desk.work(site.rid), desk.work(site.rid, "platform-admin")

    before = visible()
    refused(desk.send(ADAPTER, INGRESS, {**event, "answer_sha256": "b" * 64}), 409, "registration_event_payload_mismatch")
    required(visible() != before, before[1])


def test_a_e02_a_request_prepared_on_the_old_version_is_void(desk):
    site = desk.signup()
    desk.deliver(desk.event(site, answer_sha256="a" * 64))
    seen = desk.receipt(site.rid)
    assert (seen["state"], seen["version"]) == ("data_inconsistent", 1)
    desk.deliver(desk.event(site, 2, answer_sha256="b" * 64))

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
    refused(desk.send(OPERATOR, decide, ruling, version=new["version"]), 403, "forbidden")
    key = str(uuid4())
    with effects(desk, "M03", outbox=1, **DONE):
        done = desk.send(REVIEWER, decide, ruling, version=new["version"], key=key)
    assert (done.json()["state"], done.json()["version"]) == ("approved", new["version"] + 1), done.text
    with effects(desk, "M03"):
        assert desk.send(REVIEWER, decide, ruling, version=new["version"], key=key).json() == done.json()
    states = {row["submission_id"]: row["state"] for row in desk.sources(member["customer_id"])["profile"]}
    assert states == {old["id"]: "submitted", new["id"]: "approved"}


@product_gap("G4", "網站資料改版後，原核准結論沒有待重審標記")
def test_a_e02_gap_an_approved_conclusion_is_flagged_when_the_answers_change(desk):
    member = desk.onboard("member-b")
    site = desk.signup(subject="synthetic:member-b")
    assert site.customer == member["customer_id"]
    desk.deliver(desk.event(site))
    before = desk.sources(site.customer)["profile"]
    assert {row["state"] for row in before} == {"approved", "suitable"}
    changed = _asset(desk.client, site.customer, "合成新版問卷", "合成新版答案")
    desk.deliver(desk.event(site, 2, answer_snapshot_asset_id=changed["asset_id"], answer_sha256=changed["sha256"]))
    after = desk.sources(site.customer)["profile"]
    required(after != before, after)


@product_gap("G5", "新版到達後，舊版收件無法讀回比較")
def test_a_e02_gap_the_previous_version_can_be_read_for_comparison(desk):
    site = desk.signup()
    first = desk.deliver(desk.event(site))
    changed = _asset(desk.client, site.customer, "合成新版問卷", "合成新版答案")
    desk.deliver(desk.event(site, 2, answer_snapshot_asset_id=changed["asset_id"], answer_sha256=changed["sha256"]))
    page = desk.read(OPERATOR, f"/legendflow/registrations?customer_id={site.customer}")
    view = desk.receipt(site.rid)
    required(first["answer_sha256"] in str((page, view)), view["version"])
