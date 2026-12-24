"""UC-01-A to D through the mounted HTTP routes: normal, refused and recovered cases.

Every state change is a request to the composed application. The store is only read, to count
what each request wrote. LegendFlow, the identity provider and the object store are synthetic.

A ``product_gap`` case states what the design requires and is expected to fail today. It only
counts as that gap when ``required`` reports it. Any other error, or an unexpected pass, fails
the suite. The gaps are explained in ux5-profile-subflow-behavior.md.
"""
from contextlib import contextmanager
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from hashlib import sha256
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

    def arrive(self, **contact):
        """A new website account whose first submission is also its first contact with M01."""
        proof = self.proof(**contact)
        site = SimpleNamespace(proof=proof, customer=None, rid=str(uuid4()),
                               answer=_asset(self.client, None, "合成問卷", f"合成原始答案 {proof}"),
                               file=_asset(self.client, None, "合成附件", f"合成原始附件 {proof}"))
        site.customer = self.deliver(self.event(site))["customer_id"]
        return site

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


@product_gap("G6", "沒有轉同步調查的操作，也沒有技術子工作")
def test_b_n01_gap_a_missing_copy_can_be_sent_to_a_sync_investigation(desk):
    site = desk.signup()
    desk.deliver(desk.event(site, **missing()[1]))
    offered = {action for actor in (OPERATOR, SUPERVISOR, "platform-admin")
               for action in desk.receipt(site.rid, actor)["allowed_actions"]}
    required(offered - {"request_legendflow_correction"}, offered)


@product_gap("G7", "原檔修復後，同一版本不會重新驗證")
def test_b_n01_gap_the_same_version_is_checked_again_after_the_repair(desk):
    site = desk.signup()
    ref, files = missing()
    event = desk.event(site, **files)
    desk.deliver(event)
    desk.world.register_asset("合成原檔還原", asset_id=ref, content="合成原檔")
    desk.deliver(event)
    state = desk.receipt(site.rid)["state"]
    required(state == "validated", state)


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


@product_gap("G8", "附件沒有大小欄位，恢復後只能驗雜湊與版本")
def test_b_e01_gap_the_recovered_file_size_is_verified(desk):
    site = desk.signup()
    _, files = missing(size_bytes=9)
    response = desk.send(ADAPTER, INGRESS, desk.event(site, **files))
    required(response.status_code == 202, response.text)


@product_gap("G9", "來源同步失敗時，伺服器仍接受向客戶要求更正")
def test_b_e01_gap_the_customer_is_not_asked_while_the_source_is_unknown(desk):
    site = desk.signup()
    desk.deliver(desk.event(site, 1, "sync_failed"))
    response = desk.correct(site.rid, 1)
    required(response.status_code == 409, (response.status_code, response.json().get("state")))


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


@product_gap("G10", "本地缺檔與源檔損壞的狀態完全相同，無法分流")
def test_b_e02_gap_a_missing_copy_is_told_apart_from_a_broken_source(desk):
    def shown(**changes):
        site = desk.signup()
        desk.deliver(desk.event(site, **missing(**changes)[1]))
        view, [item] = desk.receipt(site.rid), desk.work(site.rid)
        return (view["state"], view["reason_code"], view["inconsistency_codes"], view["allowed_actions"],
                [row["state"] for row in view["attachments"]], item["reason"], item["next_step"])

    local, source = shown(), shown(readable=False)
    required(local != source, local)


# ---- UC-01-C ----------------------------------------------------------------


def contradictory(desk, site, version=1):
    """The website's answers do not match the hash it declared for them."""
    return desk.event(site, version, answer_sha256=f"{version}" * 64)


def test_c_n01_one_request_covers_the_case_until_a_corrected_version_is_verified(desk):
    site = desk.signup()
    desk.deliver(contradictory(desk, site))
    view = desk.receipt(site.rid)
    assert (view["state"], view["inconsistency_codes"]) == ("data_inconsistent", ["answer_sha256_mismatch"])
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
        refused(desk.correct(site.rid, 1, fields=["consents"], reason="另一部門要求"), 409, "correction_already_open")

    # A new version is not accepted merely because it arrived.
    assert desk.deliver(contradictory(desk, site, 2))["state"] == "data_inconsistent"
    with effects(desk, registrations=1, **DONE):
        assert desk.deliver(desk.event(site, 3))["state"] == "validated"
    assert desk.stored(site.rid)[1] == original
    [entry] = desk.receipt(site.rid)["open_corrections"]
    assert entry["original_registration_version"] == 1 and entry["request"]["id"] == asked.json()["id"]


@product_gap("G11", "新版已釐清仍不能結案，舊要求一直阻擋後續操作")
def test_c_n01_gap_a_resolved_request_can_be_closed(desk):
    site = desk.signup()
    desk.deliver(contradictory(desk, site))
    assert desk.correct(site.rid, 1).status_code == 202
    desk.deliver(desk.event(site, 2))
    view = desk.receipt(site.rid)
    required(not view["open_corrections"] or view["allowed_actions"], (view["state"], view["allowed_actions"]))


@product_gap("G12", "伺服器不核對更正欄位是否存在於原始答案")
def test_c_n01_gap_only_an_item_of_the_original_answers_can_be_selected(desk):
    site = desk.signup()
    desk.deliver(contradictory(desk, site))
    response = desk.correct(site.rid, 1, fields=["no_such_question"])
    required(response.status_code == 422, (response.status_code, response.json().get("requested_fields")))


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
    assert (before["state"], len(before["open_corrections"])) == ("data_inconsistent", 1)

    assert desk.deliver(desk.event(site, 2))["state"] == "validated"
    assert desk.read("service-supervisor", f"/service-cases/{case['id']}")["id"] == case["id"]


@product_gap("G13", "收件與工作項目看不到客戶已回覆訊息")
def test_c_e01_gap_the_reply_is_shown_with_the_original_request(desk):
    site = desk.signup()
    desk.deliver(contradictory(desk, site))
    assert desk.correct(site.rid, 1).status_code == 202
    before = desk.receipt(site.rid), desk.work(site.rid)
    message(desk, site)
    after = desk.receipt(site.rid), desk.work(site.rid)
    required(after != before, after[1])


@product_gap("G14", "原更正要求不能補充說明")
def test_c_e01_gap_the_original_request_can_be_supplemented(desk):
    site = desk.signup()
    desk.deliver(contradictory(desk, site))
    assert desk.correct(site.rid, 1).status_code == 202
    message(desk, site)
    response = desk.correct(site.rid, 1, reason="請改問卷第三題的日期，不是文件日期")
    required(response.status_code == 202, response.json().get("code"))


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


@product_gap("G15", "取消申辦後，該次申辦的更正追蹤沒有停止")
def test_c_e02_gap_cancelling_stops_the_correction_follow_up(desk):
    _, site, second = cancelling(desk)
    done = desk.send(OPERATOR, f"/applications/{second['id']}/withdrawal", {"reason_code": "customer_cancelled"}, version=1)
    assert done.status_code == 200, done.text
    still_open = desk.receipt(site.rid)["open_corrections"]
    required(not still_open, [row["request"]["state"] for row in still_open])


@product_gap("G16", "取消原因已保存，但申辦讀取不回傳")
def test_c_e02_gap_the_cancellation_reason_can_be_read_back(desk):
    second = desk.apply(desk.signup().customer).json()
    done = desk.send(OPERATOR, f"/applications/{second['id']}/withdrawal", {"reason_code": "customer_cancelled"}, version=1)
    assert done.status_code == 200, done.text
    view = desk.read(OPERATOR, f"/applications/{second['id']}")
    required("customer_cancelled" in str(view), sorted(view))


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


@product_gap("G17", "對系統已提示的配對，申請人補的證據被捨棄，且可自行核准")
def test_d_n01_gap_the_proposer_of_a_suspected_pair_cannot_approve_it(desk, dual_role):
    phone = f"+{next(desk.phones)}"
    old, new = desk.arrive(phone=phone), desk.arrive(phone=phone)
    case = desk.merge(new.customer, old.customer)
    assert case["id"] == suspected(desk, new)
    response = desk.decide(case["id"], "approve", actor=OPERATOR)
    required(response.status_code == 403, (response.status_code, response.json().get("status")))


@product_gap("G18", "關聯後，原網站帳號的新收件仍掛在已停用的客戶")
def test_d_n01_gap_later_submissions_reach_the_surviving_customer(desk):
    old, new = desk.signup(), desk.signup()
    desk.deliver(desk.event(new))
    case = desk.merge(new.customer, old.customer)
    assert desk.decide(case["id"], "approve").status_code == 200
    event = desk.event(new, 2)
    del event["customer_id"]
    saved = desk.deliver(event)
    required(saved["customer_id"] == old.customer, {"saved": saved["customer_id"], "surviving": old.customer})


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


@product_gap("G20", "沒有任何本人驗證依據也能核准合併")
def test_d_e01_gap_an_approval_needs_identity_evidence(desk):
    phone = f"+{next(desk.phones)}"
    desk.arrive(phone=phone)
    case = suspected(desk, desk.arrive(phone=phone))
    response = desk.decide(case, "approve", evidence=False)
    required(response.status_code in {409, 422}, (response.status_code, response.json().get("status")))


@product_gap("G21", "要求補證會直接結束原案，沒有待釐清狀態")
def test_d_e01_gap_the_original_case_waits_for_the_new_evidence(desk):
    phone = f"+{next(desk.phones)}"
    desk.arrive(phone=phone)
    case = suspected(desk, desk.arrive(phone=phone))
    done = desk.decide(case, "request_changes")
    assert done.status_code == 200, done.text
    required(done.json()["status"] != "rejected", done.json()["status"])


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
    assert desk.read(SUPERVISOR, f"/customer-merges/{case}") == view and both() == before

    policy.clear()
    with effects(desk, **DONE):
        assert desk.decide(case, "reject").json()["status"] == "rejected"
    # Different people: the only change is that the proposed duplicate may apply again.
    after = both()
    offered, resumed = before[1][0].pop("allowed_actions"), after[1][0].pop("allowed_actions")
    assert "create_application" not in offered and resumed == sorted([*offered, "create_application"])
    assert after == before


@product_gap("G22", "覆核案沒有契約、款項、授權與權益影響表")
def test_d_e02_gap_the_review_shows_the_affected_contracts(contracted):
    desk, case, old, new = contracted
    view = desk.read(SUPERVISOR, f"/customer-merges/{case}")
    required(all(row["contract_id"] in str(view) for row in (old, new)), sorted(view))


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


@product_gap("G24", "合併後，被併客戶的生效契約從客戶 360 消失")
def test_d_e02_gap_the_merged_contract_stays_visible_on_the_surviving_customer():
    desk = Desk()
    member, surviving = desk.onboard("member-a"), desk.signup().customer
    case = desk.merge(member["customer_id"], surviving)
    assert desk.decide(case["id"], "approve").status_code == 200
    contracts = desk.sources(member["customer_id"])["contracts"]
    assert desk.read("contract-operator", f"/contracts/{member['contract_id']}")["state"] == "effective"
    required(member["contract_id"] in str(contracts), contracts)
