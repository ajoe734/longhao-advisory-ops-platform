"""Lost responses and exact replays through the mounted synthetic People HTTP routes."""
import sqlite3
from uuid import uuid4

from longhao_platform.synthetic_identities import PERSONAS_BY_KEY
from qa.test_ux_v4_people import (
    CHECKER, HR, SIGNER, approved, frozen_report, iso, people, signing_ready, staff, work,
)


def write(seed, actor, path, revision, key, body):
    return seed.client.post("/api/v1/people" + path, headers={
        "Authorization": PERSONAS_BY_KEY[actor].authorization,
        "If-Match": f'"{revision}"', "Idempotency-Key": key,
    }, json=body)


def events(runtime):
    # Inspect the actual immutable receipts created by SQLitePeopleRepository.
    with sqlite3.connect(runtime.people.repository.path) as db:
        return db.execute("SELECT idempotency_key, event_type FROM people_command ORDER BY sequence").fetchall()


def commit_then_lookup(people, actor, path, revision, body, lookup, event, status=200):
    runtime, seed = people
    before = events(runtime)
    key = f"people:{uuid4()}"
    original = write(seed, actor, path, revision, key, body)
    assert original.status_code == status and original.headers["Idempotency-Replayed"] == "false"
    # Discard the response body for recovery. Ask the authorized read model first.
    snapshot = lookup()
    expected = before + [(key, event)]
    assert events(runtime) == expected
    replay = write(seed, actor, path, revision, key, body)
    assert replay.status_code == status and replay.headers["Idempotency-Replayed"] == "true"
    assert replay.json() == original.json() and replay.headers["ETag"] == original.headers["ETag"]
    changed = write(seed, actor, path, revision, key, {**body, "reason": "不同理由"})
    assert changed.status_code == 409 and changed.json()["code"] == "PEOPLE_IDEMPOTENCY_CONFLICT"
    stale = write(seed, actor, path, revision, f"people:{uuid4()}", body)
    assert stale.status_code == 412 and stale.json()["code"] == "PEOPLE_VERSION_STALE"
    assert write(seed, "sales", path, revision, key, body).status_code == 403
    assert events(runtime) == expected and lookup() == snapshot
    return key, snapshot, replay.json()


def test_staff_and_decision_lookup_distinguishes_the_actual_checker_and_rechecks_access(people):
    runtime, seed = people
    staff_id = seed.actor(SIGNER)
    path = f"/staff/{staff_id}/changes"
    body = {"kind": "transfer", "details": {"roles": ["analyst"]}, "effective_at": iso(seed.now),
            "reason": "合成調職", "evidence_id": seed.asset("synthetic transfer").asset_id}
    key, first, row = commit_then_lookup(
        people, HR, path, 1, body, lambda: staff(seed).body, "people.change_requested", 201,
    )
    assert first["staff"]["revision"] == 2 and first["history"] == [row]
    assert row["maker_id"] == seed.actor(HR) and row["staff_id"] == staff_id
    assert all(row[field] == body[field] for field in body)

    decision = {"decision": "approve", "reason": "合成獨立核驗"}
    target = f"/changes/{row['id']}/decision"
    _, second, decided = commit_then_lookup(
        people, CHECKER, target, row["revision"], decision, lambda: staff(seed, CHECKER).body, "people.change_approved",
    )
    assert second["staff"]["revision"] == 3 and second["history"] == [decided]
    assert decided["id"] == row["id"] and decided["evidence_id"] == body["evidence_id"]
    assert decided["revision"] == 2 and decided["state"] == "approved"
    assert decided["checker_id"] == seed.actor(CHECKER) and decided["decision_reason"] == decision["reason"]
    # Another eligible checker cannot take credit for that same decision.
    before = events(runtime)
    rejected = write(seed, "hr-maker-checker", target, 1, f"people:{uuid4()}", decision)
    assert rejected.status_code == 412 and events(runtime) == before
    assert staff(seed, "hr-maker-checker").body["history"] == [decided]
    assert write(seed, HR, path, 1, key, body).json() == row
    assert staff(seed).body["history"] == [decided] and events(runtime) == before

    approved(seed, "departure", {}, subject=HR, maker="hr-maker-checker")
    before = events(runtime)
    seed.call(HR, "GET", f"/people/staff/{staff_id}", expect=(403,))
    assert write(seed, HR, path, 1, key, body).status_code == 403
    assert events(runtime) == before


def test_work_history_binds_report_revision_evidence_and_both_assignees(people):
    runtime, seed = people
    supervisor = "research-supervisor"
    report, content, _ = frozen_report(seed)
    signing_ready(seed, content["credential_id"])
    path = f"/work-items/{report}/actions"
    assignee = seed.actor(SIGNER)
    assign = {"action": "assign", "assignee_id": assignee, "reason": "合成指派",
              "evidence_id": seed.asset("synthetic assignment").asset_id}
    key, assigned, receipt = commit_then_lookup(
        people, supervisor, path, 1, assign, lambda: work(seed, supervisor, report), "people.work_assign",
    )
    assert assigned == receipt and assigned["revision"] == 2 and assigned["assignee_id"] == assignee
    assert assigned["tenant_id"] == str(seed.world.tenant_id)
    row, = assigned["history"]
    assert row == {**assign, "revision": 2, "previous_assignee_id": None,
                   "actor_id": seed.actor(supervisor), "at": row["at"]}

    recuse = {"action": "recuse", "reason": "合成迴避", "evidence_id": seed.asset("synthetic recusal").asset_id}
    _, recused, _ = commit_then_lookup(
        people, SIGNER, path, 2, recuse, lambda: work(seed, SIGNER, report), "people.work_recuse",
    )
    assert recused["revision"] == 3 and recused["assignee_id"] is None
    first, second = recused["history"]
    assert first == row
    assert second == {**recuse, "revision": 3, "previous_assignee_id": assignee, "assignee_id": None,
                      "actor_id": assignee, "at": second["at"]}
    before = events(runtime)
    assert write(seed, supervisor, path, 1, key, assign).json() == assigned
    assert work(seed, supervisor, report)["history"] == [first, second] and events(runtime) == before
