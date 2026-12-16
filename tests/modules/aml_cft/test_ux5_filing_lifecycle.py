"""UX5-AML-DEV-3. Synthetic staff, evidence and provider. Real M04 commands."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from hashlib import sha256
import json
from pathlib import Path
from threading import Event
from uuid import uuid4

from jsonschema import Draft202012Validator, FormatChecker
import pytest

from modules.aml_cft.domain import DomainError, FilingReceipt
from modules.aml_cft.service import AmlCftService

from conftest import (
    APPLICATION_A, EVIDENCE_1, EVIDENCE_2, OTHER_TENANT, TENANT,
    screening_callback, screening_request, webhook_headers,
)


CONTENT = " 合成申報依據\r\n事實 A\n"
DRAFT = {"action": "draft", "content": CONTENT, "restricted_evidence_ids": [EVIDENCE_2]}


@pytest.fixture
def case_id(m04, officer, adapter):
    m04["evidence"].add(TENANT, EVIDENCE_2, restricted_preview="合成附件")
    service = m04["service"]
    screening = service.start_aml_screening(officer, screening_request(), idempotency_key="screen-ux5")
    service.receive_aml_screening(
        adapter, screening_callback(screening.data["id"], "possible_match", event_id=str(uuid4())),
        idempotency_key="callback-ux5", **webhook_headers(),
    )
    return service.list_aml_cases(officer).data["items"][0]["id"]


def test_historical_reference_is_only_a_case_action(m04, case_id, officer):
    service = m04["service"]
    before = m04["repository"].snapshot()
    service.add_aml_case_action(
        officer, case_id,
        {"action": "record_filing_reference", "reason_code": "synthetic", "restricted_note_asset_id": EVIDENCE_1},
        expected_version=1, idempotency_key="history-1",
    )
    history = m04["repository"].snapshot()
    assert [row.action_code for row in history.case_actions.values()] == ["record_filing_reference"]
    assert history.clearances == before.clearances
    assert len(history.audit_events) == len(before.audit_events) + 1
    assert len(history.outbox) == len(before.outbox) + 1
    draft = service.command_aml_filing(officer, case_id, DRAFT, expected_version=2, idempotency_key="filing-1")
    assert draft.data["revision"] == 1 and draft.data["state"] == "draft"
    assert draft.data["receipt"] is None


class SyntheticChannel:
    is_fake = True
    name = "synthetic-channel"

    def __init__(self, repository):
        self.repository = repository
        self.submissions = []
        self.accepted = {}
        self.lookups = []
        self.outcome = "accepted"
        self.lose_response = False
        self.unknown = False

    def submit(self, intent, document):
        # Observe the committed repository from the provider boundary.
        stored = self.repository.snapshot()
        row = stored.filings[(intent.tenant_id, document.case_id)][-1]
        assert (row.intent, row.document, row.state) == (intent, document, "pending")
        assert stored.audit_events[-1].action == "m04.submit_aml_filing"
        assert list(stored.outbox.values())[-1].aggregate_version == row.case_version
        assert any(r.response_value.get("submission_id") == intent.submission_id for r in stored.idempotency.values())
        self.submissions.append((intent, document))
        key = (intent.tenant_id, intent.submission_id)
        assert key not in self.accepted
        self.accepted[key] = FilingReceipt(
            intent.tenant_id, intent.submission_id, self.name, intent.approval_sha256,
            f"synthetic-proof-{len(self.submissions)}", self.outcome,
        )
        if self.lose_response:
            raise TimeoutError("synthetic transport failure after acceptance")
        return self.accepted[key]

    def lookup(self, tenant_id, submission_id):
        self.lookups.append((tenant_id, submission_id))
        if self.unknown:
            return None
        return self.accepted.get((tenant_id, submission_id))


def decision(draft, action="approve"):
    return {
        "action": action, "revision": draft.data["revision"],
        "document_sha256": draft.data["document_sha256"], "reason": "合成核決理由",
    }


def submit(approved):
    return {
        "action": "submit", "revision": approved.data["revision"],
        "approval_sha256": approved.data["approval_sha256"],
    }


class Scenario:
    def __init__(self, m04, case_id, officer, supervisor):
        self.m04 = m04
        self.case = case_id
        self.scope = TENANT, case_id
        self.officer = officer
        self.supervisor = supervisor
        self.repo = m04["repository"]
        self.provider = SyntheticChannel(self.repo)
        self.before = self.repo.snapshot()
        self.restart()

    def restart(self):
        self.service = AmlCftService(
            self.repo, self.m04["provider"], self.m04["evidence"], self.m04["application_access"],
            filing_provider=self.provider, clock=self.m04["clock"],
        )

    def command(self, actor, body, version, key):
        return self.service.command_aml_filing(
            actor, self.case, body, expected_version=version, idempotency_key=key,
        )

    def approved(self):
        draft = self.command(self.officer, DRAFT, 1, "draft-01")
        return self.command(self.supervisor, decision(draft), 2, "review-1")

    def deny(self, status, actor, body, version, key, *, code=None):
        before = self.repo.snapshot()
        calls = len(self.provider.submissions), len(self.provider.accepted), len(self.provider.lookups)
        with pytest.raises(DomainError) as error:
            self.command(actor, body, version, key)
        assert error.value.status == status
        if code:
            assert error.value.code == code
        assert CONTENT not in str(error.value) and "synthetic-proof" not in str(error.value)
        after = self.repo.snapshot()
        audit = after.audit_events.pop()
        assert audit.result == "rejected" and audit.reason_code == error.value.code
        assert audit.aggregate_id is None and audit.tenant_id == actor.tenant_id
        assert before == after
        assert calls == (len(self.provider.submissions), len(self.provider.accepted), len(self.provider.lookups))

    def check(self, states, writes, accepted, *, rejected=0, reads=0, receipts=0, lookups=0):
        now = self.repo.snapshot()
        assert [row.state for row in now.filings.get(self.scope, [])] == states
        assert len(now.filing_receipts) == receipts
        assert len(self.provider.submissions) == len(self.provider.accepted) == accepted
        assert len(self.provider.lookups) == lookups
        assert now.clearances == self.before.clearances
        assert now.clearance_by_application == self.before.clearance_by_application
        assert now.cases[self.scope].state == self.before.cases[self.scope].state
        assert now.cases[self.scope].version == 1 + writes
        assert len(now.idempotency) == len(self.before.idempotency) + writes
        audits = now.audit_events[len(self.before.audit_events):]
        assert len(audits) == writes + rejected + reads
        assert sum(a.result == "rejected" for a in audits) == rejected
        events = list(now.outbox.values())[len(self.before.outbox):]
        assert len(events) == writes
        assert [e.aggregate_version for e in events] == list(range(2, writes + 2))
        assert all(e.event_type == "aml.case_changed" and e.classification == "aml_restricted" for e in events)
        return now.filings.get(self.scope, [])


@pytest.fixture
def flow(m04, case_id, officer, supervisor):
    return Scenario(m04, case_id, officer, supervisor)


def test_exact_document_separate_reviewer_and_no_implicit_clearance(flow, officer, supervisor, sales, company_acceptor):
    draft = flow.command(officer, DRAFT, 1, "draft-01")
    first, = flow.check(["draft"], 1, 0)
    assert first.document.content == CONTENT
    assert first.document.evidence == ((EVIDENCE_2, sha256("合成附件".encode()).hexdigest()),)
    assert first.document.maker_id == officer.actor_id
    flow.deny(403, replace(officer, roles=supervisor.roles | officer.roles), decision(draft), 2, "self-001",
              code="maker_checker_violation")
    flow.deny(409, officer, {"action": "submit", "revision": 1, "approval_sha256": "a" * 64}, 2, "early-01")
    flow.deny(409, supervisor, {**decision(draft), "document_sha256": "a" * 64}, 2, "bad-doc1")
    approved = flow.command(supervisor, decision(draft), 2, "review-1")
    flow.deny(409, officer, {**submit(approved), "approval_sha256": "b" * 64}, 3, "bad-app1")
    result = flow.command(officer, submit(approved), 3, "submit-1")
    assert result.status == 200 and result.etag == '"5"'
    row, = flow.check(["accepted"], 4, 1, rejected=4, receipts=1)
    assert row.document == first.document
    assert row.decision.reviewer_id == supervisor.actor_id
    assert row.decision.document_sha256 == draft.data["document_sha256"]
    assert row.intent.approval_sha256 == row.decision.digest == approved.data["approval_sha256"]
    assert flow.provider.submissions == [(row.intent, first.document)]
    assert flow.service.list_aml_check_statuses(sales).data["items"][0]["status"] == "pending"
    assert flow.service.get_business_clearance(company_acceptor, APPLICATION_A).data["decision"] == "pending"
    generic = flow.service.get_aml_case(officer, flow.case).data
    assert "synthetic-proof" not in str(generic) and "合成申報" not in json.dumps(generic, ensure_ascii=False)
    history = flow.service.get_aml_filing(supervisor, flow.case)
    assert history.data["revisions"][0]["document"]["content"] == CONTENT
    assert history.data["revisions"][0]["receipt"] == result.data["receipt"]
    flow.check(["accepted"], 4, 1, rejected=4, reads=4, receipts=1)


def test_review_return_revision_cas_and_same_key_changed_body(flow, officer, supervisor):
    flow.deny(428, officer, DRAFT, None, "missing1")
    draft = flow.command(officer, DRAFT, 1, "draft-01")
    replay = flow.command(officer, DRAFT, 1, "draft-01")
    assert replay.idempotency_replayed and replay.data == draft.data and replay.etag == draft.etag
    revised = {**DRAFT, "content": CONTENT.strip()}
    flow.deny(409, officer, revised, 1, "draft-01", code="idempotency_conflict")
    flow.deny(412, supervisor, decision(draft), 1, "stale-01")
    flow.command(supervisor, decision(draft, "return"), 2, "return-1")
    flow.deny(409, supervisor, decision(draft), 3, "review-1")
    second = flow.command(officer, revised, 3, "draft-02")
    flow.deny(409, supervisor, decision(draft), 4, "review-1")
    approved = flow.command(supervisor, decision(second), 4, "review-2")
    third = flow.command(officer, DRAFT, 5, "draft-03")
    flow.deny(412, officer, submit(approved), 5, "submit-2")
    flow.deny(409, officer, {**submit(approved), "revision": 3}, 6, "submit-3")
    rows = flow.check(["returned", "approved", "draft"], 5, 0, rejected=7)
    assert rows[0].decision.reason == "合成核決理由"
    assert [r.document.content for r in rows] == [CONTENT, CONTENT.strip(), CONTENT]
    assert len({r.document.digest for r in rows}) == 3
    current = flow.command(supervisor, decision(third), 6, "review-3")
    flow.command(officer, submit(current), 7, "submit-3")
    flow.check(["returned", "approved", "accepted"], 8, 1, rejected=7, receipts=1)


def test_full_asset_drift_and_non_case_references(flow, officer, supervisor):
    store = flow.m04["evidence"]
    store.add(TENANT, EVIDENCE_1, restricted_preview="其他合成證據")
    store.add(TENANT, EVIDENCE_2, restricted_preview="x" * 4000 + "A")
    flow.deny(422, officer, {**DRAFT, "restricted_evidence_ids": [EVIDENCE_1]}, 1, "other-01")
    draft = flow.command(officer, DRAFT, 1, "draft-01")
    store.add(TENANT, EVIDENCE_2, restricted_preview="x" * 4000 + "B")
    flow.deny(409, supervisor, decision(draft), 2, "review-1", code="filing_evidence_changed")
    next_draft = flow.command(officer, DRAFT, 2, "draft-02")
    approved = flow.command(supervisor, decision(next_draft), 3, "review-2")
    store.add(TENANT, EVIDENCE_2, restricted_preview="x" * 4000 + "C")
    flow.deny(409, officer, submit(approved), 4, "submit-2", code="filing_evidence_changed")
    store.add(TENANT, EVIDENCE_2)
    flow.deny(422, officer, submit(approved), 4, "submit-2", code="invalid_filing_evidence")
    rows = flow.check(["draft", "approved"], 3, 0, rejected=4)
    assert rows[0].document.evidence != rows[1].document.evidence


def test_lost_response_unknown_restart_and_only_original_lookup(flow, officer, officer_b):
    body = submit(flow.approved())
    flow.provider.lose_response = True
    pending = flow.command(officer, body, 3, "submit-1")
    assert pending.status == 202 and pending.data["receipt"] is None
    original, = flow.check(["pending"], 3, 1)
    identity = (TENANT, original.intent.submission_id)
    flow.restart()
    flow.provider.unknown = True
    again = flow.command(officer, body, 3, "submit-1")
    assert again.idempotency_replayed and again.data == pending.data and again.etag == pending.etag
    flow.deny(409, officer, body, 4, "submit-2", code="filing_locked")
    flow.deny(409, officer_b, body, 4, "submit-1", code="filing_locked")
    flow.deny(409, officer, DRAFT, 4, "redraft1", code="filing_locked")
    flow.deny(409, officer, {**DRAFT, "action": "correct", "correction_of": 1}, 4, "correct1")
    flow.deny(409, officer, {**body, "approval_sha256": "d" * 64}, 3, "submit-1", code="idempotency_conflict")
    flow.deny(409, officer, body, 4, "submit-1", code="idempotency_conflict")
    assert flow.check(["pending"], 3, 1, rejected=6, lookups=1) == [original]

    # A historical note while waiting cannot settle the original or prevent its recovery.
    flow.service.add_aml_case_action(
        officer, flow.case,
        {"action": "record_filing_reference", "reason_code": "historical", "restricted_note_asset_id": EVIDENCE_1},
        expected_version=4, idempotency_key="history-2",
    )
    assert flow.command(officer, body, 3, "submit-1").status == 202
    assert flow.check(["pending"], 4, 1, rejected=6, lookups=2) == [original]
    flow.provider.unknown = False
    confirmed = flow.command(officer, body, 3, "submit-1")
    assert confirmed.status == 200 and confirmed.idempotency_replayed and confirmed.etag == '"6"'
    flow.restart()
    assert flow.command(officer, body, 3, "submit-1") == confirmed
    assert flow.provider.lookups == [identity] * 3
    row, = flow.check(["accepted"], 5, 1, rejected=6, receipts=1, lookups=3)
    assert row.receipt == flow.provider.accepted[identity] and row.intent == original.intent


@pytest.mark.parametrize("change", [
    {"tenant_id": OTHER_TENANT}, {"provider": "other"}, {"submission_id": "other"},
    {"approval_sha256": "d" * 64}, {"receipt_id": " "}, {"outcome": "unknown"},
])
def test_mismatched_or_unknown_proof_never_settles(flow, officer, change):
    body = submit(flow.approved())
    flow.provider.lose_response = True
    pending = flow.command(officer, body, 3, "submit-1")
    identity = TENANT, pending.data["submission_id"]
    proof = flow.provider.accepted[identity]
    flow.provider.accepted[identity] = replace(proof, **change)
    unknown = flow.command(officer, body, 3, "submit-1")
    assert unknown.status == 202 and unknown.data == pending.data
    flow.check(["pending"], 3, 1, lookups=1)
    flow.provider.accepted[identity] = proof
    assert flow.command(officer, body, 3, "submit-1").status == 200
    flow.check(["accepted"], 4, 1, receipts=1, lookups=2)


def test_correction_reapproval_original_history_and_duplicate_receipt(flow, officer, supervisor):
    original_body = submit(flow.approved())
    flow.provider.outcome = "correction_required"
    response = flow.command(officer, original_body, 3, "submit-1")
    original, = flow.check(["correction_required"], 4, 1, receipts=1)
    flow.deny(409, officer, DRAFT, 5, "redraft1")
    correction = {**DRAFT, "action": "correct", "correction_of": 1}
    flow.deny(409, officer, correction, 5, "correct1", code="unchanged_correction")
    correction["content"] = " 合成補正一 "
    flow.deny(409, officer, {**correction, "correction_of": 2}, 5, "correct1")
    flow.command(officer, correction, 5, "correct1")
    draft = flow.command(officer, {**DRAFT, "content": " 合成補正二\n"}, 6, "draft-03")
    flow.deny(409, officer, {**original_body, "revision": 3}, 7, "submit-3")
    approved = flow.command(supervisor, decision(draft), 7, "review-3")
    flow.provider.outcome = "accepted"
    flow.provider.lose_response = True
    pending = flow.command(officer, submit(approved), 8, "submit-3")
    key = TENANT, pending.data["submission_id"]
    proof = flow.provider.accepted[key]
    flow.provider.accepted[key] = replace(proof, receipt_id=original.receipt.receipt_id)
    with pytest.raises(DomainError, match="receipt already recorded") as duplicate:
        flow.command(officer, submit(approved), 8, "submit-3")
    assert duplicate.value.status == 409 and duplicate.value.code == "duplicate_filing_receipt"
    rows = flow.check(["correction_required", "draft", "pending"], 8, 2, rejected=5, receipts=1, lookups=1)
    assert rows[0] == original
    flow.provider.accepted[key] = proof
    flow.command(officer, submit(approved), 8, "submit-3")
    assert flow.command(officer, original_body, 3, "submit-1").data == response.data
    rows = flow.check(["correction_required", "draft", "accepted"], 9, 2, rejected=5, receipts=2, lookups=2)
    assert rows[0] == original and rows[2].receipt == proof
    assert [r.document.content for r in rows] == [CONTENT, " 合成補正一 ", " 合成補正二\n"]
    assert all(r.document.correction_of == 1 and r.document.original_receipt_id == original.receipt.receipt_id
               and r.document.evidence == original.document.evidence for r in rows[1:])
    assert flow.provider.submissions[-1][1] == rows[2].document


@pytest.mark.parametrize("pending", [True, False])
def test_authorization_precedes_replay_read_and_lookup(flow, officer, supervisor, pending):
    body = submit(flow.approved())
    flow.provider.lose_response = pending
    flow.command(officer, body, 3, "submit-1")
    for actor, status in (
        (replace(officer, tenant_id=OTHER_TENANT), 404),
        (replace(officer, roles=frozenset()), 403),
        (replace(officer, roles=frozenset({"sales", "platform_admin"})), 403),
        (replace(officer, principal_type="service"), 403),
    ):
        flow.deny(status, actor, body, 3, "submit-1")
        flow.deny(status, actor, DRAFT, 1, "draft-01")
        with pytest.raises(DomainError) as denied:
            flow.service.get_aml_filing(actor, flow.case)
        assert denied.value.status == status and denied.value.current_version is None
        assert "synthetic" not in denied.value.detail and flow.case not in denied.value.detail
    flow.deny(403, supervisor, body, 3, "submit-1")
    flow.check(["pending" if pending else "accepted"], 3 if pending else 4, 1, rejected=13, receipts=int(not pending))
    assert flow.command(officer, body, 3, "submit-1").data["state"] == "accepted"
    flow.check(["accepted"], 4, 1, rejected=13, lookups=int(pending), receipts=1)


@pytest.mark.parametrize("fail_at", [4, 5])
def test_transaction_failure_before_dispatch_or_after_acceptance(flow, officer, monkeypatch, fail_at):
    body = submit(flow.approved())
    emit = flow.service._emit

    def fail_after_write(state, **kwargs):
        emit(state, **kwargs)
        if kwargs["aggregate_version"] == fail_at:
            assert state.filings[flow.scope][-1].case_version == fail_at
            assert state.audit_events[-1].aggregate_version == fail_at
            raise RuntimeError("synthetic storage failure")

    monkeypatch.setattr(flow.service, "_emit", fail_after_write)
    with pytest.raises(RuntimeError, match="synthetic storage failure"):
        flow.command(officer, body, 3, "submit-1")
    if fail_at == 4:
        flow.check(["approved"], 2, 0)
    else:
        flow.check(["pending"], 3, 1)
    flow.restart()
    result = flow.command(officer, body, 3, "submit-1")
    assert result.status == 200 and result.idempotency_replayed == (fail_at == 5)
    flow.check(["accepted"], 4, 1, receipts=1, lookups=int(fail_at == 5))


def test_events_keep_existing_schema_and_restricted_material_private(flow, officer):
    body = submit(flow.approved())
    result = flow.command(officer, body, 3, "user-key-" + "x" * 119)
    flow.check(["accepted"], 4, 1, receipts=1)
    now = flow.repo.snapshot()
    schema = Path(__file__).resolve().parents[3] / "events/schemas/aml.case_changed.v1.schema.json"
    validator = Draft202012Validator(json.loads(schema.read_text()), format_checker=FormatChecker())
    events = list(now.outbox.values())[len(flow.before.outbox):]
    for event in events:
        validator.validate(event.envelope())
    assert len({e.idempotency_key for e in events}) == 4
    exported = str([e.envelope() for e in events]) + str(now.audit_events)
    assert result.data["submission_id"] not in exported
    for private in ("合成申報", "合成核決", EVIDENCE_2, "synthetic-proof", "user-key-", body["approval_sha256"]):
        assert private not in exported


def test_simultaneous_original_and_lookup_commit_only_one_receipt(flow, officer, monkeypatch):
    body = submit(flow.approved())
    submit_once = flow.provider.submit
    accepted, release = Event(), Event()

    def delayed_response(intent, document):
        proof = submit_once(intent, document)
        accepted.set()
        assert release.wait(5)
        return proof

    monkeypatch.setattr(flow.provider, "submit", delayed_response)
    with ThreadPoolExecutor(max_workers=1) as pool:
        initial = pool.submit(flow.command, officer, body, 3, "submit-1")
        try:
            assert accepted.wait(5)
            recovered = flow.command(officer, body, 3, "submit-1")
        finally:
            release.set()
        original = initial.result(timeout=5)
    assert original.data == recovered.data and original.etag == recovered.etag == '"5"'
    assert recovered.idempotency_replayed
    flow.check(["accepted"], 4, 1, receipts=1, lookups=1)


def test_no_channel_cannot_submit_or_use_legacy_success(flow, officer):
    body = submit(flow.approved())
    flow.service = flow.m04["service"]  # existing composition with no filing adapter
    flow.deny(503, officer, body, 3, "submit-1")
    flow.check(["approved"], 2, 0, rejected=1)
    flow.service.add_aml_case_action(
        officer, flow.case,
        {"action": "record_filing_reference", "reason_code": "synthetic", "restricted_note_asset_id": EVIDENCE_1},
        expected_version=3, idempotency_key="submit-1",
    )
    flow.restart()
    flow.deny(412, officer, body, 3, "submit-1")
    flow.deny(409, officer, body, 4, "submit-1", code="filing_not_approved")
    flow.check(["approved"], 3, 0, rejected=3)


def test_unknown_before_acceptance_and_changed_channel_do_not_resubmit(flow, officer, monkeypatch):
    body = submit(flow.approved())
    attempts = []

    def unavailable(intent, document):
        attempts.append(intent.submission_id)
        raise ConnectionError("synthetic outage")

    monkeypatch.setattr(flow.provider, "submit", unavailable)
    pending = flow.command(officer, body, 3, "submit-1")
    assert pending.status == 202
    flow.restart()
    assert flow.command(officer, body, 3, "submit-1").status == 202
    flow.provider.name = "other-channel"
    assert flow.command(officer, body, 3, "submit-1").status == 202
    assert attempts == [pending.data["submission_id"]]
    assert flow.provider.lookups == [(TENANT, attempts[0])]
    flow.check(["pending"], 3, 0, lookups=1)


def test_caller_cannot_supply_authority_receipt_or_replacement_text(flow, officer, supervisor):
    body = submit(flow.approved())
    before = flow.repo.snapshot()
    for extra in ({"tenant_id": TENANT}, {"reviewer_id": supervisor.actor_id}, {"content": CONTENT},
                  {"receipt": "synthetic-proof"}, {"action": "record_filing_reference"}):
        with pytest.raises(DomainError) as error:
            flow.command(officer, {**body, **extra}, 3, "submit-1")
        assert error.value.status == 422
    assert flow.repo.snapshot() == before
    flow.check(["approved"], 2, 0)


def test_filing_does_not_release_denied_relationship_or_legal_hold(flow, officer, supervisor, company_acceptor):
    service = flow.service
    service.apply_legal_hold(supervisor, flow.case, reason_code="synthetic-hold")
    service.decide_aml_case(
        supervisor, flow.case,
        {"decision": "deny", "risk_level": "high", "reason_code": "synthetic",
         "restricted_evidence_ids": [EVIDENCE_2]},
        expected_version=1, idempotency_key="deny-001",
    )
    before = flow.repo.snapshot()
    draft = flow.command(officer, DRAFT, 2, "draft-01")
    approved = flow.command(supervisor, decision(draft), 3, "review-1")
    assert flow.command(officer, submit(approved), 4, "submit-1").data["state"] == "accepted"
    now = flow.repo.snapshot()
    assert now.cases[flow.scope].legal_hold and now.cases[flow.scope].state == "rejected"
    assert before.clearances == now.clearances
    assert service.get_business_clearance(company_acceptor, APPLICATION_A).data["decision"] == "denied"
    assert len(now.audit_events) == len(before.audit_events) + 4
    assert [e.event_type for e in list(now.outbox.values())[len(before.outbox):]] == ["aml.case_changed"] * 4
    assert len(flow.provider.submissions) == len(flow.provider.accepted) == len(now.filing_receipts) == 1
