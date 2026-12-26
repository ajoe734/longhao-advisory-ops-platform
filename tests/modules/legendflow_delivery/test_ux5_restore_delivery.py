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


@pytest.mark.parametrize("notice", [False, True])
@pytest.mark.parametrize("reply", [SendOutcome("unknown"), SendOutcome("rejected", idempotency_key="other")])
def test_failed_backup_lookup_does_not_authorize_new_send(m09, operator, notice, reply):
    from test_ux5_remaining_delivery_flows import confirm, decision, M09EventConsumer

    set_entitlement(m09)
    seed_publication(m09)
    dispatch(m09)
    service, port = m09["service"], m09["channel_send"]
    worker = DispatchWorker(service)
    repo = service.repository
    if notice:
        assert worker.run_once("original", TENANT).accepted == 1
        confirm(m09, next(iter(repo.snapshot().deliveries.values())))
        M09EventConsumer(repo, service).consume(decision("withdrawn"))
    row, = [m for m in repo.snapshot().deliveries.values() if m.is_notice == notice]
    port.send = Mock(side_effect=[SendOutcome("rejected"), SendOutcome("timeout"), SendOutcome("accepted")])
    worker.run_once("rejected", TENANT)
    backup = repo.snapshot()
    failed = backup.deliveries[TENANT, row.id]
    assert failed.status == "failed"
    m09["clock"].advance(60)
    assert worker.run_once("timeout", TENANT).unknown == 1
    repo.replace_for_test(backup)
    port.lookup = Mock(return_value=reply)
    service.reconcile_delivery(operator, row.id, {"reason_code": "verify"},
                               expected_version=failed.version, idempotency_key="verify-after-restore")
    worker.run_once("restore", TENANT)
    assert port.send.call_count == 2
    assert port.lookup.call_count == 2


def test_confirmed_webhook_survives_restore(m09):
    from test_ux5_remaining_delivery_flows import confirm

    set_entitlement(m09)
    seed_publication(m09)
    dispatch(m09)
    service, port = m09["service"], m09["channel_send"]
    worker = DispatchWorker(service)
    backup = service.repository.snapshot()
    port.send = Mock(return_value=SendOutcome("timeout"))
    assert worker.run_once("first", TENANT).unknown == 1
    row, = service.repository.snapshot().deliveries.values()
    row.provider_message_ref = "confirmed-ref"
    confirm(m09, row)
    assert service.repository.snapshot().deliveries[TENANT, row.id].status == "delivered"
    service.repository.replace_for_test(backup)
    port.lookup = Mock(return_value=SendOutcome("rejected", idempotency_key=row.provider_idempotency_key))
    assert worker.run_once("restore", TENANT).unknown == 1
    m09["clock"].advance(60)
    assert worker.run_once("retry", TENANT).unknown == 1
    port.send.assert_called_once()


@pytest.mark.parametrize("stop", ["expiry", "terminated", "withdrawn", "corrected"])
def test_restore_resolves_before_suppression(m09, stop):
    from test_ux5_remaining_delivery_flows import confirm, decision, M09EventConsumer

    set_entitlement(m09)
    seed_publication(m09)
    dispatch(m09)
    service, port = m09["service"], m09["channel_send"]
    worker = DispatchWorker(service)
    repo = service.repository
    backup = repo.snapshot()
    row, = backup.deliveries.values()
    port.send, port.lookup = Mock(wraps=port.send), Mock(wraps=port.lookup)
    assert worker.run_once("first", TENANT).accepted == 1
    repo.replace_for_test(backup)
    if stop == "expiry":
        m09["clock"].advance(30 * 86400)
    elif stop == "terminated":
        set_entitlement(m09, state="terminated")
    else:
        M09EventConsumer(repo, service).consume(decision(stop))
    assert worker.run_once("restore", TENANT).accepted == 1
    port.lookup.assert_called_once_with(row.channel, row.provider_idempotency_key)
    port.send.assert_called_once()
    if stop in {"withdrawn", "corrected"}:
        confirm(m09, repo.snapshot().deliveries[TENANT, row.id])
        notice, = [m for m in repo.snapshot().deliveries.values() if m.is_notice]
        assert notice.replaces_delivery_id == row.id


@pytest.mark.parametrize("sent,expected", [("invalid", "unknown"), ("timeout", "accepted")])
def test_immediate_lookup_validation(m09, sent, expected):
    set_entitlement(m09)
    seed_publication(m09)
    dispatch(m09)
    port = m09["channel_send"]
    port.send = Mock(return_value=SendOutcome(sent))
    port.lookup = Mock(return_value=SendOutcome("accepted", "legacy-ref"))
    result = DispatchWorker(m09["service"]).run_once("first", TENANT)
    assert getattr(result, expected) == 1
    port.send.assert_called_once()


def test_dead_letter_redrive_cannot_reuse_rejection_after_restore(m09, operator, supervisor):
    set_entitlement(m09)
    seed_publication(m09)
    dispatch(m09)
    service, port = m09["service"], m09["channel_send"]
    worker = DispatchWorker(service)
    repo = service.repository
    port.send = Mock(side_effect=[SendOutcome("rejected")] * 5 + [SendOutcome("timeout"), SendOutcome("accepted")])
    for _ in range(5):
        worker.run_once("rejected", TENANT)
        m09["clock"].advance(60)
    backup = repo.snapshot()
    job, = backup.jobs.values()
    row, = backup.deliveries.values()
    assert job.status == "dead_letter"

    def redrive():
        service.redrive_delivery_event(supervisor, job.id, {
            "approved_by": supervisor.actor_id, "expected_event_id": job.dead_letter_event_id,
            "revalidate_entitlement": True, "revalidate_content_expiry": True, "reason_code": "verified",
        }, expected_version=job.version, idempotency_key="redrive-original")
        worker.run_once("redrive", TENANT)

    redrive()
    assert port.send.call_count == 6
    repo.replace_for_test(backup)
    service.reconcile_delivery(operator, row.id, {"reason_code": "verify"},
                               expected_version=row.version, idempotency_key="verify-before-redrive")
    redrive()
    assert port.send.call_count == 6


def test_unavailable_journal_cannot_suppress_or_send(m09, tmp_path):
    from test_ux5_remaining_delivery_flows import decision, M09EventConsumer

    set_entitlement(m09)
    seed_publication(m09)
    dispatch(m09)
    service, port = m09["service"], m09["channel_send"]
    service.send_journal.path = tmp_path  # a directory cannot be opened as SQLite
    port.send, port.lookup = Mock(wraps=port.send), Mock(wraps=port.lookup)
    M09EventConsumer(service.repository, service).consume(decision("withdrawn"))
    assert DispatchWorker(service).run_once("restore", TENANT).unknown == 1
    port.lookup.assert_called_once()
    port.send.assert_not_called()


def test_acceptance_veto_precedes_outbox_commit(m09, monkeypatch):
    set_entitlement(m09)
    seed_publication(m09)
    dispatch(m09)
    service, port = m09["service"], m09["channel_send"]
    repo = service.repository
    job, = service.lease_jobs("lost", TENANT)
    row, = repo.snapshot().deliveries.values()
    port.send = Mock(wraps=port.send)
    atomic = repo.atomic

    def interrupt_commit(callback, *, scope):
        def interrupt(state):
            result = callback(state)
            if state.deliveries[TENANT, row.id].status == "accepted":
                raise RuntimeError("commit interrupted")
            return result
        return atomic(interrupt, scope=scope)

    with monkeypatch.context() as patch:
        patch.setattr(repo, "atomic", interrupt_commit)
        with pytest.raises(RuntimeError, match="commit interrupted"):
            service.process_job("lost", TENANT, job.id)
    assert not repo.snapshot().attempts
    port.lookup = Mock(return_value=SendOutcome("rejected", idempotency_key=row.provider_idempotency_key))
    m09["clock"].advance(60)
    worker = DispatchWorker(service)
    assert worker.run_once("restore", TENANT).unknown == 1
    port.lookup.return_value = SendOutcome("accepted", "final-ref", idempotency_key=row.provider_idempotency_key)
    m09["clock"].advance(60)
    assert worker.run_once("retry", TENANT).accepted == 1
    port.send.assert_called_once()


def test_second_confirmation_matches_bound_reference_without_key_echo(m09, operator):
    set_entitlement(m09)
    seed_publication(m09)
    dispatch(m09)
    service, port = m09["service"], m09["channel_send"]
    row, = service.repository.snapshot().deliveries.values()
    port.queue(row.provider_idempotency_key, SendOutcome("timeout"))
    port.send = Mock(wraps=port.send)
    assert DispatchWorker(service).run_once("timeout", TENANT).unknown == 1
    port.lookup = Mock(return_value=SendOutcome("accepted", "original-ref"))
    for index in range(2):
        row, = service.repository.snapshot().deliveries.values()
        service.reconcile_delivery(operator, row.id, {"reason_code": "verify"},
                                   expected_version=row.version, idempotency_key=f"verify-original-{index}")
    attempts = service.repository.snapshot().attempts.values()
    assert sum(a.outcome == "accepted" for a in attempts) == 2
    assert port.lookup.call_count == 2
    port.send.assert_called_once()


@pytest.mark.parametrize("invalid", ["   ", 7, "x" * 201, None])
def test_invalid_send_reference_requires_keyed_confirmation(m09, invalid):
    set_entitlement(m09)
    seed_publication(m09)
    dispatch(m09)
    service = m09["service"]
    backup = service.repository.snapshot()
    original, = backup.deliveries.values()
    key = original.provider_idempotency_key
    port = service.channel_send
    port.send = Mock(return_value=SendOutcome("accepted", invalid, idempotency_key=key))
    port.lookup = Mock(side_effect=[SendOutcome("accepted", invalid, idempotency_key=key),
                                    SendOutcome("accepted", "real-ref", idempotency_key=key)])
    worker = DispatchWorker(service)
    assert worker.run_once("first", TENANT).unknown == 1
    row, = service.repository.snapshot().deliveries.values()
    assert row.provider_message_ref is None
    service.repository.replace_for_test(backup)
    assert worker.run_once("restore", TENANT).accepted == 1
    row, = service.repository.snapshot().deliveries.values()
    assert row.provider_message_ref == "real-ref"
    assert port.lookup.call_count == 2
    port.send.assert_called_once()
