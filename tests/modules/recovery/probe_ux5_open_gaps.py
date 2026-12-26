"""Minimal reproductions of the UX5-OPS gaps whose fix is outside this card.

Not collected by the suites. The G18 and G3 list cases fail until the gap is fixed.
"""
from datetime import timedelta
import importlib.util
from pathlib import Path
from unittest.mock import Mock
from uuid import uuid4

import pytest

from modules.publication.domain import OutboxEvent, utc_now
from modules.publication.repository import InMemoryRepository
from qa.test_ux_v4_recovery import QUEUE, auth, platform  # noqa: F401
from workers.tasks.legendflow_delivery.tasks import DispatchWorker
from workers.tasks.publication.tasks import LocalEventBus, OutboxPublisher, UnknownExternalResult

_path = Path(__file__).parents[1] / "legendflow_delivery/conftest.py"
_spec = importlib.util.spec_from_file_location("m09_open_gap_fixtures", _path)
fixtures = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(fixtures)
m09 = fixtures.m09


def test_g18_a_delivery_sent_after_the_backup_is_looked_up_before_sending(m09):
    fixtures.set_entitlement(m09, state="active")
    fixtures.seed_publication(m09)
    fixtures.dispatch(m09)
    backup = m09["repository"].snapshot()
    channel = m09["channel_send"]
    channel.send, channel.lookup = Mock(wraps=channel.send), Mock(wraps=channel.lookup)
    assert DispatchWorker(m09["service"]).run_once("after-backup", fixtures.TENANT).accepted == 1
    assert (channel.lookup.call_count, channel.send.call_count) == (0, 1)

    m09["repository"].replace_for_test(backup)
    assert DispatchWorker(m09["service"]).run_once("restored", fixtures.TENANT).accepted == 1

    keys = {call.args[2] for call in channel.send.call_args_list}
    assert len(keys) == 1
    assert (channel.lookup.call_count, channel.send.call_count) == (1, 1)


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
