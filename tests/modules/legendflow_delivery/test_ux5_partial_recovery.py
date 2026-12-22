"""UC-08-B through the mounted M09 router, dispatch worker and synthetic channel."""

from collections import Counter
from dataclasses import replace
from datetime import timedelta
from unittest.mock import Mock
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from conftest import (
    MEMBER_A, MEMBER_B, NOW, PUBLICATION_X, REPORT_VERSION_X, SUPERVISOR, TENANT,
    dispatch, seed_publication, send_receipt, set_entitlement,
)
from modules.legendflow_delivery.domain import DependencyUnavailableError
from modules.legendflow_delivery.http import create_fastapi_router
from modules.legendflow_delivery.ports import RecipientSnapshot, SendOutcome
from workers.tasks.legendflow_delivery.tasks import DispatchWorker


SUCCESS, UNKNOWN, FAILED = MEMBER_A, MEMBER_B, "20000000-0000-0000-0000-000000000099"


def rows(client):
    page = client.get("/api/v1/deliveries")
    assert page.status_code == 200
    return {row["customer_id"]: row for row in page.json()["items"]}


def call(client, row, key, *, version=None, actor=SUPERVISOR, role="both"):
    letter = row.get("dead_letter")
    body = {"reason_code": "check_original"}
    if letter:
        path = f"/dead-letters/{letter['id']}/redrive"
        body.update(expected_event_id=letter["event_id"], approved_by=actor,
                    revalidate_entitlement=True, revalidate_content_expiry=True)
    else:
        path = f"/deliveries/{row['id']}/reconciliation"
    expected = version if version is not None else (letter or row)["version"]
    return client.post("/api/v1" + path, json=body, headers={
        "If-Match": f'"{expected}"', "Idempotency-Key": key, "X-Test-Role": role,
    })


def messages(env):
    return env["repository"].read(lambda store: {
        row.customer_id: row for row in store.deliveries.values()
    })


def assert_calls(env, *, failed=5, lookups=5, originally_unknown=1):
    keys = {row.provider_idempotency_key: member for member, row in messages(env).items()}
    port = env["channel_send"]
    assert Counter(keys[c.args[2]] for c in port.send.call_args_list) == {
        SUCCESS: 1, UNKNOWN: originally_unknown, FAILED: failed,
    }
    assert Counter(keys[c.args[1]] for c in port.lookup.call_args_list) == {UNKNOWN: lookups}


@pytest.fixture
def partial(m09, supervisor, operator):
    # Only the identity resolver and provider ports are synthetic. A supervisor needs
    # separate read permission to see the DLQ event on the official listing.
    staff = replace(supervisor, roles=supervisor.roles | operator.roles)
    app = FastAPI()
    app.include_router(create_fastapi_router(
        m09["service"], lambda req: operator if req.headers.get("X-Test-Role") == "operator" else staff,
    ), prefix="/api/v1")
    seed_publication(m09, valid_until=NOW + timedelta(hours=1))
    recipients = []
    for member in (SUCCESS, UNKNOWN, FAILED):
        entitlement = str(uuid4())
        set_entitlement(m09, customer_id=member, entitlement_id=entitlement)
        recipients.append(RecipientSnapshot(str(uuid4()), member, entitlement, 1, "active_entitlement"))
    m09["recipients"].set(TENANT, PUBLICATION_X, recipients)
    assert dispatch(m09).created == 3
    original = messages(m09)
    port = m09["channel_send"]
    port.send = Mock(wraps=port.send)
    port.lookup = Mock(wraps=port.lookup)
    port.queue(original[UNKNOWN].provider_idempotency_key, SendOutcome("timeout"))
    port.queue(original[FAILED].provider_idempotency_key, *[SendOutcome("rejected", error_code="rejected")] * 5)
    worker = DispatchWorker(m09["service"])
    for _ in range(5):  # reach dead letter through real bounded retries
        worker.run_once("ux5", TENANT)
        m09["clock"].advance(60)
    delivered = messages(m09)[SUCCESS]
    send_receipt(m09, {
        "event_id": str(uuid4()), "provider_message_ref": delivered.provider_message_ref,
        "delivery_id": delivered.id, "provider_status": "delivered",
        "provider_occurred_at": m09["clock"]().isoformat(), "provider_receipt_asset_id": str(uuid4()),
    }, idempotency_key="synthetic-delivered")
    assert_calls(m09)
    with TestClient(app) as client:
        page = rows(client)
        assert {k: row["state"] for k, row in page.items()} == {
            SUCCESS: "delivered", UNKNOWN: "unknown", FAILED: "failed",
        }
        assert page[SUCCESS]["allowed_actions"] == [] and page[SUCCESS]["read_at"] is None
        assert page[UNKNOWN]["allowed_actions"] == ["reconcile_delivery"]
        assert [k for k, row in page.items() if "dead_letter" in row] == [FAILED]
        assert "redrive_delivery_event" in page[FAILED]["allowed_actions"]
        yield client, page, worker


def test_only_failed_member_is_sent_again_even_after_lost_response(m09, partial):
    client, page, worker = partial
    before = messages(m09)
    assert dispatch(m09).skipped_existing == 3
    first = call(client, page[FAILED], "redrive-ux5-original")
    replay = call(client, page[FAILED], "redrive-ux5-original")
    assert first.status_code == replay.status_code == 202
    assert first.json() == replay.json() and replay.headers["Idempotency-Replayed"] == "true"
    assert first.json()["event_id"] == page[FAILED]["dead_letter"]["event_id"]
    assert "dead_letter" not in rows(client)[FAILED]
    assert call(client, page[FAILED], "redrive-ux5-stale").status_code == 412
    assert worker.run_once("ux5", TENANT).accepted == 1
    assert worker.run_once("ux5", TENANT).leased == 0
    assert_calls(m09, failed=6)
    current = rows(client)
    assert current[FAILED]["state"] == "accepted" and current[FAILED]["delivered_at"] is None
    assert current[SUCCESS] == page[SUCCESS] and current[UNKNOWN] == page[UNKNOWN]
    assert current[SUCCESS]["receipts"][0]["state"] == "delivered"
    assert current[UNKNOWN]["receipts"] == current[FAILED]["receipts"] == []
    for member, message in messages(m09).items():
        assert message.id == before[member].id == current[member]["id"]
        assert message.publication_id == PUBLICATION_X and message.rendered_asset_id == REPORT_VERSION_X
        assert message.provider_idempotency_key == before[member].provider_idempotency_key
        assert message.rendered_sha256 == before[member].rendered_sha256 == current[member]["content_sha256"]
        assert message.entitlement_id == before[member].entitlement_id


def test_competing_lookup_confirms_failure_on_the_same_delivery(m09, partial):
    client, page, worker = partial
    original = page[UNKNOWN]
    m09["channel_send"].lookup.return_value = SendOutcome("rejected", error_code="provider_rejected")
    assert call(client, original, "lookup-first").status_code == 202
    stale = call(client, original, "lookup-second")
    assert stale.status_code == 412
    current = rows(client)[UNKNOWN]
    assert current["id"] == original["id"] and current["state"] == "failed"
    assert current["version"] == stale.json()["current_version"] == original["version"] + 1
    assert "redrive_delivery_event" in current["allowed_actions"]
    assert_calls(m09, lookups=6)
    accepted = call(client, current, "retry-confirmed-failure")
    assert accepted.status_code == 202
    assert accepted.json()["event_id"] == current["dead_letter"]["event_id"]
    assert worker.run_once("ux5", TENANT).accepted == 1
    assert worker.run_once("ux5", TENANT).leased == 0
    assert_calls(m09, lookups=6, originally_unknown=2)
    after = rows(client)
    assert after[UNKNOWN]["state"] == "accepted"
    assert after[SUCCESS] == page[SUCCESS] and after[FAILED] == page[FAILED]


def test_failed_lookup_and_replay_query_only_the_unknown_original(m09, partial):
    client, page, _ = partial
    row = page[UNKNOWN]
    assert call(client, row, "reconcile-ux5-stale", version=row["version"] - 1).status_code == 412
    assert_calls(m09)
    port = m09["channel_send"]
    port.lookup.side_effect = DependencyUnavailableError("provider lookup unavailable", code="lookup_unavailable")
    failed = call(client, row, "reconcile-ux5-original")
    assert failed.status_code == 503 and failed.json()["code"] == "lookup_unavailable"
    assert rows(client) == page
    assert_calls(m09, lookups=6)
    port.lookup.side_effect = None
    still_unknown = call(client, row, "reconcile-ux5-original")
    assert still_unknown.status_code == 202 and still_unknown.json()["state"] == "unknown"
    assert call(client, row, "reconcile-ux5-original").headers["Idempotency-Replayed"] == "true"
    assert_calls(m09, lookups=7)
    port.seed_accepted(messages(m09)[UNKNOWN].provider_idempotency_key, "original-reference")
    found = call(client, rows(client)[UNKNOWN], "reconcile-ux5-next-version").json()
    assert found["state"] == "accepted" and found["id"] == row["id"]
    assert found["customer_id"] == UNKNOWN and found["provider_message_ref"] == "original-reference"
    assert rows(client)[FAILED] == page[FAILED]
    assert_calls(m09, lookups=8)


@pytest.mark.parametrize(("when", "cause"), [
    ("command", "entitlement"), ("command", "expiry"), ("worker", "entitlement"), ("worker", "expiry"),
])
def test_recheck_before_enqueue_and_before_sending(m09, partial, when, cause):
    client, page, worker = partial
    row = page[FAILED]
    if when == "worker":
        assert call(client, row, "redrive-ux5-enqueue").status_code == 202
    if cause == "expiry":
        m09["clock"].advance(3600)
        code, state = "content_expired_cannot_redrive", "expired"
    else:
        set_entitlement(m09, entitlement_id=row["entitlement_id"], customer_id=FAILED, state="revoked")
        code, state = "entitlement_not_active_cannot_redrive", "suppressed"
    if when == "command":
        response = call(client, row, "redrive-ux5-blocked")
        assert response.status_code == 409 and response.json()["code"] == code
    worker.run_once("ux5", TENANT)
    assert rows(client)[FAILED]["state"] == (state if when == "worker" else "failed")
    assert_calls(m09)


def test_approval_field_cannot_grant_authority_or_change_actor(m09, partial, operator):
    client, page, worker = partial
    row = page[FAILED]
    assert call(client, row, "redrive-ux5-forbidden", role="operator").status_code == 403
    assert call(client, row, "redrive-ux5-spoof", actor=operator.actor_id).status_code == 403
    assert worker.run_once("ux5", TENANT).leased == 0
    assert rows(client) == page
    assert_calls(m09)


@pytest.mark.parametrize(("member", "code"), [(SUCCESS, "job_not_dead_letter"), (UNKNOWN, "delivery_not_failed")])
def test_server_rejects_redrive_even_if_a_hidden_job_is_submitted(m09, partial, member, code):
    client, page, worker = partial
    row = page[member]
    job = m09["repository"].read(lambda state: state.jobs[TENANT, state.job_by_message[TENANT, row["id"]]])
    letter = {"id": job.id, "version": job.version, "event_id": job.dead_letter_event_id or str(uuid4())}
    response = call(client, {**row, "dead_letter": letter}, "redrive-ux5-wrong-state")
    assert response.status_code == 409 and response.json()["code"] == code
    assert worker.run_once("ux5", TENANT).leased == 0
    assert rows(client) == page
    assert_calls(m09)
