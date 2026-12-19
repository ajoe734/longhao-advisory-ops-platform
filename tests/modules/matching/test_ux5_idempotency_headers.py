"""Exercise matching command headers through the mounted M03 routes."""
from datetime import datetime, timezone
from unittest.mock import patch

import pytest

from longhao_platform.synthetic_identities import PERSONAS_BY_KEY
from qa.test_ux_v4_matching import (
    MEMBER, REVIEWER, auth, authority, catalog, ready_profile, scenario, staff_path,
)


HEADER = "Idempotency-Key"
MIXED = "iDeMpOtEnCy-KEY"
KEY = "Az0._:-9"
OTHER = "other-key"


@pytest.fixture(params=["staff", "member"])
def command(scenario, request):
    client, world, summary = scenario
    first, second = summary["customers"]
    mode = request.param
    if mode == "staff":
        actor, customer = REVIEWER, second
        path, suffix = staff_path(customer), "/evaluations"
        payload = {"action": "evaluate"}
    else:
        actor, customer = "member-a", first
        ready_profile(client, world, customer)
        world.service("M03", "matching_inputs").set_catalog(*catalog(summary, datetime.now(timezone.utc)))
        world.tick()  # Settle the automatic refresh before measuring selection effects.
        path, suffix = MEMBER, "/selection"
        payload = {"action": "select", "portfolio_refs": ["model-a"]}

    view = client.get(path, headers=auth(actor))
    assert view.status_code == 200
    if mode == "staff":
        assert view.json()["evaluation_version"] is None
    else:
        assert view.json()["state"] == "eligible" and view.json()["handoff_id"] is None

    def post(*fields, persona=actor, versions=(view.headers["ETag"],), body=payload):
        headers = list(auth(persona).items()) if persona else []
        headers.extend(("If-Match", tag) for tag in versions)
        response = client.post(path + suffix, headers=[*headers, *fields], json=body)
        # Check the original field lines before TestClient normalizes names for ASGI.
        sent = [(name.decode(), value.decode()) for name, value in response.request.headers.raw
                if name.lower() == b"idempotency-key"]
        assert sent == list(fields)
        return response

    return post, (world.tenant_id, customer["customer_id"]), mode


@pytest.fixture
def reject(scenario, command):
    _, world, _ = scenario
    post, _, mode = command
    service = world.service("M03", "matching")
    method = mode + "_command"

    def check(*fields, status=422, code="matching_invalid_idempotency_key", **options):
        before = service.repository.snapshot()
        # Forward calls to the real methods so an unintended commit or replay remains observable.
        with (
            patch.object(service, method, wraps=getattr(service, method)) as dispatch,
            patch.object(service, "_command", wraps=service._command) as transaction,
        ):
            response = post(*fields, **options)
        after = service.repository.snapshot()
        assert (response.status_code, response.headers.get("Idempotency-Replayed"),
                dispatch.call_count, transaction.call_count, after == before) == (status, None, 0, 0, True)
        assert response.json()["code"] == code
        assert "ETag" not in response.headers

    return check


def test_duplicate_fields_cannot_commit_or_consume_a_key(command, reject):
    for fields in (
        ((HEADER, KEY), (HEADER, KEY)),
        ((HEADER, KEY), (HEADER, OTHER)),
        ((MIXED, OTHER), (HEADER, KEY)),
        ((HEADER, KEY), (MIXED, KEY)),
        ((HEADER, KEY), (MIXED, "")),
        ((HEADER, ""), (MIXED, KEY)),
        ((MIXED, KEY), (HEADER, OTHER), (HEADER, KEY)),
    ):
        reject(*fields)
    post, _, _ = command
    first = post((HEADER, KEY))
    assert first.status_code == 200 and first.headers["Idempotency-Replayed"] == "false"


def test_missing_empty_combined_and_malformed_keys(reject):
    reject()
    for value in ("", " ", KEY[:7], "x" * 129, " " + KEY, KEY + " ", "invalid/key",
                  KEY + "," + KEY, KEY + ", " + OTHER):
        reject((MIXED, value))


def test_identity_and_version_checks_keep_their_precedence(command, reject):
    _, _, mode = command
    duplicate = ((HEADER, KEY), (MIXED, OTHER))
    reject(*duplicate, persona=None, status=401, code="AUTHENTICATION_REQUIRED")
    wrong_role = "member-a" if mode == "staff" else REVIEWER
    reject(*duplicate, persona=wrong_role, status=403, code=f"matching_{mode}_required")
    reject(*duplicate, versions=())
    reject((HEADER, KEY), versions=(), status=428, code="matching_version_required")
    reject((HEADER, KEY), versions=('"1"', '"2"'), code="matching_invalid_version")


@pytest.mark.parametrize("key", [KEY, "X" * 128], ids=["minimum", "maximum"])
def test_one_key_commits_once_and_preserves_replay_and_conflicts(scenario, command, key):
    _, world, _ = scenario
    post, subject, mode = command
    repository = world.modules["M03"].repository
    before = repository.snapshot()
    first = post((MIXED, key))
    assert first.status_code == 200 and first.headers["Idempotency-Replayed"] == "false"
    committed = repository.snapshot()
    workspace = committed.matching_workspaces[subject]
    assert workspace.version == first.json()["version"] == int(first.request.headers["If-Match"][1:-1]) + 1
    assert first.headers["ETag"] == f'"{workspace.version}"'
    if mode == "staff":
        assert subject not in before.matching_workspaces
        assert len(workspace.runs) == first.json()["evaluation_version"] == 1
        different = {"action": "request_clarification"}
    else:
        assert workspace.runs == before.matching_workspaces[subject].runs
        assert len(workspace.handoffs) == 1 and workspace.pending_handoff == first.json()["handoff_id"]
        assert workspace.handoffs[workspace.pending_handoff].portfolio_refs == ("model-a",)
        different = {"action": "decline", "portfolio_refs": []}

    actor_id = str(PERSONAS_BY_KEY[REVIEWER if mode == "staff" else "member-a"].id)
    receipt = (actor_id, mode, key)
    assert list(workspace.receipts) == [receipt]
    assert workspace.receipts[receipt][1] == first.json()
    audit, = committed.audit_events[len(before.audit_events):]
    event_id, = committed.outbox.keys() - before.outbox.keys()
    event = committed.outbox[event_id]
    assert event.event_type == "portfolio_matching.action_recorded"
    assert audit.actor_id == event.payload["actor_id"] == actor_id
    assert audit.aggregate_id == event.aggregate_id == subject[1]
    assert audit.correlation_id == event.correlation_id == first.headers["X-Correlation-Id"]

    replay = post((HEADER, key))
    assert replay.status_code == 200 and replay.headers["Idempotency-Replayed"] == "true"
    assert replay.json() == first.json() and replay.headers["ETag"] == first.headers["ETag"]
    assert repository.snapshot() == committed
    conflict = post((HEADER, key), body=different)
    assert conflict.status_code == 409 and conflict.json()["code"] == "matching_idempotency_conflict"
    assert repository.snapshot() == committed
    stale = post((HEADER, key.lower()))
    assert stale.status_code == 412 and stale.json()["code"] == "matching_version_conflict"
    assert repository.snapshot() == committed


def test_ambiguous_fields_cannot_replay_an_existing_receipt(command, reject):
    post, _, _ = command
    first = post((HEADER, KEY))
    assert first.status_code == 200 and first.headers["Idempotency-Replayed"] == "false"
    reject((HEADER, KEY), (MIXED, OTHER))
    reject((HEADER, KEY), (MIXED, KEY))
    reject((MIXED, OTHER), (HEADER, KEY))
    reject((HEADER, KEY), (HEADER, ""))
    reject((HEADER, KEY + ", " + OTHER))
    replay = post((MIXED, KEY))
    assert replay.headers["Idempotency-Replayed"] == "true" and replay.json() == first.json()
