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
