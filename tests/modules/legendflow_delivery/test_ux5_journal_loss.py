"""Exercise a lost volume and replay from before there was a delivery row."""
from unittest.mock import Mock

import pytest

from conftest import TENANT, dispatch, seed_publication, set_entitlement
from modules.legendflow_delivery.ports import SendJournal, SendOutcome
from workers.tasks.legendflow_delivery.tasks import DispatchWorker


@pytest.fixture
def prepared(m09, tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "original"))
    monkeypatch.delenv("LONGHAO_DELIVERY_LOOKUP_ONLY", raising=False)
    service = m09["service"]
    service.send_journal = SendJournal()
    set_entitlement(m09, state="active")
    seed_publication(m09)
    before = service.repository.snapshot()
    dispatch(m09)
    backup = service.repository.snapshot()
    port = m09["channel_send"]
    port.send = Mock(wraps=port.send)
    port.lookup = Mock(wraps=port.lookup)
    return service, port, DispatchWorker(service), before, backup


@pytest.mark.parametrize("fault", ["empty", "unrelated"])
def test_restored_queue_requires_existing_reservation(prepared, tmp_path, fault):
    service, port, worker, _, backup = prepared
    original, = backup.deliveries.values()
    assert worker.run_once("first", TENANT).accepted == 1
    port.lookup.assert_not_called()
    service.repository.replace_for_test(backup)
    journal = service.send_journal
    wrong = tmp_path / "new" / "delivery.sqlite3"
    journal.path = wrong
    if fault == "unrelated":
        journal.confirm(TENANT, original.id, "other-key", "unrelated")
    assert worker.run_once("restored", TENANT).accepted == 1
    port.lookup.assert_called_once_with(original.channel, original.provider_idempotency_key)
    port.send.assert_called_once()


@pytest.mark.parametrize("answer", [
    SendOutcome("unknown"), SendOutcome("rejected"), SendOutcome("accepted"),
    SendOutcome("accepted", "wrong-key", idempotency_key="other"),
    SendOutcome("accepted", "unbound"),
    SendOutcome("accepted", "   "),
])
def test_missing_history_does_not_authorize_a_retry(prepared, m09, tmp_path, answer):
    service, port, worker, _, backup = prepared
    assert worker.run_once("first", TENANT).accepted == 1
    service.repository.replace_for_test(backup)
    service.send_journal.path = tmp_path / "lost" / "delivery.sqlite3"
    port.lookup.return_value = answer
    for attempt in range(2):
        assert worker.run_once(f"retry-{attempt}", TENANT).unknown == 1
        m09["clock"].advance(60)
    assert port.lookup.call_count == 2
    port.send.assert_called_once()


@pytest.mark.parametrize("setting", ["1", "unexpected", ""])
def test_replay_before_enqueue_uses_provider_key_in_recovery(prepared, m09, monkeypatch, setting):
    service, port, worker, before, backup = prepared
    original, = backup.deliveries.values()
    assert worker.run_once("first", TENANT).accepted == 1
    service.repository.replace_for_test(before)
    monkeypatch.setenv("LONGHAO_DELIVERY_LOOKUP_ONLY", setting)
    service.send_journal = SendJournal()
    dispatch(m09)
    rebuilt, = service.repository.snapshot().deliveries.values()
    assert rebuilt.id != original.id
    assert rebuilt.provider_idempotency_key == original.provider_idempotency_key
    assert worker.run_once("restored", TENANT).accepted == 1
    port.lookup.assert_called_once_with(original.channel, original.provider_idempotency_key)
    port.send.assert_called_once()


def test_recovery_unknown_and_new_process_cannot_dispatch_replayed_job(prepared, m09, monkeypatch):
    service, port, worker, before, _ = prepared
    service.repository.replace_for_test(before)
    monkeypatch.setenv("LONGHAO_DELIVERY_LOOKUP_ONLY", "1")
    service.send_journal = SendJournal()
    dispatch(m09)
    restored = service.repository.snapshot()
    assert worker.run_once("recovering", TENANT).unknown == 1
    monkeypatch.delenv("LONGHAO_DELIVERY_LOOKUP_ONLY")
    service.send_journal = SendJournal()
    service.repository.replace_for_test(restored)
    assert worker.run_once("after-recovery", TENANT).unknown == 1
    assert port.lookup.call_count == 2
    port.send.assert_not_called()


def test_preexisting_job_is_lookup_only_even_if_original_volume_is_intact(prepared, monkeypatch):
    service, port, worker, _, _ = prepared
    monkeypatch.setenv("LONGHAO_DELIVERY_LOOKUP_ONLY", "1")
    service.send_journal = SendJournal()
    assert worker.run_once("recovering", TENANT).unknown == 1
    port.lookup.assert_called_once()
    port.send.assert_not_called()


def test_volume_switch_between_prepare_and_claim(prepared, tmp_path, monkeypatch):
    service, port, worker, _, backup = prepared
    original, = backup.deliveries.values()
    journal = service.send_journal
    claim = journal.claim
    wrong = tmp_path / "new" / "delivery.sqlite3"

    def switched(*args):
        journal.path = wrong
        return claim(*args)

    monkeypatch.setattr(journal, "claim", switched)
    assert worker.run_once("first", TENANT).unknown == 1
    assert journal.path == wrong
    port.lookup.assert_called_once_with(original.channel, original.provider_idempotency_key)
    port.send.assert_not_called()


def test_replaying_with_a_new_id_cannot_claim_an_attempted_provider_key(prepared, m09):
    service, port, worker, before, backup = prepared
    original, = backup.deliveries.values()
    assert worker.run_once("first", TENANT).accepted == 1
    service.repository.replace_for_test(before)
    dispatch(m09)
    rebuilt, = service.repository.snapshot().deliveries.values()
    assert rebuilt.id != original.id and rebuilt.provider_idempotency_key == original.provider_idempotency_key
    assert worker.run_once("rebuilt", TENANT).accepted == 1
    port.lookup.assert_called_once_with(original.channel, original.provider_idempotency_key)
    port.send.assert_called_once()


def test_rebuilt_id_must_match_previous_provider_reference(prepared, m09):
    service, port, worker, before, backup = prepared
    original, = backup.deliveries.values()
    assert worker.run_once("first", TENANT).accepted == 1
    service.repository.replace_for_test(before)
    dispatch(m09)
    port.lookup.return_value = SendOutcome("accepted", "different", idempotency_key=original.provider_idempotency_key)
    assert worker.run_once("rebuilt", TENANT).unknown == 1
    port.send.assert_called_once()


@pytest.mark.parametrize("reload_earlier", [False, True])
def test_recovery_hold_survives_removing_setting(prepared, m09, monkeypatch, reload_earlier):
    service, port, worker, _, backup = prepared
    monkeypatch.setenv("LONGHAO_DELIVERY_LOOKUP_ONLY", "1")
    service.send_journal = SendJournal()
    assert worker.run_once("restore", TENANT).unknown == 1
    monkeypatch.delenv("LONGHAO_DELIVERY_LOOKUP_ONLY")
    service.send_journal = SendJournal()
    if reload_earlier:
        service.repository.replace_for_test(backup)
    port.lookup.return_value = SendOutcome("rejected")
    for index in range(2):
        m09["clock"].advance(60)
        assert worker.run_once(f"verify-{index}", TENANT).unknown == 1
    assert port.lookup.call_count == 3
    port.send.assert_not_called()


@pytest.mark.parametrize("failure", ["volume", "commit"])
def test_consumer_retry_after_reservation_or_business_commit_failure(prepared, tmp_path, monkeypatch, failure):
    from conftest import PUBLICATION_X, REPORT_VERSION_X, SIGNATURE_X
    from test_contract_worker_http import _envelope
    from workers.tasks.legendflow_delivery.consumer import M09EventConsumer

    service, port, worker, before, _ = prepared
    service.repository.replace_for_test(before)
    consumer = M09EventConsumer(service.repository, service)
    event = _envelope("publication.created", "publication", PUBLICATION_X, {
        "publication_id": PUBLICATION_X, "report_version_id": REPORT_VERSION_X, "signature_id": SIGNATURE_X,
        "audience_snapshot_id": "32000000-0000-0000-0000-000000000001",
        "bundle_manifest_sha256": "c" * 64, "valid_until": "2027-11-23T01:02:03Z",
    })
    with monkeypatch.context() as scope:
        if failure == "volume":
            scope.setattr(service.send_journal, "path", tmp_path)
            retry = consumer.consume(event)
            assert retry.status == "retry" and retry.result_code == "send_journal_unavailable"
        else:
            def interrupt(*args, **kwargs):
                raise RuntimeError("synthetic rollback before inbox commit")

            scope.setattr(consumer, "_finalize", interrupt)
            with pytest.raises(RuntimeError, match="synthetic rollback"):
                consumer.consume(event)
    assert service.repository.snapshot() == before
    port.send.assert_not_called()
    assert consumer.consume(event).status == "applied"
    assert consumer.consume(event).status == "duplicate"
    assert worker.run_once("recovered", TENANT).accepted == 1
    port.send.assert_called_once()


def test_operator_timeout_during_restore_vetoes_future_send(prepared, monkeypatch, operator):
    from modules.legendflow_delivery.domain import DependencyUnavailableError

    service, port, worker, _, backup = prepared
    original, = backup.deliveries.values()
    monkeypatch.setenv("LONGHAO_DELIVERY_LOOKUP_ONLY", "1")
    service.send_journal = SendJournal()
    port.lookup.side_effect = TimeoutError()
    with pytest.raises(DependencyUnavailableError) as exc:
        service.reconcile_delivery(operator, original.id, {"reason_code": "verify"},
                                   expected_version=original.version, idempotency_key="verify-on-restore")
    assert exc.value.code == "lookup_unavailable"
    assert service.repository.snapshot() == backup
    monkeypatch.delenv("LONGHAO_DELIVERY_LOOKUP_ONLY")
    service.send_journal = SendJournal()
    port.lookup.side_effect = None
    assert worker.run_once("after-recovery", TENANT).unknown == 1
    assert port.lookup.call_count == 2
    port.send.assert_not_called()


def test_claim_is_scoped_to_tenant_and_never_reset_by_reservation(prepared):
    service, _, _, _, backup = prepared
    original, = backup.deliveries.values()
    journal = service.send_journal
    key = original.provider_idempotency_key
    assert journal.claim(TENANT, original.id, key, 0)
    for message in [original.id, "new-id"]:
        journal.reserve(TENANT, message, key)
        assert not journal.claim(TENANT, message, key, 0)
    journal.reserve("another-tenant", original.id, key)
    assert journal.claim("another-tenant", original.id, key, 0)


@pytest.mark.parametrize("attempted", [True, False])
def test_upgrade_without_key_history(prepared, m09, attempted):
    import sqlite3
    from contextlib import closing

    service, port, worker, before, backup = prepared
    if attempted:
        assert worker.run_once("legacy", TENANT).accepted == 1
    # Recreate the pre-upgrade schema from the actual journal. Legacy producers
    # never reserved unattempted jobs and never indexed the channel key.
    with closing(sqlite3.connect(service.send_journal.path)) as db, db:
        db.execute("DROP TABLE provider_guard")
        db.execute("DELETE FROM dispatch WHERE generation=-1")
    service.send_journal = SendJournal()
    if attempted:
        service.repository.replace_for_test(before)
        dispatch(m09)
        assert worker.run_once("rebuilt", TENANT).accepted == 1
        port.send.assert_called_once()
    else:
        service.repository.replace_for_test(backup)
        assert worker.run_once("old-queue", TENANT).unknown == 1
        port.send.assert_not_called()
    port.lookup.assert_called_once()


@pytest.mark.parametrize("loss", ["reserved_snapshot", "both"])
def test_recovery_with_rolled_back_journal_and_202(prepared, m09, monkeypatch, operator, loss):
    service, port, worker, before, backup = prepared
    path = service.send_journal.path
    queued = path.read_bytes()
    assert worker.run_once("original", TENANT).accepted == 1
    monkeypatch.setenv("LONGHAO_DELIVERY_LOOKUP_ONLY", "1")
    if loss == "both":
        path.unlink()
        service.repository.replace_for_test(before)
    else:
        path.write_bytes(queued)
        service.repository.replace_for_test(backup)
    service.send_journal = SendJournal()
    if loss == "both":
        dispatch(m09)
    row, = service.repository.snapshot().deliveries.values()
    original, = backup.deliveries.values()
    assert (row.id != original.id) == (loss == "both")
    assert row.provider_idempotency_key == original.provider_idempotency_key
    port.lookup.return_value = SendOutcome("unknown")
    result = service.reconcile_delivery(operator, row.id, {"reason_code": "verify"},
                                        expected_version=row.version, idempotency_key="check-original")
    assert result.status == 202 and result.data["state"] == "queued"
    monkeypatch.delenv("LONGHAO_DELIVERY_LOOKUP_ONLY")
    service.send_journal = SendJournal()
    assert worker.run_once("restart", TENANT).unknown == 1
    m09["clock"].advance(60)
    port.lookup.return_value = SendOutcome("accepted", "ref", idempotency_key=row.provider_idempotency_key)
    assert worker.run_once("verify", TENANT).accepted == 1
    assert port.lookup.call_count == 3
    port.send.assert_called_once()


def test_missing_journal_at_operator_timeout_blocks_rebuild(prepared, m09, operator):
    from modules.legendflow_delivery.domain import DependencyUnavailableError

    service, port, worker, before, backup = prepared
    row, = backup.deliveries.values()
    service.send_journal.path.unlink()
    port.lookup.side_effect = TimeoutError()
    with pytest.raises(DependencyUnavailableError):
        service.reconcile_delivery(operator, row.id, {"reason_code": "verify"},
                                   expected_version=row.version, idempotency_key="check-original")
    service.repository.replace_for_test(before)
    dispatch(m09)
    port.lookup.side_effect = None
    assert worker.run_once("restart", TENANT).unknown == 1
    assert port.lookup.call_count == 2
    port.send.assert_not_called()


def test_shared_journal_distinguishes_two_tenant_dispatches(prepared, m09):
    from uuid import uuid4
    from conftest import ENTITLEMENT_A1, PUBLICATION_X
    from modules.legendflow_delivery.ports import FakeChannelSendPort

    service, first, worker, _, backup = prepared
    assert worker.run_once("first", TENANT).accepted == 1
    tenant = str(uuid4())
    m09["publications"].register(tenant, m09["publications"].get(TENANT, PUBLICATION_X))
    m09["recipients"].set(tenant, PUBLICATION_X, m09["recipients"].recipients(TENANT, PUBLICATION_X))
    m09["entitlements"].set(tenant, m09["entitlements"].current(TENANT, ENTITLEMENT_A1))
    # Same provider key, separate tenant provider accounts on the shared volume.
    second = service.channel_send = FakeChannelSendPort()
    second.send, second.lookup = Mock(wraps=second.send), Mock(wraps=second.lookup)
    service.dispatch_publication(tenant, PUBLICATION_X, correlation_id=str(uuid4()))
    queued = service.repository.snapshot()
    assert worker.run_once("other", tenant).accepted == 1
    service.repository.replace_for_test(queued)
    assert worker.run_once("restored", tenant).accepted == 1
    service.repository.replace_for_test(backup)
    service.channel_send = first
    assert worker.run_once("restored", TENANT).accepted == 1
    assert first.send.call_args == second.send.call_args
    for provider in (first, second):
        provider.send.assert_called_once()
        provider.lookup.assert_called_once_with("legendflow", first.send.call_args.args[2])


@pytest.mark.parametrize("attempted", [True, False])
def test_offline_cutover_keeps_old_keys_and_admits_new_work(prepared, m09, monkeypatch, attempted):
    import sqlite3
    from contextlib import closing
    from uuid import uuid4

    from modules.legendflow_delivery.domain import canonical_hash

    service, port, worker, before, backup = prepared
    original, = backup.deliveries.values()
    if attempted:
        assert worker.run_once("legacy", TENANT).accepted == 1
    with closing(sqlite3.connect(service.send_journal.path)) as db, db:
        db.execute("DROP TABLE provider_guard")
        db.execute("DELETE FROM dispatch WHERE generation=-1")
    service.send_journal = SendJournal()
    assert service.send_journal.restrictions() == ("legacy_history",)
    inventory = [[TENANT, original.id, original.provider_idempotency_key]]
    digest = canonical_hash(inventory)
    with pytest.raises(ValueError):
        service.send_journal.cutover(inventory, digest)
    monkeypatch.setenv("LONGHAO_DELIVERY_LOOKUP_ONLY", "1")
    offline = SendJournal()
    assert set(offline.restrictions()) == {"legacy_history", "lookup_only"}
    with pytest.raises(ValueError):
        offline.cutover(inventory, canonical_hash([]))
    if attempted:
        with pytest.raises(ValueError):
            offline.cutover([], canonical_hash([]))
    assert "legacy_history" in offline.restrictions()
    offline.cutover(inventory, digest)
    assert offline.restrictions() == ("lookup_only",)
    monkeypatch.delenv("LONGHAO_DELIVERY_LOOKUP_ONLY")
    service.send_journal = SendJournal()
    assert not service.send_journal.restrictions()
    service.repository.replace_for_test(backup)
    worker.run_once("original", TENANT)
    service.repository.replace_for_test(before)
    dispatch(m09)
    rebuilt, = service.repository.snapshot().deliveries.values()
    assert rebuilt.id != original.id and rebuilt.provider_idempotency_key == original.provider_idempotency_key
    worker.run_once("replay", TENANT)
    assert port.lookup.call_count == 2 and port.send.call_count == int(attempted)
    new = str(uuid4())
    seed_publication(m09, publication_id=new, recipient_id=str(uuid4()), report_version_id=str(uuid4()))
    dispatch(m09, new)
    assert worker.run_once("fresh", TENANT).accepted == 1
    assert port.send.call_count == int(attempted) + 1
