"""UX5-DELIVERY-DEV-19 tests for M08 lookup-first outbox delivery & SendJournal.

Retains all five original before-fix reproductions (now passing) and adds
comprehensive unit, three-way lookup, physical-file failure, and cross-process
OS concurrency coverage using only synthetic providers.
"""
from __future__ import annotations

from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from contextlib import closing
from dataclasses import replace
from datetime import timedelta
import json
import multiprocessing
import os
from pathlib import Path
import socket
import sqlite3
from threading import Barrier, Event, Thread
import time
from unittest.mock import Mock, call
import urllib.error
from uuid import uuid4

import pytest

from conftest import (
    FixedClock,
    NOW,
    TENANT,
    create_series,
    default_candidates,
    register_bundle_for,
    revocation_event,
    set_audience_for_series,
    signature_event,
    version_body,
)
from modules.publication.domain import new_id
from modules.publication.ports import (
    EventLookupResult,
    FakeContentAssetStore,
    FakeEntitlementAudienceRegistry,
    FakeEvidenceStore,
    FakeReportBundleRegistry,
    LOOKUP_ACCEPTED,
    LOOKUP_CONFIRMED_NOT_SENT,
    LOOKUP_UNAVAILABLE,
    LOOKUP_UNCONFIRMED,
    LookupUnavailableError,
)
from modules.publication.repository import InMemoryRepository
from modules.publication.send_journal import SendJournal
from modules.publication.service import PublicationService
from test_contract_worker_http import REPORT_A, SIGNATURE_A, _publish_one
from workers.tasks.publication.consumer import M08EventConsumer
from workers.tasks.publication.tasks import (
    LocalEventBus,
    OutboxPublisher,
    PublicationWorker,
    RetryableTaskError,
    UnknownExternalResult,
)


# ---- cross-process helpers (module scope for spawn pickling) ---------------


class _SharedBrokerFile:
    is_fake = True

    def __init__(self, path: Path) -> None:
        self.path = path

    @classmethod
    def create(cls, path: Path) -> "_SharedBrokerFile":
        with closing(sqlite3.connect(path, isolation_level=None)) as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("CREATE TABLE envelopes (event_id TEXT PRIMARY KEY, body TEXT NOT NULL)")
            db.execute("CREATE TABLE calls (id INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT NOT NULL, event_id TEXT NOT NULL)")
        return cls(path)

    def _connect(self):
        db = sqlite3.connect(self.path, timeout=5.0, isolation_level=None)
        db.execute("PRAGMA busy_timeout=5000")
        return closing(db)

    def publish(self, envelope: dict) -> str:
        event_id = envelope["event_id"]
        body = json.dumps(envelope, sort_keys=True, separators=(",", ":"))
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("INSERT INTO calls (kind, event_id) VALUES ('publish', ?)", (event_id,))
            existing = db.execute("SELECT body FROM envelopes WHERE event_id=?", (event_id,)).fetchone()
            if existing is not None and existing[0] != body:
                db.execute("COMMIT")
                return "rejected"
            db.execute("INSERT INTO envelopes (event_id, body) VALUES (?, ?) ON CONFLICT(event_id) DO NOTHING", (event_id, body))
            db.execute("COMMIT")
        return "accepted"

    def lookup(self, event_id: str) -> str | EventLookupResult:
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("INSERT INTO calls (kind, event_id) VALUES ('lookup', ?)", (event_id,))
            row = db.execute("SELECT body FROM envelopes WHERE event_id=?", (event_id,)).fetchone()
            db.execute("COMMIT")
        return EventLookupResult(LOOKUP_ACCEPTED, json.loads(row[0])) if row is not None else "not_found"

    def wait_for_original(self, event_id: str) -> None:
        # Observe the committed envelope without counting a worker lookup.
        deadline = time.monotonic() + 10.0
        with self._connect() as db:
            while not db.execute("SELECT 1 FROM envelopes WHERE event_id=?", (event_id,)).fetchone():
                if time.monotonic() >= deadline:
                    raise TimeoutError("broker original did not become visible")
                time.sleep(0.01)

    def counts(self) -> tuple[int, int]:
        with self._connect() as db:
            pub = db.execute("SELECT count(*) FROM calls WHERE kind='publish'").fetchone()[0]
            lkp = db.execute("SELECT count(*) FROM calls WHERE kind='lookup'").fetchone()[0]
        return pub, lkp


def _file_m08(journal_path: Path, *, lock_timeout_seconds: float = 5.0):
    journal = SendJournal(file=journal_path, lock_timeout_seconds=lock_timeout_seconds)
    repo = InMemoryRepository(send_journal=journal)
    content_assets = FakeContentAssetStore()
    evidence = FakeEvidenceStore()
    evidence.add(TENANT, "30000000-0000-0000-0000-000000000001")
    report_bundles = FakeReportBundleRegistry()
    entitlements = FakeEntitlementAudienceRegistry()
    clock = FixedClock()
    service = PublicationService(repo, content_assets, evidence, report_bundles, entitlements, clock=clock)
    return {
        "service": service,
        "repository": repo,
        "content_assets": content_assets,
        "evidence": evidence,
        "report_bundles": report_bundles,
        "entitlements": entitlements,
        "clock": clock,
        "journal": journal,
    }


def _wait_for_flag(flag: Path) -> None:
    deadline = time.monotonic() + 10.0
    while not flag.exists():
        if time.monotonic() >= deadline:
            raise TimeoutError(f"missing worker signal {flag.name}")
        time.sleep(0.01)


def _spawn_race_worker(state_snapshot, journal_path: str, broker_path: str, ready_dir: str, worker_id: str):
    Path(ready_dir, f"{worker_id}.ready").write_text(str(os.getpid()), encoding="utf-8")
    for label in ("p1", "p2"):
        _wait_for_flag(Path(ready_dir, f"{label}.ready"))
    journal = SendJournal(file=Path(journal_path), lock_timeout_seconds=5.0)
    repo = InMemoryRepository(send_journal=journal)
    repo.replace_for_test(state_snapshot)
    broker = _SharedBrokerFile(Path(broker_path))
    clock = FixedClock()
    first = OutboxPublisher(repo, broker, clock=clock).run_once(worker_id)
    if first.processed == 0:
        (pending,) = state_snapshot.outbox.values()
        broker.wait_for_original(pending.event_id)
        clock.advance(5)
        second = OutboxPublisher(repo, broker, clock=clock).run_once(f"{worker_id}-retry")
    else:
        second = first
    (event,) = repo.snapshot().outbox.values()
    return os.getpid(), (first.processed, first.retried, second.processed, event.status)


def _spawn_stale_confirmed_worker(
    state_snapshot,
    journal_path: str,
    broker_path: str,
    ready_dir: str,
    worker_id: str,
    worker_label: str,
):
    """Two OS processes both observe confirmed_not_sent on the same journal ticket."""

    sending = Path(ready_dir, "p1.sending")
    checked = Path(ready_dir, "p2.checked")

    class _BarrierBroker(_SharedBrokerFile):
        def publish(self, envelope: dict) -> str:
            if worker_label == "p1":
                # Hold the verified sender in flight until p2 attempts stale reclaim.
                sending.touch()
                _wait_for_flag(checked)
            return super().publish(envelope)

        def lookup(self, event_id: str) -> str | EventLookupResult:
            result = super().lookup(event_id)
            if result != "not_found":
                return result
            flag = Path(ready_dir, f"{worker_label}.looked_up")
            if flag.exists():
                return LOOKUP_UNCONFIRMED
            # Both answers describe the original ticket. Delay delivery of p2's
            # answer until p1 has rotated and verified its new ticket.
            flag.touch()
            if worker_label == "p1":
                _wait_for_flag(Path(ready_dir, "p2.looked_up"))
            else:
                _wait_for_flag(sending)
            return LOOKUP_CONFIRMED_NOT_SENT

    journal = SendJournal(file=Path(journal_path), lock_timeout_seconds=5.0)
    repo = InMemoryRepository(send_journal=journal)
    repo.replace_for_test(state_snapshot)
    broker = _BarrierBroker(Path(broker_path))
    clock = FixedClock()
    # Snapshot event has next_attempt_at = NOW + 2s from the prior timeout.
    clock.advance(10)
    first = OutboxPublisher(repo, broker, clock=clock).run_once(worker_id)
    if worker_label == "p2":
        checked.touch()
    if first.processed == 0:
        (pending,) = state_snapshot.outbox.values()
        broker.wait_for_original(pending.event_id)
        clock.advance(10)
        second = OutboxPublisher(repo, broker, clock=clock).run_once(f"{worker_id}-recheck")
    else:
        second = first
    (event,) = repo.snapshot().outbox.values()
    return os.getpid(), (first.processed, first.retried, first.dead_lettered, second.processed, event.status, event.last_error_code)


def _spawn_lock_holder(journal_path: str, locked_flag: str, release_flag: str):
    with closing(sqlite3.connect(journal_path, isolation_level=None)) as db:
        db.execute("BEGIN EXCLUSIVE")
        Path(locked_flag).write_text(str(os.getpid()), encoding="utf-8")
        deadline = time.monotonic() + 10.0
        while not Path(release_flag).exists() and time.monotonic() < deadline:
            time.sleep(0.01)
        db.execute("ROLLBACK")
    return os.getpid()


def _withdraw_for_restore(m08, reviewer, publication):
    evidence = new_id()
    m08["evidence"].add(TENANT, evidence)
    return m08["service"].withdraw_publication(
        reviewer, publication,
        {"reason_code": "compliance_recall", "evidence_asset_id": evidence,
         "notify_recipients": True, "notice_template_version": "notice-v1"},
        expected_version=1, idempotency_key="withdraw-before-restore",
    ).data


# ---- Original before-fix reproductions with receipt-aware brokers ---------------


def test_expired_lease_before_prepare_still_requires_lookup(m08, analyst):
    _publish_one(m08, analyst, "expired-before-prepare")
    repo, clock = m08["repository"], m08["clock"]
    (event,) = repo.snapshot().outbox.values()
    bus = LocalEventBus()
    bus.publish = Mock(wraps=bus.publish)
    bus.lookup = Mock(wraps=bus.lookup)
    worker = OutboxPublisher(repo, bus, clock=clock)
    assert worker._lease("stalled", 1) == [(TENANT, event.event_id)]
    clock.advance(31)
    assert worker.run_once("successor").retried == 1
    bus.lookup.assert_called_once_with(event.event_id)
    bus.publish.assert_not_called()
    bus.lookup_mode = LOOKUP_CONFIRMED_NOT_SENT
    clock.advance(10)
    assert worker.run_once("successor").processed == 1
    assert bus.lookup.call_count == 2
    bus.publish.assert_called_once_with(event.envelope())


def test_outbox_takeover_while_publish_in_flight_only_looks_up_original(m08, analyst):
    _publish_one(m08, analyst, "inflight-takeover-repro")
    repo, clock = m08["repository"], m08["clock"]
    (event,) = repo.snapshot().outbox.values()
    bus = Mock(spec=LocalEventBus)
    bus.lookup.side_effect = ["not_found", EventLookupResult(LOOKUP_ACCEPTED, event.envelope())]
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
    bus = _recording_bus()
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
    bus = _recording_bus()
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


# ---- 3-way lookup classification & envelope binding ------------------------


@pytest.mark.parametrize(
    "reply",
    [LOOKUP_CONFIRMED_NOT_SENT, EventLookupResult(LOOKUP_CONFIRMED_NOT_SENT)],
    ids=["string", "result-object"],
)
def test_lookup_confirmed_not_sent_allows_single_controlled_resend(m08, analyst, reply):
    _publish_one(m08, analyst, "confirmed-not-sent")
    repo, clock = m08["repository"], m08["clock"]
    (event,) = repo.snapshot().outbox.values()
    bus = Mock(spec=LocalEventBus)
    bus.publish.side_effect = [TimeoutError("lost reply"), "accepted"]
    bus.lookup.return_value = reply
    worker = OutboxPublisher(repo, bus, clock=clock)
    assert worker.run_once("w1").processed == 1
    assert bus.publish.call_args_list == [call(event.envelope()), call(event.envelope())]
    assert bus.lookup.call_args_list == [call(event.event_id)]
    (done,) = repo.snapshot().outbox.values()
    assert (done.status, done.last_error_code) == ("published", None)


def test_lookup_confirmed_not_sent_contradicting_confirmed_journal_halts(m08, analyst):
    _publish_one(m08, analyst, "broker-contradiction")
    repo, clock = m08["repository"], m08["clock"]
    backup = repo.snapshot()
    bus = _recording_bus()
    assert OutboxPublisher(repo, bus, clock=clock).run_once("first").processed == 1
    repo.replace_for_test(backup)
    # Contradictory broker claim: says confirmed_not_sent even though journal recorded confirmed=1.
    contradicting = Mock(spec=LocalEventBus)
    contradicting.lookup.return_value = LOOKUP_CONFIRMED_NOT_SENT
    res = OutboxPublisher(repo, contradicting, clock=clock).run_once("restored")
    assert (res.dead_lettered, res.processed, contradicting.publish.call_count) == (1, 0, 0)
    (held,) = repo.snapshot().outbox.values()
    assert (held.status, held.last_error_code) == ("dead_letter", "send_journal_broker_contradiction")


@pytest.mark.parametrize(
    "first_lookup",
    ["not_found", LOOKUP_UNCONFIRMED, TimeoutError(), RetryableTaskError("lookup_timeout"), UnknownExternalResult("pending")],
    ids=["not-found", "unconfirmed", "timeout", "retryable", "unknown"],
)
def test_outbox_unknown_only_looks_up_original_after_restart(m08, analyst, first_lookup):
    _publish_one(m08, analyst, "unknown-outbox-series")
    repo, clock = m08["repository"], m08["clock"]
    (event,) = repo.snapshot().outbox.values()
    bus = Mock(spec=LocalEventBus)
    bus.publish.side_effect = UnknownExternalResult(event.event_id)
    bus.lookup.side_effect = [first_lookup, EventLookupResult(LOOKUP_ACCEPTED, event.envelope())]
    assert OutboxPublisher(repo, bus, clock=clock).run_once("first").retried == 1
    (pending,) = repo.snapshot().outbox.values()
    assert (pending.status, pending.last_error_code) == ("retry", "publisher_unknown")
    assert pending.next_attempt_at == NOW + timedelta(seconds=2)
    assert pending.lease_owner is pending.lease_until is None

    bus.publish.side_effect = None
    bus.publish.return_value = "accepted"
    restarted = OutboxPublisher(repo, bus, clock=clock)
    clock.advance(1)
    assert restarted.run_once("early").processed == 0
    bus.lookup.assert_called_once_with(event.event_id)
    clock.advance(1)
    assert restarted.run_once("second").processed == 1
    assert restarted.run_once("third").processed == 0
    bus.publish.assert_called_once_with(event.envelope())
    assert bus.lookup.call_args_list == [call(event.event_id)] * 2
    (done,) = repo.snapshot().outbox.values()
    assert (done.status, done.last_error_code) == ("published", None)


@pytest.mark.parametrize(
    "lookup_failure",
    [
        LookupUnavailableError("broker down"),
        NotImplementedError("no lookup"),
        LOOKUP_UNAVAILABLE,
        EventLookupResult(LOOKUP_UNAVAILABLE, reason="broker_lookup_503"),
    ],
    ids=["error", "not-implemented", "status", "result-object"],
)
def test_lookup_unavailable_stops_resend_and_dead_letters_immediately(m08, analyst, lookup_failure):
    _publish_one(m08, analyst, "lookup-unavailable")
    repo, clock = m08["repository"], m08["clock"]
    bus = Mock(spec=LocalEventBus)
    bus.publish.side_effect = TimeoutError("lost")
    if isinstance(lookup_failure, Exception):
        bus.lookup.side_effect = lookup_failure
    else:
        bus.lookup.return_value = lookup_failure
    res = OutboxPublisher(repo, bus, max_attempts=5, clock=clock).run_once("w1")
    assert (res.dead_lettered, res.retried, res.processed, bus.publish.call_count) == (1, 0, 0, 1)
    (held,) = repo.snapshot().outbox.values()
    expected_code = "broker_lookup_503" if isinstance(lookup_failure, EventLookupResult) else "lookup_unavailable"
    assert (held.status, held.last_error_code) == ("dead_letter", expected_code)


def test_missing_lookup_method_stops_resend_and_dead_letters(m08, analyst):
    _publish_one(m08, analyst, "no-lookup-method")
    repo, clock = m08["repository"], m08["clock"]

    class _PublishOnlyBus:
        is_fake = True

        def __init__(self) -> None:
            self.calls = 0

        def publish(self, envelope):
            self.calls += 1
            raise TimeoutError("lost")

    bus = _PublishOnlyBus()
    res = OutboxPublisher(repo, bus, max_attempts=5, clock=clock).run_once("w1")
    assert (res.dead_lettered, bus.calls) == (1, 1)
    (held,) = repo.snapshot().outbox.values()
    assert (held.status, held.last_error_code) == ("dead_letter", "lookup_unavailable")


@pytest.mark.parametrize("change", ["tenant", "version"])
def test_another_envelope_with_the_same_id_does_not_confirm_our_unknown(m08, analyst, change):
    _publish_one(m08, analyst, f"scoped-receipt-{change}")
    repo, clock = m08["repository"], m08["clock"]
    (event,) = repo.snapshot().outbox.values()
    bus = LocalEventBus()
    bus.publish = Mock(wraps=bus.publish)
    bus.lookup = Mock(wraps=bus.lookup)
    prior = replace(event, **({"tenant_id": str(uuid4())} if change == "tenant" else {"aggregate_version": 2}))
    assert bus.publish(prior.envelope()) == "accepted"
    bus.publish.reset_mock()
    bus.failure_mode = "unknown"
    res = OutboxPublisher(repo, bus, clock=clock).run_once("owner")
    assert (res.dead_lettered, res.processed, bus.publish.call_count) == (1, 0, 1)
    current = repo.snapshot().outbox[(event.tenant_id, event.event_id)]
    assert (current.status, current.last_error_code) == ("dead_letter", "lookup_envelope_mismatch")
    assert bus.envelopes[event.event_id] == prior.envelope()


def test_lookup_result_object_with_mismatched_envelope_dead_letters(m08, analyst):
    _publish_one(m08, analyst, "result-envelope-mismatch")
    repo, clock = m08["repository"], m08["clock"]
    (event,) = repo.snapshot().outbox.values()
    other = replace(event, tenant_id=str(uuid4()))
    bus = Mock(spec=LocalEventBus)
    bus.publish.side_effect = UnknownExternalResult(event.event_id)
    bus.lookup.return_value = EventLookupResult(LOOKUP_ACCEPTED, envelope=other.envelope())
    res = OutboxPublisher(repo, bus, clock=clock).run_once("owner")
    assert (res.dead_lettered, bus.publish.call_count) == (1, 1)
    (held,) = repo.snapshot().outbox.values()
    assert (held.status, held.last_error_code) == ("dead_letter", "lookup_envelope_mismatch")


@pytest.mark.parametrize("mode", ["unknown", "timeout"])
def test_ambiguous_attempts_only_lookup_until_dead_letter(m08, analyst, mode):
    _publish_one(m08, analyst, f"ambiguous-{mode}")
    repo, clock = m08["repository"], m08["clock"]
    (event,) = repo.snapshot().outbox.values()
    bus = LocalEventBus()
    bus.publish = Mock(wraps=bus.publish)
    bus.lookup = Mock(wraps=bus.lookup)
    bus.failure_mode = mode
    for _ in range(5):
        OutboxPublisher(repo, bus, clock=clock).run_once("owner")
        clock.advance(600)
    current = repo.snapshot().outbox[(event.tenant_id, event.event_id)]
    assert (current.status, current.attempt_count) == ("dead_letter", 5)
    assert bus.publish.call_count == 1 and bus.lookup.call_count >= 4


def test_explicit_rejection_preserves_publisher_not_accepted(m08, analyst):
    _publish_one(m08, analyst, "explicit-rejection")
    repo, clock = m08["repository"], m08["clock"]
    (event,) = repo.snapshot().outbox.values()
    bus = LocalEventBus()
    bus.failure_mode = "rejected"
    bus.publish = Mock(wraps=bus.publish)
    bus.lookup = Mock(wraps=bus.lookup)
    for _ in range(5):
        OutboxPublisher(repo, bus, clock=clock).run_once("worker")
        current = repo.snapshot().outbox[(event.tenant_id, event.event_id)]
        assert current.last_error_code == "publisher_not_accepted"
        clock.advance(600)
    assert bus.publish.call_count == 1 and bus.lookup.call_count == 4


def test_outbox_lease_takeover_during_lookup_does_not_repeat_send(m08, analyst):
    _publish_one(m08, analyst, "takeover-outbox-series")
    repo, clock = m08["repository"], m08["clock"]
    (event,) = repo.snapshot().outbox.values()
    bus = Mock(spec=LocalEventBus)
    bus.publish.side_effect = [UnknownExternalResult(event.event_id), "accepted"]

    def delayed_lookup(event_id):
        clock.advance(31)
        bus.lookup.side_effect = None
        bus.lookup.return_value = EventLookupResult(LOOKUP_ACCEPTED, event.envelope())
        assert OutboxPublisher(repo, bus, clock=clock).run_once("rival").processed == 1
        return "not_found"

    bus.lookup.side_effect = delayed_lookup
    assert OutboxPublisher(repo, bus, clock=clock).run_once("slow").lease_lost == 1
    bus.publish.assert_called_once_with(event.envelope())
    assert bus.lookup.call_args_list == [call(event.event_id)] * 2
    (done,) = repo.snapshot().outbox.values()
    assert (done.status, done.last_error_code) == ("published", None)


@pytest.mark.parametrize("result", [UnknownExternalResult("pending"), TimeoutError(), "unknown"],
                         ids=["exception", "timeout", "status"])
def test_outbox_immediate_confirmation_is_not_retried(m08, analyst, result):
    _publish_one(m08, analyst, "confirmed-outbox-series")
    repo, clock = m08["repository"], m08["clock"]
    (event,) = repo.snapshot().outbox.values()
    bus = Mock(spec=LocalEventBus)
    bus.publish.side_effect = [result]
    bus.lookup.return_value = EventLookupResult(LOOKUP_ACCEPTED, event.envelope())
    worker = OutboxPublisher(repo, bus, clock=clock)
    assert worker.run_once("first").processed == 1
    clock.advance(60)
    assert worker.run_once("later").processed == 0
    bus.publish.assert_called_once_with(event.envelope())
    bus.lookup.assert_called_once_with(event.event_id)


def test_outbox_interruption_reconciles_entire_lease_and_sends_only_confirmed_missing_event(m08, analyst):
    service, repo, clock = m08["service"], m08["repository"], m08["clock"]
    series = create_series(service, analyst, "interrupted-outbox-series").data
    for version in (1, 2):
        created = service.create_recommendation_version(
            analyst, series["id"], version_body(REPORT_A), expected_version=version,
            idempotency_key=f"interrupted-version-{version}",
        )
        register_bundle_for(m08, created.data["id"], REPORT_A)
    M08EventConsumer(service).consume(signature_event(REPORT_A, SIGNATURE_A))
    assert PublicationWorker(service).run_once("worker").processed == 2
    broker = LocalEventBus()
    bus = Mock(wraps=broker, envelopes=broker.envelopes)

    class _ProcessInterrupted(BaseException):
        pass

    def interrupted(envelope):
        broker.publish(envelope)
        raise _ProcessInterrupted("interrupted before receipt")

    bus.publish.side_effect = interrupted
    with pytest.raises(_ProcessInterrupted, match="interrupted before receipt"):
        OutboxPublisher(repo, bus, clock=clock).run_once("interrupted")
    (first,) = broker.envelopes
    bus.publish.side_effect = None
    broker.lookup_mode = LOOKUP_CONFIRMED_NOT_SENT
    clock.advance(31)
    assert OutboxPublisher(repo, bus, clock=clock).run_once("restarted").processed == 2
    assert len(broker.envelopes) == 2
    assert bus.publish.call_count == 2
    (second,) = set(broker.envelopes) - {first}
    assert bus.lookup.call_args_list == [call(first), call(second)]
    assert [c.args[0]["event_id"] for c in bus.publish.call_args_list] == [first, second]
    assert all(row.status == "published" and row.last_error_code is None for row in repo.snapshot().outbox.values())


@pytest.mark.parametrize("receipt", [None, "", "pending", {"status": "accepted"}],
                         ids=["absent", "empty", "pending", "malformed"])
def test_outbox_invalid_receipt_is_not_proof_of_non_delivery(m08, analyst, receipt):
    _publish_one(m08, analyst, "missing-receipt-series")
    repo, clock = m08["repository"], m08["clock"]
    (event,) = repo.snapshot().outbox.values()
    bus = Mock(spec=LocalEventBus)
    bus.publish.side_effect = [receipt, "accepted"]
    bus.lookup.side_effect = [receipt, EventLookupResult(LOOKUP_ACCEPTED, event.envelope())]
    worker = OutboxPublisher(repo, bus, clock=clock)
    assert worker.run_once("initial").retried == 1
    clock.advance(2)
    assert worker.run_once("recheck").processed == 1
    bus.publish.assert_called_once_with(event.envelope())
    assert bus.lookup.call_args_list == [call(event.event_id)] * 2


@pytest.mark.parametrize("legacy_code", ["publisher_not_accepted", "local_bus_timeout"])
def test_outbox_preexisting_unrecognized_reply_is_reconciled(m08, analyst, legacy_code):
    _publish_one(m08, analyst, f"legacy-{legacy_code}")
    repo, clock = m08["repository"], m08["clock"]

    def seed_claim_and_old_retry(state):
        (event,) = state.outbox.values()
        pub = state.publications[(TENANT, event.aggregate_id)]
        # A legitimate prior attempt already created its m08_started claim row.
        repo.send_journal.claim(event, pub.recommendation_version_id, lookup_only=False)
        event.status = "retry"
        event.attempt_count = 1
        event.last_error_code = legacy_code
        return event.event_id

    original = repo.atomic(seed_claim_and_old_retry)
    bus = Mock(spec=LocalEventBus)
    bus.publish.return_value = LOOKUP_ACCEPTED
    bus.lookup.return_value = EventLookupResult(LOOKUP_ACCEPTED, repo.snapshot().outbox[TENANT, original].envelope())
    assert OutboxPublisher(repo, bus, clock=clock).run_once("restart").processed == 1
    bus.publish.assert_not_called()
    bus.lookup.assert_called_once_with(original)


@pytest.mark.parametrize("legacy_code", ["publisher_not_accepted", "local_bus_timeout"])
def test_outbox_preexisting_unrecognized_reply_without_journal_claim_halts_as_contradiction(m08, analyst, legacy_code):
    _publish_one(m08, analyst, f"legacy-missing-claim-{legacy_code}")
    repo, clock = m08["repository"], m08["clock"]

    def old_retry_without_claim(state):
        (event,) = state.outbox.values()
        event.status = "retry"
        event.attempt_count = 1
        event.last_error_code = legacy_code
        return event.event_id

    original = repo.atomic(old_retry_without_claim)
    bus = Mock(spec=LocalEventBus)
    bus.lookup.return_value = LOOKUP_CONFIRMED_NOT_SENT
    res = OutboxPublisher(repo, bus, clock=clock).run_once("restart")
    assert (res.dead_lettered, res.processed, bus.publish.call_count, bus.lookup.call_count) == (1, 0, 0, 0)
    stored = repo.snapshot().outbox[(TENANT, original)]
    assert (stored.status, stored.last_error_code) == ("dead_letter", "send_journal_db_contradiction")
    count = repo.send_journal._memory.execute("SELECT count(*) FROM m08_started").fetchone()[0]
    assert count == 0


# ---- restore & business version identity -----------------------------------


@pytest.mark.parametrize("receipt", [LOOKUP_ACCEPTED, "not_found", TimeoutError(), None],
                         ids=["confirmed", "not-yet-visible", "timeout", "malformed"])
def test_outbox_restore_before_attempt_queries_without_republishing_matrix(m08, analyst, receipt):
    _publish_one(m08, analyst, "restore-published")
    repo, clock = m08["repository"], m08["clock"]
    backup = repo.snapshot()
    (event,) = backup.outbox.values()
    bus = _recording_bus()
    assert OutboxPublisher(repo, bus, clock=clock).run_once("first").processed == 1
    repo.replace_for_test(backup)
    bus.lookup.side_effect = [receipt, EventLookupResult(LOOKUP_ACCEPTED, event.envelope())]
    restart = OutboxPublisher(repo, bus, clock=clock)
    result = restart.run_once("restored")
    assert (bus.lookup.call_count, bus.publish.call_count) == (1, 1)
    assert bus.lookup.call_args == call(event.event_id)
    if receipt == LOOKUP_ACCEPTED:
        assert result.processed == 1
    else:
        assert result.retried == 1 and result.processed == 0
        clock.advance(2)
        assert restart.run_once("confirmed").processed == 1
        assert bus.lookup.call_args_list == [call(event.event_id)] * 2
    assert restart.run_once("again").processed == 0
    bus.publish.assert_called_once_with(event.envelope())
    assert repo.snapshot().outbox[(TENANT, event.event_id)].status == "published"


def test_outbox_restore_during_inflight_publisher_does_not_repeat(m08, analyst):
    _publish_one(m08, analyst, "restore-inflight")
    repo, clock = m08["repository"], m08["clock"]
    backup = repo.snapshot()
    (event,) = backup.outbox.values()
    bus = Mock(spec=LocalEventBus)
    bus.lookup.side_effect = ["not_found", EventLookupResult(LOOKUP_ACCEPTED, event.envelope())]
    restart = OutboxPublisher(repo, bus, clock=clock)

    def restore_before_receipt(envelope):
        bus.publish.side_effect = None
        bus.publish.return_value = "accepted"
        repo.replace_for_test(backup)
        restart.run_once("recovered")
        return "accepted"

    bus.publish.side_effect = restore_before_receipt
    assert OutboxPublisher(repo, bus, clock=clock).run_once("slow").lease_lost == 1
    assert (bus.lookup.call_count, bus.publish.call_count) == (1, 1)
    clock.advance(2)
    assert restart.run_once("confirmed").processed == 1
    assert bus.lookup.call_args_list == [call(event.event_id)] * 2
    assert bus.publish.call_count == 1


@pytest.mark.parametrize("field", ["payload", "version", "tenant", "event_type"])
def test_outbox_restored_event_id_cannot_bind_a_different_envelope(m08, analyst, field):
    _publish_one(m08, analyst, f"restore-different-{field}")
    repo, clock = m08["repository"], m08["clock"]
    backup = repo.snapshot()
    (event,) = backup.outbox.values()
    bus = _recording_bus()
    assert OutboxPublisher(repo, bus, clock=clock).run_once("first").processed == 1
    if field == "payload":
        event.payload["report_version_id"] = new_id()
    elif field == "version":
        event.aggregate_version += 1
    elif field == "event_type":
        event.event_type = "publication.withdrawn"
    else:
        backup.outbox.pop((TENANT, event.event_id))
        event.tenant_id = new_id()
        backup.outbox[(event.tenant_id, event.event_id)] = event
        pub = backup.publications.pop((TENANT, event.aggregate_id))
        pub.tenant_id = event.tenant_id
        backup.publications[(event.tenant_id, event.aggregate_id)] = pub
    repo.replace_for_test(backup)
    check = OutboxPublisher(repo, bus, clock=clock).run_once("restored")
    assert (check.dead_lettered, bus.publish.call_count) == (1, 1)
    bus.lookup.assert_not_called()
    stored = repo.snapshot().outbox[(event.tenant_id, event.event_id)]
    assert (stored.status, stored.last_error_code) == ("dead_letter", "send_journal_envelope_mismatch")


def test_outbox_each_version_sent_once_even_when_replaying_original_and_withdrawal(m08, analyst, analyst_reviewer):
    _, _, original = _publish_one(m08, analyst, "restore-and-withdraw")
    repo, clock = m08["repository"], m08["clock"]
    assert _withdraw_for_restore(m08, analyst_reviewer, original)["state"] == "withdrawn"
    backup = repo.snapshot()
    bus = _recording_bus()
    assert OutboxPublisher(repo, bus, clock=clock).run_once("first").processed == 2
    assert [c.args[0]["event_type"] for c in bus.publish.call_args_list] == [
        "publication.created", "publication.withdrawn",
    ]
    repo.replace_for_test(backup)
    assert OutboxPublisher(repo, bus, clock=clock).run_once("second").processed == 2
    assert (bus.publish.call_count, bus.lookup.call_count) == (2, 2)
    assert {c.args[0] for c in bus.lookup.call_args_list} == {event.event_id for event in backup.outbox.values()}


def test_outbox_rollback_after_correction_cannot_publish_a_competing_terminal_transition(m08, analyst, analyst_reviewer):
    _, _, original = _publish_one(m08, analyst, "restore-and-correct")
    service, repo, clock = m08["service"], m08["repository"], m08["clock"]
    series = create_series(service, analyst, "corrected-series", strategy="momentum-core-v2").data
    report = new_id()
    replacement = service.create_recommendation_version(
        analyst, series["id"], version_body(report), expected_version=1, idempotency_key="replacement-version",
    ).data
    register_bundle_for(m08, replacement["id"], report)
    set_audience_for_series(m08, series["id"], default_candidates(1))
    M08EventConsumer(service).consume(signature_event(report, new_id()))
    assert PublicationWorker(service).run_once("create").processed == 1
    bus = _recording_bus()
    assert OutboxPublisher(repo, bus, clock=clock).run_once("new-publications").processed == 2
    backup = repo.snapshot()
    target = backup.publications_by_version[(TENANT, replacement["id"])]
    service.link_publication_correction(
        analyst_reviewer, original,
        {"replacement_publication_id": target, "replacement_report_version_id": report,
         "reason_code": "material_correction"},
        expected_version=1, idempotency_key="correction-withdrawal",
    )
    assert OutboxPublisher(repo, bus, clock=clock).run_once("correction").processed == 1
    assert bus.publish.call_args.args[0]["event_type"] == "publication.corrected"
    repo.replace_for_test(backup)
    assert _withdraw_for_restore(m08, analyst_reviewer, original)["state"] == "withdrawn"
    result = OutboxPublisher(repo, bus, clock=clock).run_once("restored")
    assert (bus.publish.call_count, result.dead_lettered, result.processed) == (3, 1, 0)
    bus.lookup.assert_not_called()
    held, = [e for e in repo.snapshot().outbox.values() if e.event_type == "publication.withdrawn"]
    assert (held.status, held.last_error_code) == ("dead_letter", "send_journal_action_conflict")


def test_outbox_two_restored_repositories_share_one_claim(m08, analyst):
    _publish_one(m08, analyst, "two-independent-restores")
    repo, clock = m08["repository"], m08["clock"]
    rival = type(repo)(send_journal=repo.send_journal)
    rival.replace_for_test(repo.snapshot())
    bus = _recording_bus()
    ready = Barrier(2)

    def send(store):
        ready.wait(timeout=5)
        return OutboxPublisher(store, bus, clock=clock).run_once("first")

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(send, [repo, rival]))
    assert sum(row.processed for row in results) >= 1
    assert (bus.publish.call_count, bus.lookup.call_count) == (1, 1)
    clock.advance(2)
    for store in (repo, rival):
        OutboxPublisher(store, bus, clock=clock).run_once("retry")
        (event,) = store.snapshot().outbox.values()
        assert event.status == "published"
    assert bus.publish.call_count == 1


# ---- physical-file SendJournal durability & failure modes ------------------


def test_send_journal_provision_sets_private_mode_and_refuses_existing_or_empty_file(tmp_path):
    target = tmp_path / "m08-journal.sqlite3"
    SendJournal.provision(target)
    assert target.is_file() and (target.stat().st_mode & 0o777) == 0o600
    with pytest.raises(FileExistsError):
        SendJournal.provision(target)

    empty = tmp_path / "empty.sqlite3"
    empty.touch()
    with pytest.raises(FileExistsError):
        SendJournal.provision(empty)


def test_physical_send_journal_persists_across_new_instances_and_restores(tmp_path, analyst):
    journal_path = tmp_path / "journal.sqlite3"
    SendJournal.provision(journal_path)
    first_world = _file_m08(journal_path)
    _publish_one(first_world, analyst, "physical-restart")
    backup = first_world["repository"].snapshot()
    bus = _recording_bus()
    assert OutboxPublisher(first_world["repository"], bus, clock=first_world["clock"]).run_once("w1").processed == 1
    assert (bus.publish.call_count, bus.lookup.call_count) == (1, 0)

    # Completely new SendJournal and InMemoryRepository reading the restored backup.
    restarted_world = _file_m08(journal_path)
    restarted_world["repository"].replace_for_test(backup)
    assert OutboxPublisher(restarted_world["repository"], bus, clock=restarted_world["clock"]).run_once("w2").processed == 1
    assert (bus.publish.call_count, bus.lookup.call_count) == (1, 1)


@pytest.mark.parametrize(
    "mode, expected_code",
    [
        ("missing_file", "send_journal_missing"),
        ("empty_file", "send_journal_table_missing"),
        ("corrupt_bytes", "send_journal_corrupted"),
        ("dropped_started", "send_journal_table_missing"),
        ("dropped_meta", "send_journal_table_missing"),
        ("bad_schema_version", "send_journal_corrupted"),
        ("blank_provisioned", "send_journal_unreserved"),
    ],
)
def test_physical_send_journal_failures_halt_sending_without_repair(tmp_path, analyst, mode, expected_code):
    journal_path = tmp_path / "journal.sqlite3"
    SendJournal.provision(journal_path)
    world = _file_m08(journal_path)
    _publish_one(world, analyst, f"physical-fail-{mode}")
    backup = world["repository"].snapshot()
    bus = _recording_bus()
    assert OutboxPublisher(world["repository"], bus, clock=world["clock"]).run_once("first").processed == 1

    target_path = journal_path
    if mode == "missing_file":
        journal_path.unlink()
    elif mode == "empty_file":
        target_path = tmp_path / "zero.sqlite3"
        target_path.touch()
    elif mode == "corrupt_bytes":
        journal_path.write_bytes(b"corrupted-non-sqlite-header")
    elif mode == "dropped_started":
        with closing(sqlite3.connect(journal_path, isolation_level=None)) as db:
            db.execute("DROP TABLE m08_started")
    elif mode == "dropped_meta":
        with closing(sqlite3.connect(journal_path, isolation_level=None)) as db:
            db.execute("DROP TABLE m08_journal_meta")
    elif mode == "bad_schema_version":
        with closing(sqlite3.connect(journal_path, isolation_level=None)) as db:
            db.execute("UPDATE m08_journal_meta SET value='999' WHERE key='schema_version'")
    elif mode == "blank_provisioned":
        target_path = tmp_path / "fresh-blank.sqlite3"
        SendJournal.provision(target_path)

    restored = _file_m08(target_path)
    restored["repository"].replace_for_test(backup)
    res = OutboxPublisher(restored["repository"], bus, clock=restored["clock"]).run_once("restored")
    assert (res.dead_lettered, res.processed, bus.publish.call_count) == (1, 0, 1)
    bus.lookup.assert_not_called()
    (held,) = restored["repository"].snapshot().outbox.values()
    assert (held.status, held.last_error_code) == ("dead_letter", expected_code)

    if mode == "dropped_started":
        with closing(sqlite3.connect(journal_path)) as db:
            tables = {name for (name,) in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        assert "m08_started" not in tables


def test_outbox_journal_outage_does_not_veto_withdrawal_or_allow_untracked_send(tmp_path, analyst, analyst_reviewer):
    journal_path = tmp_path / "journal.sqlite3"
    SendJournal.provision(journal_path)
    world = _file_m08(journal_path)
    _, _, original = _publish_one(world, analyst, "journal-outage-before-withdrawal")
    repo, clock = world["repository"], world["clock"]
    bus = _recording_bus()
    assert OutboxPublisher(repo, bus, clock=clock).run_once("first").processed == 1
    journal_path.unlink()
    assert _withdraw_for_restore(world, analyst_reviewer, original)["state"] == "withdrawn"
    assert OutboxPublisher(repo, bus, clock=clock).run_once("withdrawal").dead_lettered == 1
    assert bus.publish.call_count == 1
    bus.lookup.assert_not_called()
    held, = [e for e in repo.snapshot().outbox.values() if e.event_type == "publication.withdrawn"]
    assert (held.last_error_code, held.status) == ("send_journal_missing", "dead_letter")


# ---- cross-process physical-file concurrency & locking ---------------------


def test_cross_process_physical_journal_race_publishes_once(tmp_path, analyst):
    journal_path = tmp_path / "journal.sqlite3"
    SendJournal.provision(journal_path)
    world = _file_m08(journal_path)
    _publish_one(world, analyst, "xproc-race")
    snapshot = world["repository"].snapshot()
    broker_path = tmp_path / "broker.sqlite3"
    broker = _SharedBrokerFile.create(broker_path)
    ready_dir = tmp_path / "barrier"
    ready_dir.mkdir()

    ctx = multiprocessing.get_context("spawn")
    with ProcessPoolExecutor(max_workers=2, mp_context=ctx) as pool:
        f1 = pool.submit(_spawn_race_worker, snapshot, str(journal_path), str(broker_path), str(ready_dir), "p1")
        f2 = pool.submit(_spawn_race_worker, snapshot, str(journal_path), str(broker_path), str(ready_dir), "p2")
        pid1, r1 = f1.result(timeout=30)
        pid2, r2 = f2.result(timeout=30)

    assert len({pid1, pid2, os.getpid()}) == 3
    pub_calls, lkp_calls = broker.counts()
    assert pub_calls == 1 and lkp_calls >= 1
    assert r1[3] == "published" and r2[3] == "published"


def test_cross_process_locked_journal_stops_send_with_inspectable_error(tmp_path, analyst):
    journal_path = tmp_path / "journal.sqlite3"
    SendJournal.provision(journal_path)
    world = _file_m08(journal_path, lock_timeout_seconds=0.1)
    _publish_one(world, analyst, "xproc-locked")
    locked_flag = tmp_path / "locked.flag"
    release_flag = tmp_path / "release.flag"

    ctx = multiprocessing.get_context("spawn")
    with ProcessPoolExecutor(max_workers=1, mp_context=ctx) as pool:
        holder = pool.submit(_spawn_lock_holder, str(journal_path), str(locked_flag), str(release_flag))
        try:
            deadline = time.monotonic() + 10.0
            while not locked_flag.exists() and time.monotonic() < deadline:
                time.sleep(0.01)
            assert locked_flag.exists()
            bus = _recording_bus()
            res = OutboxPublisher(world["repository"], bus, clock=world["clock"]).run_once("blocked")
            assert (res.retried, res.processed, bus.publish.call_count) == (1, 0, 0)
            (held,) = world["repository"].snapshot().outbox.values()
            assert (held.status, held.last_error_code) == ("retry", "send_journal_locked")
        finally:
            release_flag.write_text("go", encoding="utf-8")
            holder_pid = holder.result(timeout=15)
    assert holder_pid != os.getpid()


# ---- F1/F2/F3/F5 review-rework regressions (from 292bfb02) ----------------


def _acquire_exclusive_lock(path: Path) -> sqlite3.Connection:
    db = sqlite3.connect(path, isolation_level=None)
    db.execute("BEGIN EXCLUSIVE")
    return db


@pytest.mark.parametrize(
    "exc",
    [urllib.error.URLError("refused"), socket.gaierror("dns"), ValueError("bad json"), RuntimeError("503")],
    ids=["urlerror", "gaierror", "json", "runtime"],
)
def test_lookup_generic_exception_converges_to_dead_letter(m08, analyst, exc):
    _publish_one(m08, analyst, "f1-lookup-generic-exc")
    repo, clock = m08["repository"], m08["clock"]
    bus = Mock(spec=LocalEventBus)
    bus.publish.side_effect = TimeoutError("lost")
    bus.lookup.side_effect = exc
    for i in range(12):
        OutboxPublisher(repo, bus, clock=clock).run_once(f"w{i}")
        clock.advance(600)
    (event,) = repo.snapshot().outbox.values()
    assert (event.status, event.attempt_count, event.last_error_code) == ("dead_letter", 5, "publisher_unknown")
    assert (bus.publish.call_count, bus.lookup.call_count) == (1, 5)


def test_poison_lookup_exception_does_not_block_later_withdrawal(m08, analyst, analyst_reviewer):
    _, _, pub = _publish_one(m08, analyst, "f1-poison-blocks-withdrawal")
    repo, clock = m08["repository"], m08["clock"]
    (first,) = repo.snapshot().outbox.values()
    clock.advance(1)
    _withdraw_for_restore(m08, analyst_reviewer, pub)
    sent = []
    bus = Mock(spec=LocalEventBus)

    def publish(env):
        sent.append(env["event_type"])
        if env["event_id"] == first.event_id:
            raise TimeoutError("lost")
        return "accepted"

    bus.publish.side_effect = publish
    bus.lookup.side_effect = urllib.error.URLError("refused")
    for i in range(6):
        OutboxPublisher(repo, bus, clock=clock).run_once(f"w{i}")
        clock.advance(600)
    assert sent == ["publication.created", "publication.withdrawn"]
    assert repo.snapshot().outbox[TENANT, first.event_id].last_error_code == "publisher_unknown"
    assert bus.lookup.call_args_list == [call(first.event_id)] * 5
    by_type = {e.event_type: (e.status, e.attempt_count) for e in repo.snapshot().outbox.values()}
    assert by_type == {"publication.created": ("dead_letter", 5), "publication.withdrawn": ("published", 0)}


@pytest.mark.parametrize(
    "exc",
    [urllib.error.URLError("refused"), ValueError("bad response"), RuntimeError("500")],
    ids=["urlerror", "valueerror", "runtime"],
)
def test_publish_generic_exception_does_not_abort_batch_or_blind_resend(m08, analyst, analyst_reviewer, exc):
    _, _, pub = _publish_one(m08, analyst, "f1-publish-generic-exc")
    repo, clock = m08["repository"], m08["clock"]
    (first,) = repo.snapshot().outbox.values()
    clock.advance(1)
    _withdraw_for_restore(m08, analyst_reviewer, pub)
    publish_types = []
    bus = Mock(spec=LocalEventBus)

    def publish(env):
        publish_types.append(env["event_type"])
        if env["event_id"] == first.event_id:
            raise exc
        return "accepted"

    bus.publish.side_effect = publish
    bus.lookup.return_value = LOOKUP_UNCONFIRMED
    res = OutboxPublisher(repo, bus, clock=clock).run_once("batch")
    assert (res.processed, res.retried, res.dead_lettered) == (1, 1, 0)
    assert publish_types == ["publication.created", "publication.withdrawn"]
    by_type = {e.event_type: (e.status, e.last_error_code) for e in repo.snapshot().outbox.values()}
    assert by_type == {
        "publication.created": ("retry", "publisher_unknown"),
        "publication.withdrawn": ("published", None),
    }

    # Generic exception on confirmed resend must also preserve pending-check marker without aborting.
    clock.advance(10)
    bus.lookup.return_value = LOOKUP_CONFIRMED_NOT_SENT
    res2 = OutboxPublisher(repo, bus, clock=clock).run_once("resend")
    assert (res2.processed, res2.retried, res2.dead_lettered) == (0, 1, 0)
    created = repo.snapshot().outbox[(TENANT, first.event_id)]
    assert (created.status, created.last_error_code, created.attempt_count) == ("retry", "publisher_unknown", 2)


@pytest.mark.parametrize("rival_outcome", ["timeout", "accepted"])
def test_stale_confirmed_not_sent_two_restored_repos_resends_once(m08, analyst, rival_outcome):
    _publish_one(m08, analyst, f"f2-stale-restore-{rival_outcome}")
    repo_a, clock = m08["repository"], m08["clock"]
    (event,) = repo_a.snapshot().outbox.values()
    broker = []
    bus = Mock(spec=LocalEventBus)
    bus.publish.side_effect = TimeoutError("lost")
    bus.lookup.return_value = "not_found"
    OutboxPublisher(repo_a, bus, clock=clock).run_once("first")
    clock.advance(10)

    repo_b = type(repo_a)(send_journal=repo_a.send_journal)
    repo_b.replace_for_test(repo_a.snapshot())
    bus_a, bus_b = Mock(spec=LocalEventBus), Mock(spec=LocalEventBus)

    def publish_b(env):
        broker.append("B")
        if rival_outcome == "timeout":
            raise TimeoutError("lost")
        return "accepted"

    bus_b.publish.side_effect = publish_b
    bus_b.lookup.side_effect = [LOOKUP_CONFIRMED_NOT_SENT]

    def lookup_a(_):
        # Answer was true before A stalled while B rotated the ticket and sent.
        OutboxPublisher(repo_b, bus_b, clock=clock).run_once("B")
        return LOOKUP_CONFIRMED_NOT_SENT

    bus_a.lookup.side_effect = lookup_a
    bus_a.publish.side_effect = lambda env: broker.append("A") or "accepted"
    res_a = OutboxPublisher(repo_a, bus_a, clock=clock).run_once("A")
    assert broker == ["B"]
    assert (res_a.processed, res_a.retried, res_a.dead_lettered) == (0, 1, 0)
    stored_a = repo_a.snapshot().outbox[(TENANT, event.event_id)]
    assert (stored_a.status, stored_a.last_error_code) == ("retry", "send_journal_claim_stale")

    # On retry, A re-queries instead of hitting broker_contradiction or resending.
    clock.advance(10)
    bus_a.lookup.side_effect = None
    bus_a.lookup.return_value = EventLookupResult(LOOKUP_ACCEPTED, event.envelope())
    assert OutboxPublisher(repo_a, bus_a, clock=clock).run_once("A-recheck").processed == 1
    assert broker == ["B"]


def test_stale_confirmed_not_sent_same_db_same_worker_id_resends_once(m08, analyst):
    _publish_one(m08, analyst, "f2-stale-same-worker")
    repo, clock = m08["repository"], m08["clock"]
    broker = []
    bus = Mock(spec=LocalEventBus)
    bus.publish.side_effect = TimeoutError("lost")
    bus.lookup.return_value = "not_found"
    OutboxPublisher(repo, bus, clock=clock).run_once("first")
    clock.advance(10)

    bus_a, bus_b = Mock(spec=LocalEventBus), Mock(spec=LocalEventBus)
    bus_a.publish.side_effect = lambda env: broker.append("A") or "accepted"
    a_paused, b_sending = Event(), Event()

    def lookup_a(_):
        a_paused.set()
        b_sending.wait(5)
        return LOOKUP_CONFIRMED_NOT_SENT

    bus_a.lookup.side_effect = lookup_a
    out_a = []

    def run_a():
        try:
            out_a.append(OutboxPublisher(repo, bus_a, clock=clock).run_once("outbox-1"))
        except Exception as exc:
            out_a.append(exc)

    thread = Thread(target=run_a)
    thread.start()
    assert a_paused.wait(5)
    clock.advance(31)
    bus_b.lookup.return_value = LOOKUP_CONFIRMED_NOT_SENT

    def publish_b(env):
        broker.append("B")
        b_sending.set()
        thread.join(5)
        return "accepted"

    bus_b.publish.side_effect = publish_b
    res_b = OutboxPublisher(repo, bus_b, clock=clock).run_once("outbox-1")
    assert broker == ["B"]
    assert res_b.processed == 1
    assert len(out_a) == 1 and out_a[0].lease_lost == 1


def test_first_send_verifies_ticket_still_valid_before_publish(m08, analyst):
    _publish_one(m08, analyst, "f2-first-send-ticket")
    repo, clock = m08["repository"], m08["clock"]
    (event,) = repo.snapshot().outbox.values()
    real_claim = repo.send_journal.claim

    def rotate_ticket_after_claim(*args, **kwargs):
        claim = real_claim(*args, **kwargs)
        repo.send_journal._memory.execute(
            "UPDATE m08_started SET ticket='superseded-ticket' WHERE action_slot=?",
            (claim.action_slot,),
        )
        return claim

    repo.send_journal.claim = rotate_ticket_after_claim
    bus = Mock(spec=LocalEventBus)
    res = OutboxPublisher(repo, bus, clock=clock).run_once("stale-first")
    assert (res.processed, res.retried, res.dead_lettered, bus.publish.call_count) == (0, 1, 0, 0)
    stored = repo.snapshot().outbox[(TENANT, event.event_id)]
    assert (stored.status, stored.last_error_code) == ("retry", "send_journal_claim_stale")


def test_cross_process_stale_confirmed_not_sent_resends_once(tmp_path, analyst):
    journal_path = tmp_path / "journal.sqlite3"
    SendJournal.provision(journal_path)
    world = _file_m08(journal_path)
    _publish_one(world, analyst, "f2-xproc-stale")
    bus = Mock(spec=LocalEventBus)
    bus.publish.side_effect = TimeoutError("lost")
    bus.lookup.return_value = "not_found"
    OutboxPublisher(world["repository"], bus, clock=world["clock"]).run_once("first")
    world["clock"].advance(10)
    snapshot = world["repository"].snapshot()

    broker_path = tmp_path / "broker.sqlite3"
    broker = _SharedBrokerFile.create(broker_path)
    ready_dir = tmp_path / "barrier"
    ready_dir.mkdir()

    ctx = multiprocessing.get_context("spawn")
    with ProcessPoolExecutor(max_workers=2, mp_context=ctx) as pool:
        f1 = pool.submit(_spawn_stale_confirmed_worker, snapshot, str(journal_path), str(broker_path), str(ready_dir), "w1", "p1")
        f2 = pool.submit(_spawn_stale_confirmed_worker, snapshot, str(journal_path), str(broker_path), str(ready_dir), "w2", "p2")
        pid1, r1 = f1.result(timeout=30)
        pid2, r2 = f2.result(timeout=30)

    assert len({pid1, pid2, os.getpid()}) == 3
    pub_calls, lkp_calls = broker.counts()
    assert pub_calls == 1 and lkp_calls >= 2
    assert r1[4] == "published" and r2[4] == "published"
    assert [r1[5], r2[5]] == [None, None]


def test_deleted_started_claim_while_db_attempted_halts_as_contradiction(tmp_path, analyst):
    journal_path = tmp_path / "journal.sqlite3"
    SendJournal.provision(journal_path)
    world = _file_m08(journal_path)
    _publish_one(world, analyst, "f3-deleted-started")
    clock = world["clock"]
    bus = Mock(spec=LocalEventBus)
    bus.publish.side_effect = TimeoutError("lost")
    bus.lookup.return_value = "not_found"
    assert OutboxPublisher(world["repository"], bus, clock=clock).run_once("a").retried == 1
    clock.advance(10)

    with closing(sqlite3.connect(journal_path, isolation_level=None)) as db:
        db.execute("DELETE FROM m08_started")

    lookup_before = bus.lookup.call_count
    bus.publish.side_effect = None
    bus.publish.return_value = "accepted"
    bus.lookup.return_value = LOOKUP_CONFIRMED_NOT_SENT
    res = OutboxPublisher(world["repository"], bus, clock=clock).run_once("b")
    assert (res.dead_lettered, res.processed, bus.publish.call_count, bus.lookup.call_count) == (1, 0, 1, lookup_before)
    (stored,) = world["repository"].snapshot().outbox.values()
    assert (stored.status, stored.last_error_code) == ("dead_letter", "send_journal_db_contradiction")
    with closing(sqlite3.connect(journal_path)) as db:
        assert db.execute("SELECT count(*), max(confirmed) FROM m08_started").fetchall() == [(0, None)]


def test_legitimate_crash_between_prepare_and_claim_remains_lookup_only(tmp_path, analyst):
    journal_path = tmp_path / "journal.sqlite3"
    SendJournal.provision(journal_path)
    world = _file_m08(journal_path)
    _publish_one(world, analyst, "f3-crash-after-prepare")
    repo, clock = world["repository"], world["clock"]

    class _Crash(BaseException):
        pass

    orig_claim = repo.send_journal.claim

    def crash_before_claim(*args, **kwargs):
        raise _Crash("crash between prepare and claim")

    repo.send_journal.claim = crash_before_claim
    bus = Mock(spec=LocalEventBus)
    bus.lookup.return_value = "not_found"
    with pytest.raises(_Crash):
        OutboxPublisher(repo, bus, clock=clock).run_once("crashed")
    repo.send_journal.claim = orig_claim

    (interrupted,) = repo.snapshot().outbox.values()
    assert (interrupted.last_error_code, interrupted.attempt_count) == ("send_journal_preclaim_takeover", 0)
    clock.advance(31)
    res = OutboxPublisher(repo, bus, clock=clock).run_once("recovered")
    assert (res.retried, res.dead_lettered, bus.publish.call_count, bus.lookup.call_count) == (1, 0, 0, 1)
    (stored,) = repo.snapshot().outbox.values()
    assert (stored.status, stored.last_error_code) == ("retry", "publisher_unknown")


def test_post_claim_journal_lock_preserves_contradiction_detection(tmp_path, analyst):
    journal_path = tmp_path / "journal.sqlite3"
    SendJournal.provision(journal_path)
    world = _file_m08(journal_path, lock_timeout_seconds=0.05)
    _publish_one(world, analyst, "f3-post-claim-lock")
    repo, clock = world["repository"], world["clock"]
    orig_verify = repo.send_journal.verify_send_ticket
    holder = {}

    def lock_before_verify(claim):
        holder["conn"] = _acquire_exclusive_lock(journal_path)
        return orig_verify(claim)

    repo.send_journal.verify_send_ticket = lock_before_verify
    bus = Mock(spec=LocalEventBus)
    res = OutboxPublisher(repo, bus, clock=clock).run_once("a")
    holder["conn"].execute("ROLLBACK")
    holder["conn"].close()
    repo.send_journal.verify_send_ticket = orig_verify

    assert (res.retried, bus.publish.call_count) == (1, 0)
    (stored,) = repo.snapshot().outbox.values()
    assert (stored.status, stored.last_error_code) == ("retry", "send_journal_locked_after_claim")

    # Even if m08_started disappears afterward, the post-claim retry must halt as contradiction.
    with closing(sqlite3.connect(journal_path, isolation_level=None)) as db:
        db.execute("DELETE FROM m08_started")
    clock.advance(10)
    res2 = OutboxPublisher(repo, bus, clock=clock).run_once("b")
    assert (res2.dead_lettered, bus.publish.call_count) == (1, 0)
    (stored2,) = repo.snapshot().outbox.values()
    assert (stored2.status, stored2.last_error_code) == ("dead_letter", "send_journal_db_contradiction")


def test_transient_lock_before_first_claim_recovers_and_publishes_once(tmp_path, analyst):
    journal_path = tmp_path / "journal.sqlite3"
    SendJournal.provision(journal_path)
    world = _file_m08(journal_path, lock_timeout_seconds=0.05)
    _publish_one(world, analyst, "f5-lock-before-claim")
    bus = _recording_bus()
    conn = _acquire_exclusive_lock(journal_path)
    first = OutboxPublisher(world["repository"], bus, clock=world["clock"]).run_once("a")
    conn.execute("ROLLBACK")
    conn.close()
    assert (first.retried, bus.publish.call_count) == (1, 0)
    (mid,) = world["repository"].snapshot().outbox.values()
    assert (mid.status, mid.last_error_code) == ("retry", "send_journal_locked")

    world["clock"].advance(10)
    second = OutboxPublisher(world["repository"], bus, clock=world["clock"]).run_once("b")
    assert (second.processed, bus.publish.call_count, bus.lookup.call_count) == (1, 1, 0)
    (done,) = world["repository"].snapshot().outbox.values()
    assert (done.status, done.attempt_count, done.last_error_code) == ("published", 1, None)


def test_transient_lock_at_withdrawal_persists_db_and_halts_as_unreserved(tmp_path, analyst, analyst_reviewer):
    journal_path = tmp_path / "journal.sqlite3"
    SendJournal.provision(journal_path)
    world = _file_m08(journal_path, lock_timeout_seconds=0.05)
    _, _, pub = _publish_one(world, analyst, "f5-lock-withdrawal")
    bus = _recording_bus()
    assert OutboxPublisher(world["repository"], bus, clock=world["clock"]).run_once("a").processed == 1

    conn = _acquire_exclusive_lock(journal_path)
    assert _withdraw_for_restore(world, analyst_reviewer, pub)["state"] == "withdrawn"
    conn.execute("ROLLBACK")
    conn.close()

    res = OutboxPublisher(world["repository"], bus, clock=world["clock"]).run_once("b")
    assert (res.dead_lettered, res.processed, bus.publish.call_count) == (1, 0, 1)
    by_type = {e.event_type: (e.status, e.attempt_count, e.last_error_code) for e in world["repository"].snapshot().outbox.values()}
    assert by_type == {
        "publication.created": ("published", 0, None),
        "publication.withdrawn": ("dead_letter", 1, "send_journal_unreserved"),
    }


def test_precutover_unreserved_pending_event_dead_letters(tmp_path, analyst):
    journal_path = tmp_path / "journal.sqlite3"
    SendJournal.provision(journal_path)
    world = _file_m08(journal_path)
    _publish_one(world, analyst, "f5-precutover-unreserved")
    # Simulate an existing DB cut over to a freshly provisioned SendJournal with no reservation.
    with closing(sqlite3.connect(journal_path, isolation_level=None)) as db:
        db.execute("DELETE FROM m08_envelope")
    bus = _recording_bus()
    res = OutboxPublisher(world["repository"], bus, clock=world["clock"]).run_once("cutover")
    assert (res.dead_lettered, res.processed, bus.publish.call_count) == (1, 0, 0)
    (stored,) = world["repository"].snapshot().outbox.values()
    assert (stored.status, stored.last_error_code) == ("dead_letter", "send_journal_unreserved")


def test_revocation_before_auto_publication_survives_restore_without_dispatch(m08, analyst):
    service, repo = m08["service"], m08["repository"]
    series = create_series(service, analyst, "revoked-before-dispatch").data
    version = service.create_recommendation_version(
        analyst, series["id"], version_body(REPORT_A), expected_version=1, idempotency_key="revoked-version",
    ).data
    register_bundle_for(m08, version["id"], REPORT_A)
    set_audience_for_series(m08, series["id"], default_candidates(1))
    consumer = M08EventConsumer(service)
    consumer.consume(signature_event(REPORT_A, SIGNATURE_A))
    before = repo.snapshot()
    revoked = revocation_event(REPORT_A, SIGNATURE_A)
    bus = Mock(spec=LocalEventBus)
    for _ in range(2):
        repo.replace_for_test(before)
        consumer.consume(revoked)
        assert PublicationWorker(service).run_once("worker").processed == 0
        (job,) = repo.snapshot().jobs.values()
        assert (job.status, job.last_error_code) == ("dead_letter", "supporting_report_signature_revoked")
        assert not repo.snapshot().outbox
        assert OutboxPublisher(repo, bus, clock=m08["clock"]).run_once("outbox").processed == 0
    bus.publish.assert_not_called()
    bus.lookup.assert_not_called()


def test_expired_retry_lease_after_preclaim_lock_requires_lookup(tmp_path, analyst):
    path = SendJournal.provision(tmp_path / "journal.sqlite3")
    world = _file_m08(path, lock_timeout_seconds=0.05)
    _publish_one(world, analyst, "expired-after-lock")
    repo, clock = world["repository"], world["clock"]
    bus = LocalEventBus()
    bus.publish = Mock(wraps=bus.publish)
    bus.lookup = Mock(wraps=bus.lookup)
    worker = OutboxPublisher(repo, bus, clock=clock)
    with closing(_acquire_exclusive_lock(path)):
        assert worker.run_once("locked").retried == 1
    clock.advance(10)
    (event,) = repo.snapshot().outbox.values()
    assert worker._lease("stalled", 1) == [(TENANT, event.event_id)]
    clock.advance(31)
    assert worker.run_once("successor").retried == 1
    bus.lookup.assert_called_once_with(event.event_id)
    bus.publish.assert_not_called()
    bus.lookup_mode = LOOKUP_CONFIRMED_NOT_SENT
    clock.advance(10)
    assert worker.run_once("successor").processed == 1
    assert bus.lookup.call_count == 2
    bus.publish.assert_called_once_with(event.envelope())


@pytest.mark.parametrize("scenario", ["A", "B", "C", "D"])
def test_preclaim_interleavings(tmp_path, analyst, monkeypatch, scenario):
    path = SendJournal.provision(tmp_path / "journal.sqlite3")
    world = _file_m08(path, lock_timeout_seconds=0.05)
    _publish_one(world, analyst, f"preclaim-{scenario}")
    repo, clock = world["repository"], world["clock"]
    bus = Mock(spec=LocalEventBus)
    bus.lookup.return_value = LOOKUP_CONFIRMED_NOT_SENT
    bus.publish.return_value = LOOKUP_ACCEPTED
    worker = OutboxPublisher(repo, bus, clock=clock)
    (event,) = repo.snapshot().outbox.values()

    if scenario in ("B", "C"):
        with closing(_acquire_exclusive_lock(path)):
            assert worker.run_once("first").retried == 1
        clock.advance(10)
    if scenario in ("A", "C"):
        assert worker._lease("stalled", 1) == [(TENANT, event.event_id)]
    else:
        with monkeypatch.context() as patch:
            patch.setattr(repo.send_journal, "claim", Mock(side_effect=InterruptedError()))
            with pytest.raises(InterruptedError):
                worker.run_once("interrupted")
    clock.advance(31)
    if scenario != "B":
        with closing(_acquire_exclusive_lock(path)):
            assert worker.run_once("successor").retried == 1
        clock.advance(10)
    with closing(sqlite3.connect(path)) as db:
        assert db.execute("SELECT count(*) FROM m08_started").fetchone() == (0,)
    assert worker.run_once("recovered").processed == 1
    assert bus.method_calls == [call.lookup(event.event_id), call.publish(event.envelope())]


def test_preclaim_batch_lock_takeover(tmp_path, analyst, monkeypatch):
    path = SendJournal.provision(tmp_path / "journal.sqlite3")
    world = _file_m08(path, lock_timeout_seconds=0.05)
    service, repo, clock = world["service"], world["repository"], world["clock"]
    series = create_series(service, analyst, "preclaim-batch").data
    set_audience_for_series(world, series["id"], default_candidates(1))
    for version in range(1, 9):
        report = str(uuid4())
        created = service.create_recommendation_version(
            analyst, series["id"], version_body(report), expected_version=version,
            idempotency_key=f"preclaim-batch-{version}",
        ).data
        register_bundle_for(world, created["id"], report)
        M08EventConsumer(service).consume(signature_event(report, str(uuid4())))
    assert PublicationWorker(service).run_once("publish").processed == 8
    bus = Mock(spec=LocalEventBus)
    bus.lookup.return_value = LOOKUP_CONFIRMED_NOT_SENT
    bus.publish.return_value = LOOKUP_ACCEPTED
    worker = OutboxPublisher(repo, bus, clock=clock)
    claim = repo.send_journal.claim
    waiting = []

    def delayed(event, *args, **kwargs):
        # Model five seconds of lock contention per item on the fixed clock.
        waiting.append(event.event_id)
        clock.advance(5)
        if len(waiting) == 6:
            monkeypatch.setattr(repo.send_journal, "claim", claim)
            assert OutboxPublisher(repo, bus, clock=clock).run_once("second").retried == 8
        return claim(event, *args, **kwargs)

    monkeypatch.setattr(repo.send_journal, "claim", delayed)
    with closing(_acquire_exclusive_lock(path)):
        assert worker.run_once("first").lease_lost == 3
    clock.advance(600)
    assert worker.run_once("unlocked").processed == 8
    ids = {e.event_id for e in repo.snapshot().outbox.values()}
    assert {c.args[0] for c in bus.lookup.call_args_list} == ids - set(waiting[:5])
    assert bus.lookup.call_count == 3
    assert {c.args[0]["event_id"] for c in bus.publish.call_args_list} == ids
    assert bus.publish.call_count == 8


@pytest.mark.parametrize("first_lock,expired,interrupt", [
    (False, True, "lock"),
    (True, True, "lock"),
    (True, True, "crash"),
    (True, False, "crash"),
])
def test_repeated_interruption_before_claim_still_checks_original(
    tmp_path, analyst, monkeypatch, first_lock, expired, interrupt,
):
    path = SendJournal.provision(tmp_path / "journal.sqlite3")
    world = _file_m08(path, lock_timeout_seconds=0.05)
    _publish_one(world, analyst, "interrupted-preclaim")
    repo, clock = world["repository"], world["clock"]
    bus = LocalEventBus()
    bus.publish = Mock(wraps=bus.publish)
    bus.lookup = Mock(wraps=bus.lookup)
    worker = OutboxPublisher(repo, bus, clock=clock)
    if first_lock:
        with closing(_acquire_exclusive_lock(path)):
            assert worker.run_once("locked").retried == 1
        clock.advance(10)
    (event,) = repo.snapshot().outbox.values()
    if expired:
        assert worker._lease("stalled", 1) == [(TENANT, event.event_id)]
        clock.advance(31)

    if interrupt == "lock":
        with closing(_acquire_exclusive_lock(path)):
            assert worker.run_once("successor").retried == 1
        clock.advance(10)
    else:
        class _Crash(BaseException):
            pass

        with monkeypatch.context() as override, pytest.raises(_Crash):
            override.setattr(repo.send_journal, "claim", Mock(side_effect=_Crash))
            worker.run_once("successor")
        clock.advance(31)
    with closing(sqlite3.connect(path)) as db:
        assert db.execute("SELECT count(*) FROM m08_started").fetchone() == (0,)
    bus.lookup.assert_not_called()
    bus.publish.assert_not_called()

    result = worker.run_once("recovered")
    (stored,) = repo.snapshot().outbox.values()
    assert (result.retried, result.dead_lettered, stored.last_error_code) == (1, 0, "publisher_unknown")
    bus.lookup.assert_called_once_with(event.event_id)
    bus.publish.assert_not_called()

    bus.lookup_mode = LOOKUP_CONFIRMED_NOT_SENT
    clock.advance(60)
    assert worker.run_once("confirmed").processed == 1
    assert worker.run_once("again").processed == 0
    assert bus.lookup.call_count == 2
    bus.publish.assert_called_once_with(event.envelope())
    with closing(sqlite3.connect(path)) as db:
        assert db.execute("SELECT count(*), min(confirmed) FROM m08_started").fetchone() == (1, 1)


def test_preclaim_retry_that_reached_transport_requires_its_claim(tmp_path, analyst):
    path = SendJournal.provision(tmp_path / "journal.sqlite3")
    world = _file_m08(path, lock_timeout_seconds=0.05)
    _publish_one(world, analyst, "interrupted-after-lock")
    repo, clock = world["repository"], world["clock"]
    bus = Mock(spec=LocalEventBus)
    worker = OutboxPublisher(repo, bus, clock=clock)
    with closing(_acquire_exclusive_lock(path)):
        assert worker.run_once("locked").retried == 1
    clock.advance(10)

    class _Crash(BaseException):
        pass

    bus.publish.side_effect = _Crash
    with pytest.raises(_Crash):
        worker.run_once("recovered")
    with closing(sqlite3.connect(path, isolation_level=None)) as db:
        assert db.execute("DELETE FROM m08_started").rowcount == 1
    clock.advance(31)
    bus.lookup.return_value = LOOKUP_CONFIRMED_NOT_SENT
    assert worker.run_once("takeover").dead_lettered == 1
    (stored,) = repo.snapshot().outbox.values()
    assert stored.last_error_code == "send_journal_db_contradiction"
    assert bus.publish.call_count == 1
    bus.lookup.assert_not_called()


@pytest.mark.parametrize("code", [
    "send_journal_locked", "send_journal_unavailable", "send_journal_locked_on_takeover",
    "send_journal_unavailable_on_takeover", "send_journal_preclaim_takeover", "provider_busy",
])
@pytest.mark.parametrize("resend", [False, True])
def test_transport_retry_cannot_set_internal_phase(tmp_path, analyst, code, resend):
    path = SendJournal.provision(tmp_path / "journal.sqlite3")
    world = _file_m08(path)
    _publish_one(world, analyst, "transport-phase")
    repo, clock = world["repository"], world["clock"]
    bus = Mock(spec=LocalEventBus)
    bus.lookup.return_value = LOOKUP_CONFIRMED_NOT_SENT
    bus.publish.side_effect = RetryableTaskError(code)
    worker = OutboxPublisher(repo, bus, clock=clock)
    if resend:
        assert worker._lease("stalled", 1)
        clock.advance(31)
    assert worker.run_once("sender").retried == 1
    assert bus.lookup.call_count == int(resend)
    bus.publish.assert_called_once()
    (pending,) = repo.snapshot().outbox.values()

    with closing(sqlite3.connect(path, isolation_level=None)) as db:
        assert db.execute("DELETE FROM m08_started").rowcount == 1
    clock.advance(10)
    bus.publish.side_effect = None
    bus.publish.return_value = "accepted"
    assert worker.run_once("restart").dead_lettered == 1
    (stopped,) = repo.snapshot().outbox.values()
    assert stopped.last_error_code == "send_journal_db_contradiction"
    assert pending.last_error_code == "publisher_unknown"
    assert bus.lookup.call_count == int(resend)
    bus.publish.assert_called_once()


@pytest.mark.parametrize("failure", ["reply", "exception"])
@pytest.mark.parametrize("reserved", ["publisher_not_accepted", "send_journal_locked", "send_journal_preclaim_takeover", "x" * 59, "provider details"])
def test_lookup_unavailability_cannot_impersonate_a_rejection_or_journal_error(m08, analyst, failure, reserved):
    _publish_one(m08, analyst, "lookup-reason")
    repo, clock = m08["repository"], m08["clock"]
    bus = Mock(spec=LocalEventBus)
    bus.publish.side_effect = TimeoutError("receipt missing")
    if failure == "exception":
        bus.lookup.side_effect = LookupUnavailableError(code=reserved)
    else:
        bus.lookup.return_value = EventLookupResult(LOOKUP_UNAVAILABLE, reason=reserved)
    assert OutboxPublisher(repo, bus, clock=clock).run_once("first").dead_lettered == 1
    (held,) = repo.snapshot().outbox.values()
    assert held.last_error_code == "lookup_unavailable"
    bus.publish.assert_called_once()
    bus.lookup.assert_called_once_with(held.event_id)


def test_restored_retry_with_claim_and_missing_phase_reconciles_existing_envelope(m08, analyst):
    _publish_one(m08, analyst, "restored-with-claim")
    repo, clock = m08["repository"], m08["clock"]
    bus = LocalEventBus()
    bus.publish = Mock(wraps=bus.publish)
    bus.lookup = Mock(wraps=bus.lookup)

    def restore(state):
        (event,) = state.outbox.values()
        pub = state.publications[(TENANT, event.aggregate_id)]
        repo.send_journal.claim(event, pub.recommendation_version_id, lookup_only=False)
        event.status = "retry"
        event.attempt_count = 1
        event.last_error_code = None
        return event

    original = repo.atomic(restore)
    bus.envelopes[original.event_id] = original.envelope()
    assert OutboxPublisher(repo, bus, clock=clock).run_once("restart").processed == 1
    bus.lookup.assert_called_once_with(original.event_id)
    bus.publish.assert_not_called()


@pytest.mark.parametrize("reply", ["accepted", EventLookupResult("accepted")])
def test_lookup_without_any_receipt_cannot_confirm(m08, analyst, reply):
    _publish_one(m08, analyst, "no-original-receipt")
    bus = Mock(spec=LocalEventBus)
    bus.publish.side_effect = TimeoutError()
    bus.lookup.return_value = reply
    result = OutboxPublisher(m08["repository"], bus, clock=m08["clock"]).run_once("worker")
    assert result.processed == 0 and result.dead_lettered == 1
    bus.publish.assert_called_once()
    bus.lookup.assert_called_once()


def _recording_bus():
    bus = LocalEventBus()
    return Mock(wraps=bus, envelopes=bus.envelopes)
