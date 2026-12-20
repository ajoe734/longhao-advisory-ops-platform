"""Send raw JSON through the mounted M03 routes, including duplicate object members."""
from datetime import datetime, timezone
from unittest.mock import patch

import pytest

from longhao_platform.synthetic_identities import PERSONAS_BY_KEY
from qa.test_ux_v4_matching import (
    MEMBER, REVIEWER, auth, authority, catalog, ready_profile, scenario, staff_path,
)


KEY = "matching-json-key"


@pytest.fixture
def command(scenario, mode):
    client, world, summary = scenario
    first, second = summary["customers"]
    if mode == "staff":
        actor, customer = REVIEWER, second
        path, suffix = staff_path(customer), "/evaluations"
        valid = b'{"action":"evaluate"}'
    else:
        actor, customer = "member-a", first
        ready_profile(client, world, customer)
        world.service("M03", "matching_inputs").set_catalog(*catalog(summary, datetime.now(timezone.utc)))
        world.tick()  # Finish automatic re-evaluation before taking snapshots.
        path, suffix = MEMBER, "/selection"
        valid = b'{"action":"select","portfolio_refs":["model-a"]}'

    view = client.get(path, headers=auth(actor))
    assert view.status_code == 200
    headers = auth(actor) | {
        "Content-Type": "application/json", "If-Match": view.headers["ETag"], "Idempotency-Key": KEY,
    }

    def post(body=valid):
        # json= would lose duplicate names and the spelling of Unicode escapes.
        response = client.post(path + suffix, headers=headers, content=body)
        assert response.request.content == body
        return response

    return post, world.service("M03", "matching"), (world.tenant_id, customer["customer_id"])


def assert_invalid_payload(post, service, body):
    before = service.repository.snapshot()
    # Spies forward to the actual service, including receipt lookup and commit.
    with (
        patch.object(service, "staff_command", wraps=service.staff_command) as staff,
        patch.object(service, "member_command", wraps=service.member_command) as member,
        patch.object(service, "_command", wraps=service._command) as transaction,
    ):
        response = post(body)
    assert response.status_code == 422, body
    staff.assert_not_called()
    member.assert_not_called()
    transaction.assert_not_called()
    assert service.repository.snapshot() == before
    assert "Idempotency-Replayed" not in response.headers
    assert "ETag" not in response.headers
    assert response.headers["Content-Type"] == "application/problem+json"
    assert response.json() == {
        "type": "https://example.invalid/problems/matching_invalid_payload",
        "title": "matching_invalid_payload", "status": 422, "code": "matching_invalid_payload",
        "detail": "請提供 JSON 物件。", "correlation_id": response.headers["X-Correlation-Id"],
        "retryable": False,
    }, body


@pytest.mark.parametrize("existing", [False, True], ids=["fresh", "receipt"])
@pytest.mark.parametrize("mode,bodies", [
    ("staff", (
        b'{"action":"evaluate","action":"evaluate"}',
        b'{"action":"request_clarification","action":"evaluate"}',
        b'{"action":"evaluate","action":"request_clarification"}',
        rb'{"action":"evaluate","\u0061ction":"evaluate"}',
    )),
    ("member", (
        b'{"action":"select","action":"select","portfolio_refs":["model-a"]}',
        b'{"action":"decline","action":"resume","portfolio_refs":[]}',
        b'{"action":"resume","action":"decline","portfolio_refs":[]}',
        rb'{"\u0061ction":"decline","portfolio_refs":["model-a"],"action":"select"}',
        b'{"action":"select","portfolio_refs":["model-a"],"portfolio_refs":["model-a"]}',
        b'{"action":"select","portfolio_refs":["model-a"],"portfolio_refs":["model-b"]}',
        b'{"action":"select","portfolio_refs":["model-b"],"portfolio_refs":["model-a"]}',
        rb'{"action":"select","portfolio_refs":["model-a"],"portfolio\u005frefs":["model-a"]}',
    )),
])
def test_duplicate_members_never_dispatch(command, bodies, existing):
    post, service, _ = command
    if existing:
        first = post()
        assert first.status_code == 200 and first.headers["Idempotency-Replayed"] == "false"
    for body in bodies:
        assert_invalid_payload(post, service, body)


@pytest.mark.parametrize("mode", ["staff", "member"])
def test_invalid_json_and_non_objects_keep_the_payload_error(command):
    post, service, _ = command
    for body in (b'{"action":', b'[]', b'null', b'{"x":1,"x":2}', b'{"action":{"x":1,"x":2}}'):
        assert_invalid_payload(post, service, body)


def test_authorization_and_headers_take_precedence_over_duplicate_members(scenario):
    client, world, summary = scenario
    repository = world.service("M03", "matching").repository
    before = repository.snapshot()
    key = ("Idempotency-Key", KEY)
    version = ("If-Match", '"1"')
    for url, actor, other, denied in (
        (staff_path(summary["customers"][1]) + "/evaluations", REVIEWER, "member-a", "matching_staff_required"),
        (MEMBER + "/selection", "member-a", REVIEWER, "matching_member_required"),
    ):
        for persona, fields, status, code in (
            (None, [], 401, "AUTHENTICATION_REQUIRED"),
            (other, [], 403, denied),
            (actor, [key, key, version], 422, "matching_invalid_idempotency_key"),
            (actor, [key], 428, "matching_version_required"),
            (actor, [key, version, version], 422, "matching_invalid_version"),
        ):
            headers = list(auth(persona).items()) if persona else []
            response = client.post(url, headers=[*headers, ("Content-Type", "application/json"), *fields],
                                   content=b'{"action":"decline","action":"evaluate"}')
            assert (response.status_code, response.json()["code"]) == (status, code)
            assert repository.snapshot() == before


@pytest.mark.parametrize("mode,ambiguous,escaped", [
    ("staff", b'{"action":"evaluate","action":"evaluate"}', rb'{"act\u0069on":"evaluate"}'),
    ("member", b'{"action":"select","portfolio_refs":[],"portfolio_refs":["model-a"]}',
     rb'{"portfolio\u005frefs":["model-a"],"action":"select"}'),
])
def test_rejection_preserves_first_commit_and_original_replay(command, mode, ambiguous, escaped):
    post, service, subject = command
    before = service.repository.snapshot()
    assert_invalid_payload(post, service, ambiguous)
    first = post()
    assert first.status_code == 200 and first.headers["Idempotency-Replayed"] == "false"
    committed = service.repository.snapshot()
    workspace = committed.matching_workspaces[subject]
    assert workspace.version == first.json()["version"] == int(first.request.headers["If-Match"][1:-1]) + 1
    assert first.headers["ETag"] == f'"{workspace.version}"'
    if mode == "staff":
        assert subject not in before.matching_workspaces
        assert len(workspace.runs) == first.json()["evaluation_version"] == 1
        assert not workspace.handoffs
    else:
        assert workspace.runs == before.matching_workspaces[subject].runs
        assert len(workspace.handoffs) == 1 and workspace.pending_handoff == first.json()["handoff_id"]
        assert workspace.handoffs[workspace.pending_handoff].portfolio_refs == ("model-a",)

    actor = str(PERSONAS_BY_KEY[REVIEWER if mode == "staff" else "member-a"].id)
    receipt, = workspace.receipts
    assert receipt == (actor, mode, KEY)
    assert workspace.receipts[receipt][1] == first.json()
    audit, = committed.audit_events[len(before.audit_events):]
    event_id, = committed.outbox.keys() - before.outbox.keys()
    event = committed.outbox[event_id]
    assert event.event_type == "portfolio_matching.action_recorded"
    assert audit.actor_id == event.payload["actor_id"] == actor
    assert audit.aggregate_id == event.aggregate_id == subject[1]
    assert audit.correlation_id == event.correlation_id == first.headers["X-Correlation-Id"]

    assert_invalid_payload(post, service, ambiguous)
    for body in (first.request.content, escaped):
        replay = post(body)
        assert replay.status_code == 200 and replay.headers["Idempotency-Replayed"] == "true"
        assert replay.json() == first.json() and replay.headers["ETag"] == first.headers["ETag"]
        assert service.repository.snapshot() == committed
