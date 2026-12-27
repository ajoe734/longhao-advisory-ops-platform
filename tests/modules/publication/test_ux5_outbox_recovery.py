"""UX5-DELIVERY-DEV-19 minimal failing reproductions for M08 outbox recovery.

Before-fix anchor tests exercising only the formal worker entry
``OutboxPublisher.run_once`` against symbols present on base ``dev``.
"""
from __future__ import annotations

from unittest.mock import Mock, call

import pytest

from conftest import (
    TENANT,
    create_series,
    default_candidates,
    register_bundle_for,
    set_audience_for_series,
    signature_event,
    version_body,
)
from test_contract_worker_http import REPORT_A, SIGNATURE_A, _publish_one
from workers.tasks.publication.consumer import M08EventConsumer
from workers.tasks.publication.tasks import (
    LocalEventBus,
    OutboxPublisher,
    PublicationWorker,
)


def test_outbox_takeover_while_publish_in_flight_only_looks_up_original(m08, analyst):
    _publish_one(m08, analyst, "inflight-takeover-repro")
    repo, clock = m08["repository"], m08["clock"]
    (event,) = repo.snapshot().outbox.values()
    bus = Mock(spec=LocalEventBus)
    bus.lookup.side_effect = ["not_found", "accepted"]
    rival = OutboxPublisher(repo, bus, clock=clock)

    def delayed_publish(envelope):
        bus.publish.side_effect = None
        bus.publish.return_value = "accepted"
        clock.advance(31)
        rival.run_once("rival")
        return "accepted"

    bus.publish.side_effect = delayed_publish
    assert OutboxPublisher(repo, bus, clock=clock).run_once("slow").lease_lost == 1
    assert bus.publish.call_count == 1
    assert bus.lookup.call_args_list[:1] == [call(event.event_id)]
    (pending,) = repo.snapshot().outbox.values()
    assert (pending.status, pending.last_error_code) == ("retry", "publisher_unknown")
    clock.advance(2)
    assert rival.run_once("later").processed == 1
    assert bus.publish.call_count == 1
    assert bus.lookup.call_args_list == [call(event.event_id)] * 2


@pytest.mark.parametrize("mode", ["local_bus_timeout", "timeout_error"])
def test_outbox_timeout_retry_only_looks_up_original_without_blind_resend(m08, analyst, mode):
    _publish_one(m08, analyst, f"timeout-repro-{mode}")
    repo, clock = m08["repository"], m08["clock"]
    (event,) = repo.snapshot().outbox.values()
    bus = LocalEventBus()
    bus.publish = Mock(wraps=bus.publish)
    bus.lookup = Mock(wraps=bus.lookup)
    if mode == "local_bus_timeout":
        bus.failure_mode = "timeout"
    else:
        bus.publish.side_effect = TimeoutError("broker timeout")

    first = OutboxPublisher(repo, bus, clock=clock).run_once("worker-1")
    assert first.retried == 1
    assert bus.publish.call_count == 1

    bus.failure_mode = None
    bus.publish.side_effect = None
    bus.envelopes[event.event_id] = event.envelope()
    clock.advance(10)
    second = OutboxPublisher(repo, bus, clock=clock).run_once("worker-2")
    assert second.processed == 1
    assert bus.publish.call_count == 1
    assert bus.lookup.call_count >= 1
    assert bus.lookup.call_args_list[-1] == call(event.event_id)


def test_outbox_restore_before_attempt_queries_without_republishing(m08, analyst):
    _publish_one(m08, analyst, "restore-before-send-repro")
    repo, clock = m08["repository"], m08["clock"]
    backup = repo.snapshot()
    (event,) = backup.outbox.values()
    bus = Mock(wraps=LocalEventBus())
    assert OutboxPublisher(repo, bus, clock=clock).run_once("first").processed == 1

    repo.replace_for_test(backup)
    restart = OutboxPublisher(repo, bus, clock=clock)
    result = restart.run_once("restored")
    assert (bus.lookup.call_count, bus.publish.call_count) == (1, 1)
    assert bus.lookup.call_args == call(event.event_id)
    assert result.processed == 1
    assert repo.snapshot().outbox[(TENANT, event.event_id)].status == "published"


def test_outbox_rebuilt_for_same_recommendation_cannot_republish_or_adopt_old_receipt(m08, analyst):
    service, repo, clock = m08["service"], m08["repository"], m08["clock"]
    series = create_series(service, analyst, "rebuilt-repro-series").data
    version = service.create_recommendation_version(
        analyst, series["id"], version_body(REPORT_A), expected_version=1,
        idempotency_key="rebuilt-repro-version",
    ).data
    register_bundle_for(m08, version["id"], REPORT_A)
    set_audience_for_series(m08, series["id"], default_candidates(1))
    event = signature_event(REPORT_A, SIGNATURE_A)
    before_signature = repo.snapshot()
    bus = Mock(wraps=LocalEventBus())
    ids = []
    result = None
    for index in range(2):
        if index:
            repo.replace_for_test(before_signature)
        M08EventConsumer(service).consume(event)
        assert PublicationWorker(service).run_once("create").processed == 1
        (candidate,) = repo.snapshot().outbox.values()
        ids.append(candidate.event_id)
        result = OutboxPublisher(repo, bus, max_attempts=1, clock=clock).run_once("dispatch")
        if not index:
            assert result.processed == 1
    assert ids[0] != ids[1]
    assert (bus.publish.call_count, result.dead_lettered, result.processed) == (1, 1, 0)
    assert repo.snapshot().outbox[(TENANT, ids[1])].status == "dead_letter"
