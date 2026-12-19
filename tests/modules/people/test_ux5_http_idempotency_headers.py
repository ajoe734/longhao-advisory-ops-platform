"""Exercise field lines through the mounted People routes and their real SQLite receipts."""
import pytest

from longhao_platform.synthetic_identities import PERSONAS_BY_KEY
from qa.test_ux_v4_people import people
from tests.modules.people.test_ux5_http_preconditions import command, snapshot


HEADER = "Idempotency-Key"
MIXED = "iDeMpOtEnCy-KEY"
KEY = "A.b_C:12"
OTHER = "x" * 128


def post(people, command, *fields, authenticated=True):
    _, seed = people
    headers = [("If-Match", '"1"'), *fields]
    if authenticated:
        headers.append(("Authorization", PERSONAS_BY_KEY[command.actor].authorization))
    response = seed.client.post("/api/v1/people" + command.path, headers=headers, json=command.body)
    # Check field separation and spelling before TestClient lowercases ASGI header names.
    sent = [(name.decode(), value.decode()) for name, value in response.request.headers.raw
            if name.lower() == b"idempotency-key"]
    assert sent == list(fields)
    return response


def assert_rejected(people, command, *fields):
    before, receipts = snapshot(people)
    response = post(people, command, *fields)
    after, recorded = snapshot(people)
    assert (response.status_code, after == before, len(recorded) - len(receipts)) == (422, True, 0)
    assert recorded == receipts
    assert response.json()["code"] == "PEOPLE_VALIDATION_FAILED"
    assert response.json()["detail"] == "Idempotency-Key 格式不符"
    assert "ETag" not in response.headers and "Idempotency-Replayed" not in response.headers


def commit_once(people, command, key):
    before, receipts = snapshot(people)
    first = post(people, command, (MIXED, key))
    assert first.status_code == command.status and first.headers["Idempotency-Replayed"] == "false"
    body = first.json()
    assert first.headers["ETag"] == f'"{body["revision"]}"'
    after, recorded = snapshot(people)
    assert recorded == receipts + [(key, command.event)]
    if "report_version_id" in body:
        assignment = after.work[body["report_version_id"]]
        assert assignment.revision == 2 and assignment.history == body["history"]
        assert assignment.assignee == command.body["assignee_id"]
    else:
        staff = body["staff_id"]
        assert after.revisions[staff] == before.revisions.get(staff, 1) + 1
        assert after.changes[body["id"]].project() == body
    return first


@pytest.mark.parametrize("second", [(HEADER, OTHER), (HEADER, KEY), (MIXED, OTHER), (MIXED, KEY)],
                         ids=["different", "same", "mixed-different", "mixed-same"])
def test_duplicate_fields_do_not_consume_the_first_key(people, command, second):
    assert_rejected(people, command, (HEADER, KEY), second)
    commit_once(people, command, KEY)


def test_missing_empty_combined_and_malformed_keys(people, command):
    before = snapshot(people)
    anonymous = post(people, command, (HEADER, KEY), (MIXED, OTHER), authenticated=False)
    assert anonymous.status_code == 401 and anonymous.json()["code"] == "AUTHENTICATION_REQUIRED"
    assert snapshot(people) == before
    assert_rejected(people, command)
    for value in ("", KEY[:7], OTHER + "x", " " + KEY, KEY + " ", KEY + "," + KEY, KEY + ", " + OTHER):
        assert_rejected(people, command, (HEADER, value))
    commit_once(people, command, OTHER)


def test_only_one_field_can_replay_a_committed_receipt(people, command):
    first = commit_once(people, command, KEY)
    committed = snapshot(people)
    assert_rejected(people, command, (HEADER, KEY), (MIXED, OTHER))
    assert_rejected(people, command, (HEADER, KEY), (HEADER, KEY))
    assert_rejected(people, command, (HEADER, OTHER), (MIXED, KEY))
    assert_rejected(people, command, (HEADER, KEY), (HEADER, ""))
    assert_rejected(people, command, (HEADER, KEY + ", " + OTHER))
    replay = post(people, command, (HEADER, KEY))
    assert replay.status_code == command.status and replay.headers["Idempotency-Replayed"] == "true"
    assert replay.json() == first.json() and replay.headers["ETag"] == first.headers["ETag"]
    assert snapshot(people) == committed
