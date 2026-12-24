"""Exercise matching HTTP preconditions before M03 can commit or replay a command."""
from datetime import datetime, timezone

import pytest

from qa.test_ux_v4_matching import (
    MEMBER, REVIEWER, auth, authority, catalog, ready_profile, scenario, staff_path,
)


@pytest.fixture(params=[REVIEWER, "member-a"])
def matching_command(scenario, request):
    client, world, summary = scenario
    first, second = summary["customers"]
    actor = request.param
    if actor == REVIEWER:
        # No assessment or workspace yet. Only a successful POST can create the first run.
        customer = second
        path = staff_path(customer)
        url = path + "/evaluations"
        payload = {"action": "evaluate"}
    else:
        customer = first
        ready_profile(client, world, customer)
        world.service("M03", "matching_inputs").set_catalog(*catalog(summary, datetime.now(timezone.utc)))
        world.tick()  # Finish automatic re-evaluation before measuring selection effects.
        path = MEMBER
        url = path + "/selection"
        payload = {"action": "select", "portfolio_refs": ["model-a"]}

    view = client.get(path, headers=auth(actor))
    assert view.status_code == 200
    if actor == REVIEWER:
        assert view.json()["evaluation_version"] is None
    else:
        assert view.json()["state"] == "eligible" and view.json()["handoff_id"] is None

    def submit(*versions, key="matching-precondition"):
        # A mapping would collapse repeated fields before the request reached the router.
        headers = [*auth(actor).items(), ("Idempotency-Key", key)]
        headers.extend(("If-Match", tag) for tag in versions)
        return client.post(url, headers=headers, json=payload)

    return submit, view.headers["ETag"], (world.tenant_id, customer["customer_id"])


def test_rejects_ambiguous_or_missing_version_without_writes(scenario, matching_command):
    _, world, _ = scenario
    submit, current, _ = matching_command
    repository = world.modules["M03"].repository
    before = repository.snapshot()
    for versions in (
        (), ("",), (f"{current}, {current}",), (f'{current}, "99"',),
        ("*",), (f"W/{current}",), ("1",), ('"0"',), ('"01"',), ('"1234567890123456789"',),
        (current, current), (current, '"99"'), ('"99"', current), ("", current), (current, ""),
    ):
        response = submit(*versions)
        after = repository.snapshot()
        if versions in ((), ("",)):
            assert (response.status_code, response.json()["code"]) == (428, "matching_version_required")
        else:
            assert response.status_code == 422, versions
            assert response.json()["code"] == "matching_invalid_version"
        assert after.matching_workspaces == before.matching_workspaces
        assert after.audit_events == before.audit_events
        assert after.outbox == before.outbox


def test_one_version_commits_once_replays_and_rejects_competing_key(scenario, matching_command):
    _, world, _ = scenario
    submit, current, subject = matching_command
    repository = world.modules["M03"].repository
    before = repository.snapshot()
    result = submit(current)
    assert result.status_code == 200 and result.headers["Idempotency-Replayed"] == "false"
    committed = repository.snapshot()
    workspace = committed.matching_workspaces[subject]
    assert workspace.version == int(current[1:-1]) + 1 == result.json()["version"]
    assert result.headers["ETag"] == f'"{workspace.version}"'
    assert len(workspace.receipts) == 1
    assert len(committed.audit_events) == len(before.audit_events) + 1
    assert len(committed.outbox) == len(before.outbox) + 1
    if subject not in before.matching_workspaces:
        assert len(workspace.runs) == result.json()["evaluation_version"] == 1
        assert not workspace.handoffs
    else:
        assert workspace.runs == before.matching_workspaces[subject].runs
        assert len(workspace.handoffs) == 1
        assert workspace.pending_handoff == result.json()["handoff_id"]
        assert workspace.handoffs[workspace.pending_handoff].portfolio_refs == ("model-a",)

    replay = submit(current)
    assert replay.status_code == 200 and replay.headers["Idempotency-Replayed"] == "true"
    assert replay.json() == result.json() and replay.headers["ETag"] == result.headers["ETag"]
    conflict = submit(current, key="competing-command")
    assert conflict.status_code == 412 and conflict.json()["code"] == "matching_version_conflict"
    assert repository.snapshot() == committed

    # Even an existing receipt must not be returned for competing preconditions.
    ambiguous = submit(current, result.headers["ETag"])
    assert ambiguous.status_code == 422 and ambiguous.json()["code"] == "matching_invalid_version"
    assert "Idempotency-Replayed" not in ambiguous.headers
    assert repository.snapshot() == committed
