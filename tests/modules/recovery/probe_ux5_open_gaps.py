"""Minimal reproductions of the UX5-OPS gaps for the acceptance review.

Not collected by the suites. Run G3 separately while restore remains blocked.
"""
from datetime import timedelta
import importlib.util
from pathlib import Path
from unittest.mock import Mock
from uuid import uuid4

import pytest

from modules.legendflow_delivery.ports import SendOutcome
from modules.publication.domain import OutboxEvent, utc_now
from modules.publication.repository import InMemoryRepository
from qa.test_ux_v4_recovery import QUEUE, auth, platform  # noqa: F401
from workers.tasks.legendflow_delivery.tasks import DispatchWorker
from workers.tasks.publication.tasks import LocalEventBus, OutboxPublisher, UnknownExternalResult

_path = Path(__file__).parents[1] / "legendflow_delivery/conftest.py"
_spec = importlib.util.spec_from_file_location("m09_open_gap_fixtures", _path)
fixtures = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(fixtures)
isolated_journal = fixtures.isolated_journal
m09 = fixtures.m09


@pytest.mark.parametrize("reply", ["original", "unknown", "wrong_key", "wrong_reference"])
def test_g18_a_delivery_sent_after_the_backup_is_looked_up_before_sending(m09, monkeypatch, reply):
    fixtures.set_entitlement(m09, state="active")
    fixtures.seed_publication(m09)
    fixtures.dispatch(m09)
    backup = m09["repository"].snapshot()
    channel = m09["channel_send"]
    channel.send, channel.lookup = Mock(wraps=channel.send), Mock(wraps=channel.lookup)
    assert DispatchWorker(m09["service"]).run_once("after-backup", fixtures.TENANT).accepted == 1
    assert (channel.lookup.call_count, channel.send.call_count) == (0, 1)

    original, = m09["repository"].snapshot().deliveries.values()
    key, ref = original.provider_idempotency_key, original.provider_message_ref
    assert key == channel.send.call_args.args[2] and ref
    m09["repository"].replace_for_test(backup)
    if reply != "original":
        monkeypatch.setenv("LONGHAO_DELIVERY_LOOKUP_ONLY", "1")
    if reply == "unknown":
        channel.lookup.return_value = SendOutcome("unknown")
    elif reply != "original":
        channel.lookup.return_value = SendOutcome(
            "accepted", ref if reply == "wrong_key" else "unrelated",
            idempotency_key=key if reply == "wrong_reference" else "unrelated",
        )
    worker = DispatchWorker(m09["service"])
    result = worker.run_once("restored", fixtures.TENANT)
    channel.lookup.assert_called_once_with(original.channel, key)
    channel.send.assert_called_once()
    if reply != "original":
        assert result.unknown == 1
        assert m09["repository"].snapshot().deliveries[fixtures.TENANT, original.id].provider_message_ref is None
        monkeypatch.delenv("LONGHAO_DELIVERY_LOOKUP_ONLY")
        m09["clock"].advance(60)
        channel.lookup.reset_mock(return_value=True)
        result = worker.run_once("confirmed", fixtures.TENANT)
        channel.lookup.assert_called_once_with(original.channel, key)
    assert result.accepted == 1
    restored, = m09["repository"].snapshot().deliveries.values()
    assert (restored.id, restored.provider_idempotency_key, restored.provider_message_ref) == (original.id, key, ref)
    channel.send.assert_called_once()


@pytest.mark.parametrize("kind, persona", [
    ("publication", "compliance-reviewer"), ("legendflow_sync", "delivery-operator"),
])
def test_g3_an_unknown_result_has_a_recovery_list(platform, kind, persona):  # noqa: F811
    client, _ = platform
    response = client.get(QUEUE, params={"kind": kind}, headers=auth(persona))
    assert response.status_code == 200, (response.status_code, response.json()["code"])


def test_g3_the_publication_outbox_already_keeps_an_unknown_result():
    """Passes today: the source fact exists, so G3 needs a reader and not a new outbox state."""
    now, repository, bus = utc_now(), InMemoryRepository(), LocalEventBus()
    event = OutboxEvent(
        event_id=str(uuid4()), event_type="publication.created", tenant_id=fixtures.TENANT,
        aggregate_type="publication", aggregate_id=str(uuid4()), aggregate_version=1, sequence_no=1,
        correlation_id=str(uuid4()), causation_id=None, idempotency_key="synthetic-publication",
        classification="internal", payload={}, occurred_at=now, emitted_at=now - timedelta(seconds=1),
    )
    repository.atomic(lambda state: state.outbox.update({(event.tenant_id, event.event_id): event}))
    bus.publish = Mock(side_effect=UnknownExternalResult(event.event_id))
    assert OutboxPublisher(repository, bus).run_once("worker").retried == 1
    kept = repository.read(lambda state: state.outbox[event.tenant_id, event.event_id])
    assert (kept.status, kept.last_error_code) == ("retry", "publisher_unknown")
    assert bus.lookup(event.event_id) == "not_found"
