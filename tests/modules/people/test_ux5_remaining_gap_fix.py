"""UX5-PEOPLE / UC-19-C step 3 & E01 (DEV-12 gap G5).

A conflict clearance may be approved only after its original declaration has
been decided (approved, or returned with a subsequent approved correction).
Synthetic SQLite storage only; no PostgreSQL connection or official policy rules.
"""
from datetime import timedelta
import json
import sqlite3
from uuid import uuid4

import pytest

from longhao_platform.synthetic_identities import PERSONAS_BY_KEY
from modules.people.repository import SQLitePeopleRepository
from qa.test_ux_v4_people import (
    CHECKER, HR, SIGNER, approved, change_work, decide, frozen_report, iso, people, propose,
    request_signature, signing_ready, staff, work,
)
from tests.modules.people.test_ux5_effective_authority import SUPERVISOR, at, no_business_change
from tests.modules.people.test_ux5_scoped_access import snapshot
from tests.modules.people.test_ux5_signing_qualification import query

COMPLIANCE = "compliance-supervisor"
REVIEWER = "compliance-reviewer"
CONFLICT = "PEOPLE_INSTRUMENT_CONFLICT"
NOT_RESOLVED = "PEOPLE_DISCLOSURE_NOT_RESOLVED"
RESTRICTED = {"qualified": False, "blocking_reason": "work_restricted"}


def _declaration_payload(kind: str, instruments: list[str], period: str = "2026-11") -> dict:
    if kind == "trade_declaration":
        return {"period": period, "instruments": instruments}
    return {"instruments": instruments}


def _decide_raw(seed, change_id: str, actor: str, outcome: str, etag: str, key: str | None = None, reason: str = "合成覆核決定"):
    return seed.client.post(
        f"/api/v1/people/changes/{change_id}/decision",
        headers={
            "Authorization": PERSONAS_BY_KEY[actor].authorization,
            "If-Match": etag,
            "Idempotency-Key": key or str(uuid4()),
        },
        json={"decision": outcome, "reason": reason},
    )


@pytest.mark.parametrize("kind", ["conflict_disclosure", "trade_declaration"])
def test_clear_conflict_requires_decided_disclosure_for_both_declaration_kinds(people, tmp_path, kind):
    runtime, seed = people
    db_path = tmp_path / "people.sqlite3"
    runtime.people.repository = SQLitePeopleRepository(db_path)
    version, content, etag = frozen_report(seed)
    signing_ready(seed, content["credential_id"])
    change_work(seed, SUPERVISOR, version, 1, "assign", SIGNER)

    disclosure = propose(seed, kind, _declaration_payload(kind, ["TWSE:2330"]), maker=SIGNER)
    assert disclosure.body["state"] == "requested"
    clearance_details = {"disclosure_id": disclosure.body["id"]}
    signer_etag = staff(seed).etag

    # Unauthorized makers cannot propose clear_conflict.
    for actor in (SIGNER, HR, CHECKER, SUPERVISOR):
        denied = seed.call(actor, "POST", f"/people/staff/{seed.actor(SIGNER)}/changes", {
            "kind": "clear_conflict", "details": clearance_details,
            "effective_at": iso(seed.now - timedelta(minutes=1)),
            "reason": "合成人員制度驗收", "evidence_id": seed.asset(f"unauth-clear-{uuid4()}").asset_id,
        }, etag=signer_etag, expect=(403,))
        assert denied.body["code"] == "PEOPLE_CHANGE_DENIED"

    clearance = propose(seed, "clear_conflict", clearance_details, maker=REVIEWER)
    assert clearance.body["state"] == "requested"
    before_staff = staff(seed).body["staff"]

    # Unauthorized checkers, maker self-approval, stale version and cross-tenant decision are all refused.
    for actor in (HR, CHECKER, SIGNER, SUPERVISOR, REVIEWER):
        assert decide(seed, clearance, reviewer=actor, expect=(403,)).body["code"] == "PEOPLE_DECISION_DENIED"
    stale = _decide_raw(seed, clearance.body["id"], COMPLIANCE, "approve", '"99"')
    assert stale.status_code == 412 and stale.json()["code"] == "PEOPLE_VERSION_STALE"
    foreign = seed.client.post(
        f"/api/v1/people/changes/{clearance.body['id']}/decision",
        headers={
            "Authorization": "Bearer synthetic-other-hr-supervisor",
            "If-Match": clearance.etag,
            "Idempotency-Key": str(uuid4()),
        },
        json={"decision": "approve", "reason": "異租戶"},
    )
    assert foreign.status_code == 404

    # A compliance supervisor cannot approve their own clear_conflict proposal.
    self_clearance = propose(seed, "clear_conflict", clearance_details, maker=COMPLIANCE)
    assert decide(seed, self_clearance, reviewer=COMPLIANCE, expect=(403,)).body["code"] == "PEOPLE_MAKER_CHECKER"

    # G5 core reproduction: approving clear_conflict while original disclosure is still requested must fail.
    before_g5 = snapshot(runtime.people, seed)
    before_g5_staff = staff(seed).body["staff"]
    with no_business_change(runtime, seed, version):
        refused = decide(seed, clearance, reviewer=COMPLIANCE, expect=(409,))
        assert refused.body["code"] == NOT_RESOLVED and refused.body["detail"]
        assert work(seed, SIGNER, version)["signing_block"] == CONFLICT
        assert query(seed, version) == RESTRICTED
        assert request_signature(seed, version, content, etag, expected=(403,)).body["code"] == CONFLICT
    assert snapshot(runtime.people, seed) == before_g5
    assert staff(seed).body["staff"] == before_g5_staff
    assert before_g5[0].changes[disclosure.body["id"]].state == "requested"
    assert before_g5[0].changes[clearance.body["id"]].state == "requested"

    # Approving the original disclosure still keeps signing blocked until clearance is approved.
    decide(seed, disclosure, reviewer=COMPLIANCE)
    with no_business_change(runtime, seed, version):
        assert work(seed, SIGNER, version)["signing_block"] == CONFLICT
        assert request_signature(seed, version, content, etag, expected=(403,)).body["code"] == CONFLICT

    # Now approving clear_conflict succeeds, and idempotent replay returns the exact receipt without extra rows.
    key = str(uuid4())
    pre_clear = snapshot(runtime.people, seed)
    approved_clear = _decide_raw(seed, clearance.body["id"], COMPLIANCE, "approve", clearance.etag, key=key)
    assert approved_clear.status_code == 200
    assert approved_clear.headers["Idempotency-Replayed"] == "false"
    cleared_body = approved_clear.json()
    assert cleared_body["state"] == "approved" and cleared_body["revision"] == 2
    assert cleared_body["checker_id"] == seed.actor(COMPLIANCE)

    replay = _decide_raw(seed, clearance.body["id"], COMPLIANCE, "approve", clearance.etag, key=key)
    assert replay.status_code == 200
    assert replay.headers["Idempotency-Replayed"] == "true"
    assert replay.json() == cleared_body

    conflict = _decide_raw(seed, clearance.body["id"], COMPLIANCE, "approve", clearance.etag, key=key, reason="異內容重送")
    assert conflict.status_code == 409 and conflict.json()["code"] == "PEOPLE_IDEMPOTENCY_CONFLICT"

    after_clear = snapshot(runtime.people, seed)
    assert len(after_clear[1]) == len(pre_clear[1]) + 1
    assert after_clear[1][-1] == ("people.change_approved", cleared_body)
    assert after_clear[0].revisions[seed.actor(SIGNER)] == before_staff["revision"] + 3

    # Reopen committed SQLite projection and verify final state and signing unblocked.
    runtime.people.repository = SQLitePeopleRepository(db_path)
    assert work(seed, SIGNER, version)["signing_block"] is None
    assert query(seed, version)["qualified"] is True
    assert request_signature(seed, version, content, etag).status == 202


@pytest.mark.parametrize("kind", ["conflict_disclosure", "trade_declaration"])
def test_returned_disclosure_requires_subsequent_approved_correction_before_clearance(people, kind):
    runtime, seed = people
    version, content, etag = frozen_report(seed)
    signing_ready(seed, content["credential_id"])
    change_work(seed, SUPERVISOR, version, 1, "assign", SIGNER)

    # Freeze both clocks on one tick so ordering cannot rely on timestamps alone.
    at(runtime, seed, runtime.people.clock())

    # Earlier approved declaration of the same kind/period must not satisfy a later return.
    approved(seed, kind, _declaration_payload(kind, ["TWSE:2317"]), maker=SIGNER, reviewer=COMPLIANCE)
    original = propose(seed, kind, _declaration_payload(kind, ["TWSE:2330"]), maker=SIGNER)
    parallel = propose(seed, kind, _declaration_payload(kind, ["TWSE:2454"]), maker=SIGNER)
    decide(seed, original, reviewer=COMPLIANCE, outcome="return")
    clearance = propose(seed, "clear_conflict", {"disclosure_id": original.body["id"]}, maker=REVIEWER)

    # Returned without any correction -> refused.
    before = snapshot(runtime.people, seed)
    with no_business_change(runtime, seed, version):
        assert decide(seed, clearance, reviewer=COMPLIANCE, expect=(409,)).body["code"] == NOT_RESOLVED
        assert work(seed, SIGNER, version)["signing_block"] == CONFLICT
    assert snapshot(runtime.people, seed) == before

    # Approving a parallel proposal submitted BEFORE original was returned must NOT satisfy original.
    decide(seed, parallel, reviewer=COMPLIANCE)
    before = snapshot(runtime.people, seed)
    with no_business_change(runtime, seed, version):
        assert decide(seed, clearance, reviewer=COMPLIANCE, expect=(409,)).body["code"] == NOT_RESOLVED
    assert snapshot(runtime.people, seed) == before

    # Different period or different declaration kind submitted AFTER return must NOT satisfy original.
    if kind == "trade_declaration":
        other_period = propose(seed, kind, _declaration_payload(kind, [], period="2026-10"), maker=SIGNER)
        decide(seed, other_period, reviewer=COMPLIANCE)
        other_kind = propose(seed, "conflict_disclosure", {"instruments": ["TWSE:2454"]}, maker=SIGNER)
    else:
        other_kind = propose(seed, "trade_declaration", _declaration_payload("trade_declaration", [], period="2026-11"), maker=SIGNER)
    decide(seed, other_kind, reviewer=COMPLIANCE)
    before = snapshot(runtime.people, seed)
    with no_business_change(runtime, seed, version):
        assert decide(seed, clearance, reviewer=COMPLIANCE, expect=(409,)).body["code"] == NOT_RESOLVED
    assert snapshot(runtime.people, seed) == before

    # A correction submitted AFTER return that is still requested or returned does NOT satisfy original.
    first_correction = propose(seed, kind, _declaration_payload(kind, [] if kind == "trade_declaration" else ["TWSE:2317"]), maker=SIGNER)
    with no_business_change(runtime, seed, version):
        assert decide(seed, clearance, reviewer=COMPLIANCE, expect=(409,)).body["code"] == NOT_RESOLVED
    decide(seed, first_correction, reviewer=COMPLIANCE, outcome="return")
    with no_business_change(runtime, seed, version):
        assert decide(seed, clearance, reviewer=COMPLIANCE, expect=(409,)).body["code"] == NOT_RESOLVED

    # A valid correction submitted AFTER return (same tick, higher proposed_revision) and approved unblocks clearance.
    correction = propose(seed, kind, _declaration_payload(kind, [] if kind == "trade_declaration" else ["TWSE:2317"]), maker=SIGNER)
    decide(seed, correction, reviewer=COMPLIANCE)
    # Signing remains blocked until clear_conflict itself is approved.
    with no_business_change(runtime, seed, version):
        assert work(seed, SIGNER, version)["signing_block"] == CONFLICT
        assert request_signature(seed, version, content, etag, expected=(403,)).body["code"] == CONFLICT

    cleared = decide(seed, clearance, reviewer=COMPLIANCE).body
    assert cleared["state"] == "approved" and cleared["revision"] == 2
    assert work(seed, SIGNER, version)["signing_block"] is None
    assert request_signature(seed, version, content, etag).status == 202


def test_returning_premature_clear_conflict_is_allowed_and_keeps_restriction(people):
    runtime, seed = people
    version, content, etag = frozen_report(seed)
    signing_ready(seed, content["credential_id"])
    change_work(seed, SUPERVISOR, version, 1, "assign", SIGNER)

    disclosure = propose(seed, "conflict_disclosure", {"instruments": ["TWSE:2330"]}, maker=SIGNER)
    clearance = propose(seed, "clear_conflict", {"disclosure_id": disclosure.body["id"]}, maker=REVIEWER)

    returned = decide(seed, clearance, reviewer=COMPLIANCE, outcome="return")
    assert returned.body["state"] == "returned" and returned.body["revision"] == 2
    assert next(row for row in staff(seed, COMPLIANCE).body["history"] if row["id"] == disclosure.body["id"])["state"] == "requested"
    hr_view = staff(seed, HR).body
    assert all(row["id"] not in {disclosure.body["id"], clearance.body["id"]} for row in hr_view["history"])
    assert hr_view["disclosures_redacted"] is True
    assert hr_view["active_conflict_count"] == 1
    with no_business_change(runtime, seed, version):
        assert work(seed, SIGNER, version)["signing_block"] == CONFLICT
        assert request_signature(seed, version, content, etag, expected=(403,)).body["code"] == CONFLICT

    late = seed.call(
        COMPLIANCE, "POST", f"/people/changes/{clearance.body['id']}/decision",
        {"decision": "approve", "reason": "已退回不得改判"}, etag=returned.etag, expect=(409,),
    )
    assert late.body["code"] == "PEOPLE_CHANGE_DECIDED"


def test_persisted_legacy_clear_conflict_for_unresolved_disclosure_still_blocks_signing(people, tmp_path):
    runtime, seed = people
    db_path = tmp_path / "legacy.sqlite3"
    runtime.people.repository = SQLitePeopleRepository(db_path)
    version, content, etag = frozen_report(seed)
    signing_ready(seed, content["credential_id"])
    change_work(seed, SUPERVISOR, version, 1, "assign", SIGNER)

    disclosure = propose(seed, "conflict_disclosure", {"instruments": ["TWSE:2330"]}, maker=SIGNER)
    clearance = propose(seed, "clear_conflict", {"disclosure_id": disclosure.body["id"]}, maker=REVIEWER)

    # Simulate a legacy SQLite projection persisted before G5 was fixed.
    with sqlite3.connect(db_path) as db:
        raw, = db.execute(
            "SELECT payload FROM staff_work_projection WHERE tenant = ?", (seed.world.tenant_id,),
        ).fetchone()
        doc = json.loads(raw)
        row = doc["changes"][clearance.body["id"]]
        row["state"] = "approved"
        row["checker_id"] = seed.actor(COMPLIANCE)
        row["decided_at"] = iso(seed.now)
        row["decision_reason"] = "legacy pre-fix approval"
        row["revision"] = 2
        row["approval_order"] = 1 + max(item["approval_order"] for item in doc["changes"].values())
        db.execute(
            "UPDATE staff_work_projection SET payload = ? WHERE tenant = ?",
            (json.dumps(doc, ensure_ascii=False), seed.world.tenant_id),
        )
        db.commit()

    runtime.people.repository = SQLitePeopleRepository(db_path)
    assert runtime.people.signing_denial(
        seed.world.tenant_id, seed.actor(SIGNER), version, ("TWSE:2330",),
        content["credential_id"], "analyst_report", "research_confidential", runtime.people.clock(),
    ) == CONFLICT
    with no_business_change(runtime, seed, version):
        assert work(seed, SIGNER, version)["signing_block"] == CONFLICT
        assert query(seed, version) == RESTRICTED
        assert request_signature(seed, version, content, etag, expected=(403,)).body["code"] == CONFLICT


def test_corrected_disclosure_still_carrying_instrument_keeps_blocking_until_itself_cleared(people):
    runtime, seed = people
    version, content, etag = frozen_report(seed)
    signing_ready(seed, content["credential_id"])
    change_work(seed, SUPERVISOR, version, 1, "assign", SIGNER)

    original = propose(seed, "conflict_disclosure", {"instruments": ["TWSE:2330"]}, maker=SIGNER)
    decide(seed, original, reviewer=COMPLIANCE, outcome="return")
    at(runtime, seed, seed.now + timedelta(minutes=1))
    correction = propose(seed, "conflict_disclosure", {"instruments": ["TWSE:2330"]}, maker=SIGNER)
    decide(seed, correction, reviewer=COMPLIANCE)

    # Clearing original succeeds, but the approved correction still carries TWSE:2330.
    approved(seed, "clear_conflict", {"disclosure_id": original.body["id"]}, maker=REVIEWER, reviewer=COMPLIANCE)
    with no_business_change(runtime, seed, version):
        assert work(seed, SIGNER, version)["signing_block"] == CONFLICT
        assert request_signature(seed, version, content, etag, expected=(403,)).body["code"] == CONFLICT

    approved(seed, "clear_conflict", {"disclosure_id": correction.body["id"]}, maker=REVIEWER, reviewer=COMPLIANCE)
    assert work(seed, SIGNER, version)["signing_block"] is None
    assert request_signature(seed, version, content, etag).status == 202


@pytest.mark.parametrize("trigger", ["departure", "credential_expiry"])
def test_departure_and_qualification_expiry_immediately_block_without_waiting_for_handover(people, trigger):
    runtime, seed = people
    version, content, etag = frozen_report(seed)
    end = seed.now + timedelta(minutes=5)
    signing_ready(seed, content["credential_id"], credential_until=end if trigger == "credential_expiry" else None)
    change_work(seed, SUPERVISOR, version, 1, "assign", SIGNER)

    disclosure = propose(seed, "conflict_disclosure", {"instruments": ["TWSE:2330"]}, maker=SIGNER)
    decide(seed, disclosure, reviewer=COMPLIANCE)
    approved(seed, "clear_conflict", {"disclosure_id": disclosure.body["id"]}, maker=REVIEWER, reviewer=COMPLIANCE)
    assert work(seed, SIGNER, version)["signing_block"] is None

    if trigger == "departure":
        approved(seed, "departure", {})
        with no_business_change(runtime, seed, version):
            assert request_signature(seed, version, content, etag, expected=(403,)).body["code"] == "PRINCIPAL_NOT_ALLOWED"
            seed.call(SIGNER, "GET", "/people/work-items", expect=(403,))
            change_work(seed, SIGNER, version, 2, "recuse", expected=(403,))
    else:
        at(runtime, seed, end)
        with no_business_change(runtime, seed, version):
            assert request_signature(seed, version, content, etag, expected=(403,)).body["code"] == "PEOPLE_QUALIFICATION_EXPIRED_OR_MISSING"
            assert seed.call(SIGNER, "GET", "/people/work-items").body["items"] == []
            assert query(seed, version, status=403) == "PEOPLE_QUALIFICATION_EXPIRED_OR_MISSING"

    # Assignment still points at SIGNER (handover not finished), yet access is already blocked.
    assert work(seed, SUPERVISOR, version)["assignee_id"] == seed.actor(SIGNER)


def test_g5_refusals_keep_restriction_history_and_work_unchanged(people):
    """Explicit G5 negative matrix: requested, returned, self-approval, stale ETag and idempotent replay."""
    runtime, seed = people
    version, content, etag = frozen_report(seed)
    signing_ready(seed, content["credential_id"])
    change_work(seed, SUPERVISOR, version, 1, "assign", SIGNER)

    disclosure = propose(seed, "conflict_disclosure", {"instruments": ["TWSE:2330"]}, maker=SIGNER)
    clearance = propose(seed, "clear_conflict", {"disclosure_id": disclosure.body["id"]}, maker=REVIEWER)
    self_clearance = propose(seed, "clear_conflict", {"disclosure_id": disclosure.body["id"]}, maker=COMPLIANCE)

    def state_bundle():
        return (
            work(seed, SIGNER, version),
            work(seed, SUPERVISOR, version),
            staff(seed, COMPLIANCE).body["history"],
            staff(seed, HR).body,
            snapshot(runtime.people, seed),
        )

    baseline = state_bundle()
    with no_business_change(runtime, seed, version):
        assert decide(seed, clearance, reviewer=COMPLIANCE, expect=(409,)).body["code"] == NOT_RESOLVED
        assert decide(seed, self_clearance, reviewer=COMPLIANCE, expect=(403,)).body["code"] == "PEOPLE_MAKER_CHECKER"
        stale = _decide_raw(seed, clearance.body["id"], COMPLIANCE, "approve", '"999"')
        assert stale.status_code == 412 and stale.json()["code"] == "PEOPLE_VERSION_STALE"
    assert state_bundle() == baseline

    decide(seed, disclosure, reviewer=COMPLIANCE, outcome="return")
    after_return = state_bundle()
    with no_business_change(runtime, seed, version):
        assert decide(seed, clearance, reviewer=COMPLIANCE, expect=(409,)).body["code"] == NOT_RESOLVED
        assert work(seed, SIGNER, version)["signing_block"] == CONFLICT
        assert request_signature(seed, version, content, etag, expected=(403,)).body["code"] == CONFLICT
    assert state_bundle() == after_return

    # Same-key retry on a refused command must not alter state; replay after valid correction is idempotent.
    at(runtime, seed, seed.now + timedelta(minutes=1))
    correction = propose(seed, "conflict_disclosure", {"instruments": ["TWSE:2317"]}, maker=SIGNER)
    decide(seed, correction, reviewer=COMPLIANCE)
    key = str(uuid4())
    pre_approve = snapshot(runtime.people, seed)
    ok = _decide_raw(seed, clearance.body["id"], COMPLIANCE, "approve", clearance.etag, key=key)
    assert ok.status_code == 200 and ok.headers["Idempotency-Replayed"] == "false"
    replay = _decide_raw(seed, clearance.body["id"], COMPLIANCE, "approve", clearance.etag, key=key)
    assert replay.status_code == 200 and replay.headers["Idempotency-Replayed"] == "true"
    assert replay.json() == ok.json()
    conflict = _decide_raw(seed, clearance.body["id"], COMPLIANCE, "approve", clearance.etag, key=key, reason="改內容重送")
    assert conflict.status_code == 409 and conflict.json()["code"] == "PEOPLE_IDEMPOTENCY_CONFLICT"
    assert len(snapshot(runtime.people, seed)[1]) == len(pre_approve[1]) + 1
    assert work(seed, SIGNER, version)["signing_block"] is None
