"""UX5-MATCH-DEV: the staff route, receipts and matching history in the synthetic M03 runtime."""
from datetime import datetime, timezone

from qa.test_ux_v4_matching import (
    REVIEWER, auth, authority, catalog, command, matching_snapshot, ready_profile, scenario, staff_path,
)


def test_lost_evaluation_read_current_and_replay_preserve_one_run(scenario):
    client, world, summary = scenario
    customer = summary["customers"][0]
    path = staff_path(customer)
    ready_profile(client, world, customer)
    inputs = world.service("M03", "matching_inputs")
    listings, offers = catalog(summary, datetime.now(timezone.utc))
    inputs.set_catalog(listings[:2], offers[:2])
    before = client.get(path, headers=auth(REVIEWER))
    assert before.json()["stale"]
    original, audits, events = matching_snapshot(world, customer)

    def submit():
        return command(client, path + "/evaluations", REVIEWER, before, {"action": "evaluate"}, key="lost-evaluation")

    # Discard the committed response. Reconciliation uses the unqualified staff GET.
    assert submit().status_code == 200
    current = client.get(path, headers=auth(REVIEWER))
    body = current.json()
    assert body["version"] == before.json()["version"] + 1
    assert body["evaluation_version"] == before.json()["evaluation_version"] + 1
    assert body["state"] == "eligible" and not body["stale"]
    committed = matching_snapshot(world, customer)
    workspace, after_audits, after_events = committed
    assert len(workspace.runs) == len(original.runs) + 1
    assert len(workspace.receipts) == len(original.receipts) + 1
    assert len(after_audits) == len(audits) + 1 and len(after_events) == len(events) + 1

    replay = submit()
    assert replay.headers["Idempotency-Replayed"] == "true" and replay.json() == body
    # Change the source after the POST middleware has run its synthetic refresh worker.
    inputs.set_catalog((), ())
    stale = client.get(path, headers=auth(REVIEWER))
    assert stale.json()["stale"] and stale.json()["reason"] == "evaluation_stale"
    assert stale.json()["version"] == body["version"]
    assert matching_snapshot(world, customer) == committed

    # Counterexample to retrying with a fresh key and the reloaded version.
    second = command(client, path + "/evaluations", REVIEWER, stale, {"action": "evaluate"}, key="new-intent")
    assert second.json()["evaluation_version"] == body["evaluation_version"] + 1
    assert second.json()["state"] == "no_match" and second.json()["reason"] == "no_eligible_listing"
    inputs.set_catalog(None, None)
    unavailable = command(client, path + "/evaluations", REVIEWER, second, {"action": "evaluate"})
    assert unavailable.json()["state"] == "needs_review" and unavailable.json()["reason"] == "source_unavailable"


def test_unchanged_current_view_does_not_prove_the_command_failed(scenario):
    client, world, summary = scenario
    customer = summary["customers"][0]
    path = staff_path(customer)
    before = client.get(path, headers=auth(REVIEWER))
    workspace, audits, events = matching_snapshot(world, customer)
    result = command(client, path + "/evaluations", REVIEWER, before, {"action": "evaluate"}, key="same-inputs")
    assert result.status_code == 200 and result.headers["Idempotency-Replayed"] == "false"
    current = client.get(path, headers=auth(REVIEWER))
    assert current.json() == before.json() and current.headers["ETag"] == before.headers["ETag"]
    updated, new_audits, new_events = matching_snapshot(world, customer)
    assert updated.runs == workspace.runs and len(updated.receipts) == len(workspace.receipts) + 1
    assert len(new_audits) == len(audits) + 1 and len(new_events) == len(events) + 1


def test_clarification_advances_cas_only_and_denied_reads_cannot_recover_receipts(scenario, authority):
    client, world, summary = scenario
    customer = summary["customers"][0]
    path = staff_path(customer)
    before = client.get(path, headers=auth(REVIEWER))

    def clarify():
        return command(client, path + "/evaluations", REVIEWER, before, {"action": "request_clarification"},
                       key="lost-clarification")

    assert clarify().status_code == 200
    current = client.get(path, headers=auth(REVIEWER)).json()
    assert current["clarification_requested"] and current["version"] == before.json()["version"] + 1
    assert current["evaluation_version"] == before.json()["evaluation_version"]
    committed = matching_snapshot(world, customer)
    conflict = command(client, path + "/evaluations", REVIEWER, before, {"action": "evaluate"})
    assert conflict.status_code == 412 and conflict.json()["code"] == "matching_version_conflict"
    assert clarify().headers["Idempotency-Replayed"] == "true"
    authority.rows.clear()
    assert clarify().status_code == 403
    assert client.get(path, headers=auth(REVIEWER)).status_code == 403
    history = client.get(path, headers=auth(REVIEWER), params={"evaluation_version": current["evaluation_version"]})
    assert history.status_code == 403
    assert matching_snapshot(world, customer) == committed
