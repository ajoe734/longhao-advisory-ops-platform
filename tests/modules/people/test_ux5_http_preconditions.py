"""Single-version commands through the mounted People routes and synthetic SQLite store."""
from contextlib import closing
import sqlite3
from typing import NamedTuple
from uuid import uuid4

import pytest

from longhao_platform.synthetic_identities import PERSONAS_BY_KEY
from qa.test_ux_v4_people import CHECKER, HR, SIGNER, frozen_report, iso, people, propose, signing_ready


class Command(NamedTuple):
    actor: str
    path: str
    body: dict
    status: int
    event: str

    def post(self, seed, key, *versions):
        headers = [("Authorization", PERSONAS_BY_KEY[self.actor].authorization), ("Idempotency-Key", key)]
        # Preserve separate field lines, including duplicates of the same value.
        headers.extend(("If-Match", value) for value in versions)
        response = seed.client.post("/api/v1/people" + self.path, headers=headers, json=self.body)
        assert response.request.headers.get_list("If-Match") == list(versions)
        return response


@pytest.fixture(params=["request_change", "decide_change", "change_work"])
def command(people, request):
    _, seed = people
    if request.param == "request_change":
        body = {"kind": "transfer", "details": {"roles": ["analyst"]}, "effective_at": iso(seed.now),
                "reason": "合成調職", "evidence_id": seed.asset("synthetic transfer").asset_id}
        return Command(HR, f"/staff/{seed.actor(SIGNER)}/changes", body, 201, "people.change_requested")
    if request.param == "decide_change":
        change = propose(seed, "transfer", {"roles": ["analyst"]})
        body = {"decision": "approve", "reason": "合成異人核准"}
        return Command(CHECKER, f"/changes/{change.body['id']}/decision", body, 200, "people.change_approved")
    report, content, _ = frozen_report(seed)
    signing_ready(seed, content["credential_id"])
    body = {"action": "assign", "assignee_id": seed.actor(SIGNER), "reason": "合成指派",
            "evidence_id": seed.asset("synthetic assignment").asset_id}
    return Command("research-supervisor", f"/work-items/{report}/actions", body, 200, "people.work_assign")


def snapshot(people):
    runtime, seed = people
    repository = runtime.people.repository
    with closing(sqlite3.connect(repository.path)) as db:
        receipts = db.execute("SELECT idempotency_key, event_type FROM people_command ORDER BY sequence").fetchall()
    return repository.read(str(seed.world.tenant_id)), receipts


def assert_rejected(people, command, key, versions, status=422, code="PEOPLE_VALIDATION_FAILED"):
    projection, receipts = snapshot(people)
    response = command.post(people[1], key, *versions)
    current, recorded = snapshot(people)
    assert (response.status_code, current == projection, len(recorded) - len(receipts)) == (status, True, 0)
    assert recorded == receipts
    assert response.json()["code"] == code
    assert "ETag" not in response.headers and "Idempotency-Replayed" not in response.headers


@pytest.mark.parametrize("versions", [
    ('"1"', '"2"'),
    ('"2"', '"1"'),
    ('"1"', '"1"'),
    ('"1"', 'W/"1"'),
    ('"1", "2"',),
    ('"1","1"',),
])
def test_ambiguous_if_match_never_commits(people, command, versions):
    assert_rejected(people, command, str(uuid4()), versions)


def test_missing_malformed_and_stale_versions(people, command):
    key = str(uuid4())
    assert_rejected(people, command, key, (), 428, "PEOPLE_VERSION_REQUIRED")
    for value in ("", "*", "1", 'W/"1"', '"0"', '"01"', '"1000000000"'):
        assert_rejected(people, command, key, (value,))
    assert_rejected(people, command, key, ('"999999999"',), 412, "PEOPLE_VERSION_STALE")
    assert_rejected(people, command._replace(actor="sales"), key, ('"1"',), 403, {
        HR: "PEOPLE_CHANGE_DENIED", CHECKER: "PEOPLE_DECISION_DENIED", "research-supervisor": "PEOPLE_WORK_DENIED",
    }[command.actor])


def test_single_version_commits_once_and_only_valid_requests_replay(people, command):
    _, seed = people
    key = str(uuid4())
    before, receipts = snapshot(people)
    assert_rejected(people, command, key, ('"1"', '"2"'))
    first = command.post(seed, key, '"1"')
    assert first.status_code == command.status and first.headers["Idempotency-Replayed"] == "false"
    assert first.headers["ETag"] == f'"{first.json()["revision"]}"'
    committed, recorded = snapshot(people)
    assert committed != before and recorded == receipts + [(key, command.event)]

    assert_rejected(people, command, key, ('"1"', '"1"'))
    assert_rejected(people, command, key, (), 428, "PEOPLE_VERSION_REQUIRED")
    replay = command.post(seed, key, '"1"')
    assert replay.status_code == command.status and replay.headers["Idempotency-Replayed"] == "true"
    assert replay.json() == first.json() and replay.headers["ETag"] == first.headers["ETag"]
    assert snapshot(people) == (committed, recorded)
