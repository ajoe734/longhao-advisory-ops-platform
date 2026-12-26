"""Exercise the public worker against an earlier queue and a surviving provider."""
from unittest.mock import Mock

import pytest

from conftest import TENANT, dispatch, seed_publication, set_entitlement
from modules.legendflow_delivery.ports import SendJournal, SendOutcome
from workers.tasks.legendflow_delivery.tasks import DispatchWorker


@pytest.mark.parametrize("reply", [
    None, ConnectionError(), SendOutcome("rejected", "foreign-ref"), SendOutcome("accepted", "foreign-ref"),
    SendOutcome("unknown"), TimeoutError(), SendOutcome("rejected", idempotency_key="other"),
    SendOutcome("accepted", "unrelated", idempotency_key="other"),
])
def test_restore_before_first_attempt(m09, reply, monkeypatch, tmp_path):
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))
    service = m09["service"]
    service.send_journal = SendJournal()
    set_entitlement(m09, state="active")
    seed_publication(m09)
    dispatch(m09)
    backup = service.repository.snapshot()
    message, = backup.deliveries.values()
    port = m09["channel_send"]
    port.send = Mock(wraps=port.send)
    port.lookup = Mock(wraps=port.lookup)
    assert DispatchWorker(service).run_once("first", TENANT).accepted == 1
    port.lookup.assert_not_called()
    service.repository.replace_for_test(backup)
    service.send_journal = SendJournal()
    if isinstance(reply, Exception):
        port.lookup.side_effect = reply
    elif reply:
        port.lookup.return_value = reply
    result = DispatchWorker(service).run_once("restore", TENANT)
    port.lookup.assert_called_once_with(message.channel, message.provider_idempotency_key)
    if reply is None:
        assert result.accepted == 1
    else:
        assert result.unknown == 1
        m09["clock"].advance(60)
        assert DispatchWorker(service).run_once("retry", TENANT).unknown == 1
    port.send.assert_called_once()


def test_restore_contradictory_rejection_cannot_unlock_send(m09, operator):
    """Even a key echo cannot repudiate an acceptance under a different reference."""
    set_entitlement(m09)
    seed_publication(m09)
    dispatch(m09)
    service, port = m09["service"], m09["channel_send"]
    backup = service.repository.snapshot()
    row, = backup.deliveries.values()
    port.send = Mock(wraps=port.send)
    worker = DispatchWorker(service)
    assert worker.run_once("first", TENANT).accepted == 1
    service.repository.replace_for_test(backup)
    port.lookup = Mock(return_value=SendOutcome("rejected", "foreign", idempotency_key=row.provider_idempotency_key))
    assert worker.run_once("restore", TENANT).unknown == 1
    current, = service.repository.snapshot().deliveries.values()
    result = service.reconcile_delivery(operator, row.id, {"reason_code": "verify"},
                                        expected_version=current.version, idempotency_key="recheck-recovery")
    assert result.data["state"] == "unknown" and result.data["provider_message_ref"] is None
    m09["clock"].advance(60)
    assert worker.run_once("retry", TENANT).unknown == 1
    port.send.assert_called_once()


def test_lookup_error_cannot_fabricate_original_send_timeout(m09, operator):
    set_entitlement(m09)
    seed_publication(m09)
    dispatch(m09)
    service, port = m09["service"], m09["channel_send"]
    message, = service.repository.snapshot().deliveries.values()
    port.queue(message.provider_idempotency_key, SendOutcome("unknown"))
    port.send = Mock(wraps=port.send)
    worker = DispatchWorker(service)
    assert worker.run_once("first", TENANT).unknown == 1
    port.lookup = Mock(side_effect=[
        SendOutcome("unknown", error_code="provider_send_timeout"),
        SendOutcome("accepted", "unbound"),
        SendOutcome("rejected", "foreign"),
    ])
    for index in range(3):
        row, = service.repository.snapshot().deliveries.values()
        response = service.reconcile_delivery(operator, row.id, {"reason_code": "verify"},
                                              expected_version=row.version, idempotency_key=f"verify-error-{index}")
        assert response.data["state"] == "unknown"
        assert response.data["provider_message_ref"] is None
    port.send.assert_called_once()
