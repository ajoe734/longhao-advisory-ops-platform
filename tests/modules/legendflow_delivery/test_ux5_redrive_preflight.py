"""UC-08-B redrive through the platform host, with synthetic authorities and channel."""
from datetime import timedelta
from unittest.mock import Mock, patch

import pytest

from longhao_platform.app import SyntheticAuthenticator
from longhao_platform.synthetic_identities import SyntheticPersona
from longhao_platform.synthetic_seed import onboard_customer, publish_research
from modules.legendflow_delivery.ports import SendOutcome
from tests.modules.legendflow_delivery.test_ux5_delivery_subflow_behavior import (
    _MutableClock,
    _auth,
    _m09_audits,
    _m09_deliveries_map,
    _m09_job_for_message,
    _pause_m09_dispatch,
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
    audit, = _m09_audits(seed, correlation_id=response.headers["X-Correlation-Id"])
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
