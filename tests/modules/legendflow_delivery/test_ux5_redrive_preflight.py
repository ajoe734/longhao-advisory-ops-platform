"""UC-08-B redrive through the platform host, with synthetic authorities and channel."""
from dataclasses import replace
from datetime import timedelta
from unittest.mock import Mock, patch
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from longhao_platform.app import SyntheticAuthenticator
from longhao_platform.synthetic_identities import SyntheticPersona
from longhao_platform.synthetic_seed import Seeder, onboard_customer, publish_research
from modules.legendflow_delivery.domain import DependencyUnavailableError
from modules.legendflow_delivery.ports import SendOutcome
from tests.modules.legendflow_delivery.test_ux5_delivery_subflow_behavior import (
    _MutableClock,
    _auth,
    _m09_audits,
    _m09_deliveries_map,
    _m09_job_for_message,
    _pause_m09_dispatch,
    _publish_revised_research,
    _send_signed_receipt,
    delivery_host,  # noqa: F401
)
from workers.tasks.legendflow_delivery.tasks import DispatchWorker


@pytest.fixture
def failed_delivery(delivery_host):
    seed, _, _, config = delivery_host
    member = onboard_customer(seed, config, "member-a", "合成會員甲", "+886900008601")
    with _pause_m09_dispatch(seed.world):
        publication = publish_research(seed)
        service = seed.service("M09", "service")
        clock = _MutableClock()
        service._clock = clock
        channel = service.channel_send
        channel.send = Mock(wraps=channel.send)
        channel.lookup = Mock(wraps=channel.lookup)
        message = _m09_deliveries_map(seed)[member["customer_id"]]
        channel.queue(message.provider_idempotency_key, *[SendOutcome("rejected", error_code="temporary")] * 5)
        worker = DispatchWorker(service)
        for _ in range(5):
            assert worker.run_once("redrive-test", message.tenant_id).failed == 1
            clock.advance(60)
        message = _m09_deliveries_map(seed)[member["customer_id"]]
        job = _m09_job_for_message(seed, message.id)
        assert message.rendered_asset_id == publication["report_version_id"]
        assert message.status == "failed" and job.status == "dead_letter" and job.dead_letter_event_id
        assert channel.send.call_count == 5
        seed.world.tick()
        yield seed, clock, message, job


def _redrive(seed, job, key, *, role="delivery-supervisor", version=None, **changes):
    body = {
        "reason_code": "confirmed_failure",
        "expected_event_id": job.dead_letter_event_id,
        "approved_by": seed.actor(role),
        "revalidate_entitlement": True,
        "revalidate_content_expiry": True,
        **changes,
    }
    return seed.client.post(
        f"/api/v1/dead-letters/{job.id}/redrive", json=body,
        headers={**_auth(role), "If-Match": f'"{job.version if version is None else version}"',
                 "Idempotency-Key": key},
    )


def _work(service):
    return service.repository.read(lambda state: (
        state.jobs, state.deliveries, state.attempts, state.receipts, state.provider_pending, state.outbox,
    ))


def _assert_denied(seed, job, before, response, code):
    service = seed.service("M09", "service")
    assert response.status_code == 409 and response.json()["code"] == code
    audit, = _m09_audits(seed, correlation_id=response.json()["correlation_id"])
    assert (audit.action, audit.result, audit.reason_code) == ("redrive_delivery_event", "denied", code)
    assert (audit.aggregate_id, audit.aggregate_version) == (job.id, job.version)
    assert _work(service) == before
    assert DispatchWorker(service).run_once("after-denial", seed.world.tenant_id).leased == 0
    assert service.channel_send.send.call_count == 5
    service.channel_send.lookup.assert_not_called()


def test_expiry_removes_action_and_dead_letter_details_and_blocks_direct_post(failed_delivery, monkeypatch):
    seed, _, message, job = failed_delivery
    service = seed.service("M09", "service")
    # G3 remains open. Only a separate test principal with both roles may see the action.
    reader = SyntheticPersona("dlq-reader", "合成交付查核", "交付", frozenset({"delivery_operator", "delivery_supervisor"}))
    monkeypatch.setitem(SyntheticAuthenticator._principals, reader.authorization, reader.principal())
    assert seed.client.get("/api/v1/deliveries", headers=_auth("delivery-supervisor")).status_code == 403

    def listing():
        response = seed.client.get("/api/v1/deliveries?state=failed", headers={"Authorization": reader.authorization})
        assert response.status_code == 200
        row, = response.json()["items"]
        assert row["id"] == message.id
        return row

    service._clock = _MutableClock(message.expires_at - timedelta(seconds=1))
    active = listing()
    assert "redrive_delivery_event" in active["allowed_actions"]
    assert active["dead_letter"] == {"id": job.id, "event_id": job.dead_letter_event_id, "version": job.version}
    service._clock.advance(1)
    expired = listing()
    assert expired["allowed_actions"] == ["reconcile_delivery"] and "dead_letter" not in expired
    before = _work(service)
    with patch.object(service.publications, "report_readable", wraps=service.publications.report_readable) as check:
        response = _redrive(seed, job, "at-deadline")
        check.assert_not_called()
    _assert_denied(seed, job, before, response, "content_expired_cannot_redrive")


def test_unreadable_report_and_unavailable_authorities_leave_no_retry(failed_delivery):
    seed, _, message, job = failed_delivery
    service = seed.service("M09", "service")
    store = service.report_access
    before = _work(service)
    with patch.object(store, "content_sha256", return_value="0" * 64) as digest:
        response = _redrive(seed, job, "broken-digest")
        digest.assert_called_once_with(message.tenant_id, message.rendered_asset_id)
    _assert_denied(seed, job, before, response, "report_not_readable")

    # Fixing the store cannot turn the original denial into a successful replay.
    audits = _m09_audits(seed, action="redrive_delivery_event")
    with patch.object(store, "content_sha256", wraps=store.content_sha256) as digest:
        replay = _redrive(seed, job, "broken-digest")
        assert replay.status_code == 409 and replay.json()["code"] == "report_not_readable"
        digest.assert_not_called()
    assert _m09_audits(seed, action="redrive_delivery_event") == audits
    assert _work(service) == before

    for port, method, error, code in (
        (store, "content_sha256", TimeoutError(), "report_not_readable"),
        (service.publications, "report_readable", DependencyUnavailableError("offline"), "report_not_readable"),
        (service.publications, "get", TimeoutError(), "report_not_readable"),
        (service.publications, "permits", TimeoutError(), "entitlement_not_active_cannot_redrive"),
        (service.entitlements, "current", DependencyUnavailableError("offline"), "entitlement_not_active_cannot_redrive"),
    ):
        with patch.object(port, method, side_effect=error) as unavailable:
            response = _redrive(seed, job, f"unavailable-{method}")
            unavailable.assert_called_once()
        _assert_denied(seed, job, before, response, code)


def test_report_lookup_cannot_outlive_content_or_switch_supporting_versions(failed_delivery):
    seed, clock, message, job = failed_delivery
    service = seed.service("M09", "service")
    publications = service.publications
    original = publications.get(message.tenant_id, message.publication_id)
    digest = service.report_access.content_sha256
    before = _work(service)

    def replace_link(tenant, version):
        value = digest(tenant, version)
        publications.register(tenant, replace(original, report_version_ids=(*original.report_version_ids, str(uuid4()))))
        return value

    with patch.object(service.report_access, "content_sha256", side_effect=replace_link) as read:
        response = _redrive(seed, job, "supporting-version-changed")
        read.assert_called_once_with(message.tenant_id, message.rendered_asset_id)
    _assert_denied(seed, job, before, response, "report_not_readable")
    publications.register(message.tenant_id, original)

    def slow_read(tenant, version):
        clock.advance((message.expires_at - clock()).total_seconds())
        return digest(tenant, version)

    with patch.object(service.report_access, "content_sha256", side_effect=slow_read) as read:
        response = _redrive(seed, job, "expired-during-read")
        read.assert_called_once_with(message.tenant_id, message.rendered_asset_id)
    assert clock() == message.expires_at
    _assert_denied(seed, job, before, response, "content_expired_cannot_redrive")


def test_right_suspended_during_report_read_blocks_retry_before_event_arrives(failed_delivery):
    seed, _, message, job = failed_delivery
    service = seed.service("M09", "service")
    right, = seed.call("contract-operator", "GET", f"/customers/{message.customer_id}/entitlements").body["items"]
    assert right["id"] == message.entitlement_id
    evidence = seed.asset("suspend-during-read")
    digest = service.report_access.content_sha256
    before = _work(service)

    # A second client changes the actual M02 authority after the report guard
    # resolved eligibility. Delay event fan-out to isolate the live recheck.
    with TestClient(seed.client.app) as other, patch.object(seed.world, "tick"):
        def suspend(tenant, version):
            value = digest(tenant, version)
            Seeder(other, seed.world).call(
                "contract-supervisor", "POST", f"/entitlements/{right['id']}/suspension",
                {"reason_code": "hold", "evidence_ref": evidence.asset_id}, etag=f'"{right["version"]}"',
            )
            return value

        with patch.object(service.report_access, "content_sha256", side_effect=suspend) as read:
            response = _redrive(seed, job, "suspend-during-read")
            read.assert_called_once_with(message.tenant_id, message.rendered_asset_id)
        assert service.entitlements.current(message.tenant_id, message.entitlement_id).state != "active"
        _assert_denied(seed, job, before, response, "entitlement_not_active_cannot_redrive")
        denied = _redrive(seed, job, "already-suspended")
        _assert_denied(seed, job, before, denied, "entitlement_not_active_cannot_redrive")


def test_late_delivery_receipt_wins_during_preflight(failed_delivery):
    seed, _, message, job = failed_delivery
    service = seed.service("M09", "service")
    digest = service.report_access.content_sha256
    with TestClient(seed.client.app) as other:
        def receive(tenant, version):
            value = digest(tenant, version)
            _send_signed_receipt(Seeder(other, seed.world), message.to_api([]), provider_status="delivered")
            return value

        with patch.object(service.report_access, "content_sha256", side_effect=receive) as read:
            response = _redrive(seed, job, "receipt-during-read")
            read.assert_called_once_with(message.tenant_id, message.rendered_asset_id)
    assert response.status_code == 409 and response.json()["code"] == "delivery_not_failed"
    assert _m09_job_for_message(seed, message.id) == job
    updated = _m09_deliveries_map(seed)[message.customer_id]
    assert updated.status == "delivered" and updated.attempt_count == 5
    assert DispatchWorker(service).run_once("receipt-won", message.tenant_id).leased == 0
    assert service.channel_send.send.call_count == 5
    service.channel_send.lookup.assert_not_called()


def test_only_authorized_current_command_retries_original_once_with_newer_report_present(failed_delivery):
    seed, _, message, job = failed_delivery
    service = seed.service("M09", "service")
    worker = DispatchWorker(service)
    newer = _publish_revised_research(seed, "dev16-next", "另一份已發布研究")
    assert newer["report_version_id"] != message.rendered_asset_id
    assert worker.run_once("new-publication", message.tenant_id).accepted == 1
    assert service.channel_send.send.call_count == 6
    assert _m09_job_for_message(seed, message.id) == job

    before = _work(service)
    store = service.report_access
    with patch.object(service.entitlements, "current", wraps=service.entitlements.current) as right, patch.object(
        service.publications, "report_readable", wraps=service.publications.report_readable,
    ) as check:
        assert _redrive(seed, job, "operator-denied", role="delivery-operator").status_code == 403
        assert _redrive(seed, job, "actor-denied", approved_by=seed.actor("delivery-operator")).status_code == 403
        stale = _redrive(seed, job, "stale-job", version=job.version + 1)
        assert stale.status_code == 412 and stale.json()["current_version"] == job.version
        wrong = _redrive(seed, job, "wrong-event", expected_event_id=str(uuid4()))
        assert wrong.status_code == 409 and wrong.json()["code"] == "expected_event_id_mismatch"
        right.assert_not_called()
        check.assert_not_called()
    assert _work(service) == before

    with patch.object(store, "content_sha256", wraps=store.content_sha256) as digest, patch.object(
        store, "sign", wraps=store.sign,
    ) as sign:
        accepted = _redrive(seed, job, "retry-original")
        assert accepted.status_code == 202 and accepted.json()["event_id"] == job.dead_letter_event_id
        queued = _m09_job_for_message(seed, message.id)
        assert (queued.status, queued.version, queued.redriven_by) == (
            "retry", job.version + 1, seed.actor("delivery-supervisor"),
        )
        replay = _redrive(seed, job, "retry-original")
        assert replay.status_code == 202 and replay.json() == accepted.json()
        assert replay.headers["Idempotency-Replayed"] == "true"
        conflict = _redrive(seed, job, "retry-original", reason_code="changed")
        assert conflict.status_code == 409 and conflict.json()["code"] == "idempotency_conflict"
        assert _m09_job_for_message(seed, message.id) == queued
        assert service.channel_send.send.call_count == 6
        digest.assert_called_once_with(message.tenant_id, message.rendered_asset_id)
        digest.reset_mock()
        assert worker.run_once("original", message.tenant_id).accepted == 1
        assert worker.run_once("again", message.tenant_id).leased == 0
        digest.assert_called_once_with(message.tenant_id, message.rendered_asset_id)
        sign.assert_not_called()

    assert service.channel_send.send.call_count == 7
    service.channel_send.send.assert_called_with(
        message.channel, message.channel, message.provider_idempotency_key, message.rendered_sha256,
    )
    service.channel_send.lookup.assert_not_called()
    final = service.repository.read(lambda state: state.deliveries[message.tenant_id, message.id])
    assert (final.publication_id, final.rendered_asset_id, final.attempt_count, final.status) == (
        message.publication_id, message.rendered_asset_id, 6, "accepted",
    )
    success, = [e for e in _m09_audits(seed, action="redrive_delivery_event") if e.result == "succeeded"]
    assert (success.aggregate_id, success.aggregate_version) == (job.id, queued.version)


def test_link_breaking_after_acceptance_still_blocks_worker_send(failed_delivery):
    seed, _, message, job = failed_delivery
    service = seed.service("M09", "service")
    assert _redrive(seed, job, "readable-at-command").status_code == 202
    with patch.object(service.report_access, "content_sha256", return_value=None) as read:
        assert DispatchWorker(service).run_once("link-lost", message.tenant_id).suppressed == 1
        read.assert_called_once_with(message.tenant_id, message.rendered_asset_id)
    stopped = _m09_deliveries_map(seed)[message.customer_id]
    assert stopped.status == "suppressed" and stopped.suppression_reason == "report_not_readable"
    assert service.channel_send.send.call_count == 5
    service.channel_send.lookup.assert_not_called()
