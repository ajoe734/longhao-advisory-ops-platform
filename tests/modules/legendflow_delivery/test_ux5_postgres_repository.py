"""UX5-DELIVERY-DEV-11: storage acceptance and per-item lease isolation for M09.

The PostgreSQL adapter itself was delivered by UX5-DELIVERY-DEV-8. These cases
run it through the same disposable PostgreSQL 16 fixture (a missing toolchain
fails, it never skips) and add what that card did not prove: the complete
stored state after a rebuild, competing service instances, and a batch that
survives one lost lease. Every provider, authority and broker is synthetic.
"""
from __future__ import annotations

from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from copy import deepcopy
from dataclasses import asdict, replace
from datetime import timedelta
import multiprocessing
import os
import threading
from uuid import uuid4

import pytest

from conftest import (
    CHANNEL_PROOF_LINE_OK, ENTITLEMENT_A1, MEMBER_A, MEMBER_B, NOW, OPERATOR, PUBLICATION_X, RECIPIENT_A1,
    REPORT_VERSION_X, TENANT, WEBHOOK_KEY_ID, dispatch, seed_publication, send_receipt, set_entitlement,
)
from modules.legendflow_delivery.composition import configured_repository
from modules.legendflow_delivery.domain import (
    ActorContext, ConflictError, DependencyUnavailableError, NotFoundError, canonical_hash, wire_time,
)
from modules.legendflow_delivery.ports import FakeChannelSendPort, SendOutcome, VerifiedChannelProof
from modules.legendflow_delivery.repository import Scope
from test_contract_worker_http import _envelope
from test_ux5_persistent_composition import (
    RECIPIENT_B, _break_commit, _counts, _created, _two_member_host, cluster, pg,  # noqa: F401
)
from workers.tasks.legendflow_delivery import tasks
from workers.tasks.legendflow_delivery.tasks import DispatchWorker, LocalEventBus, OutboxPublisher

ASSET = "71000000-0000-0000-0000-000000000001"
CONSENT = "74000000-0000-0000-0000-000000000001"
OTHER_TENANT = "10000000-0000-0000-0000-000000000099"
BIND = {"channel": "line", "verified_channel_proof_ref": CHANNEL_PROOF_LINE_OK, "service_delivery_enabled": True}
KEYS = tuple(f"{PUBLICATION_X}:{suffix}" for suffix in (
    f"{RECIPIENT_A1}:legendflow", f"{RECIPIENT_A1}:line", f"{RECIPIENT_B}:legendflow",
))


class CountingChannel(FakeChannelSendPort):
    """One synthetic provider shared by competing instances."""

    def __init__(self) -> None:
        super().__init__()
        self.sent: list[str] = []
        self.looked_up: list[str] = []
        self.on_send = lambda key: None

    def send(self, channel, destination_fingerprint, idempotency_key, content_sha256):
        self.sent.append(idempotency_key)
        outcome = super().send(channel, destination_fingerprint, idempotency_key, content_sha256)
        self.on_send(idempotency_key)
        return outcome

    def lookup(self, channel, idempotency_key):
        self.looked_up.append(idempotency_key)
        return super().lookup(channel, idempotency_key)


def _instance(pg, like=None):  # noqa: F811
    """A separately built repository and service; ``like`` shares only its clock and provider."""
    host = _two_member_host(pg)
    host.channel_proof.register(CHANNEL_PROOF_LINE_OK, VerifiedChannelProof(
        masked_destination="LINE:****abcd", destination_fingerprint="f" * 64, proof_asset_id=ASSET, verified_at=NOW,
    ))
    if like is None:
        return replace(host, channel_send=CountingChannel())
    return replace(host, channel_send=like.channel_send, clock=like.clock)


def _queue_batch(host, member):
    """Three queued deliveries: both members' feed plus one bound LINE channel."""
    host.service(environment="test").bind_member_channel(member, BIND, idempotency_key="bind-line-0001")
    assert host.consumer(tenant_id=TENANT, environment="test").consume(_created()).status == "applied"


def _read(host, area, command=None):
    return host.repository.read(lambda state: state, scope=Scope(TENANT, area, command))


def _message_key(host, job):
    return _read(host, "staff_list").deliveries[TENANT, job.message_id].provider_idempotency_key


# ---- stored state ------------------------------------------------------

_STORED = {
    "staff_list": ("deliveries", "delivery_by_idempotency_key", "attempts", "receipts", "receipt_index", "jobs",
                   "job_by_message", "provider_pending"),
    "channel": ("channel_bindings", "binding_index"),
    "preference": ("preferences", "preference_index", "consents", "suppressions"),
    "webhook": ("webhook_nonces",),
    "consumer": ("inbox", "publications", "entitlements", "identity_links"),
    "outbox": ("outbox",),
}


def _load(dsn, commands):
    repository = configured_repository(dsn)
    loaded = {}
    for area, names in _STORED.items():
        state = repository.read(lambda state: state, scope=Scope(TENANT, area))
        loaded.update({name: getattr(state, name) for name in names})
    loaded["idempotency"] = {}
    for command in commands:
        loaded["idempotency"].update(repository.read(
            lambda state: state.idempotency, scope=Scope(TENANT, "channel", command)))
    return os.getpid(), loaded


def _record_commits(repository):
    """Collect what each committed callback intended to store, before PostgreSQL returns it."""
    committed, audits, atomic = {}, [], repository.atomic

    def recording(callback, *, scope):
        seen = {}

        def capture(state):
            result = callback(state)
            seen["state"] = deepcopy(state)
            return result

        result = atomic(capture, scope=scope)
        for name, rows in vars(seen["state"]).items():
            if name == "audit_events":
                audits.extend(rows)
            elif name == "provider_pending" and seen["state"].jobs:
                committed[name] = rows
            else:
                committed.setdefault(name, {}).update(rows)
        return result

    repository.atomic = recording
    return committed, audits


def _comparable(name, rows):
    # PostgreSQL owns updated_at on every UPDATE, the job row version and the outbox sequence.
    owned = {"updated_at"} | {"jobs": {"version"}, "outbox": {"sequence_no"}}.get(name, set())
    return {
        key: {k: v for k, v in asdict(row).items() if k not in owned} if hasattr(row, "__dataclass_fields__") else row
        for key, row in rows.items()
    }


def test_rebuilt_repository_reads_back_every_stored_record(pg, member_a, operator):  # noqa: F811
    host = _instance(pg)
    committed, audits = _record_commits(host.repository)
    service, consumer = host.service(environment="test"), host.consumer(tenant_id=TENANT, environment="test")
    pg.db.execute(
        "INSERT INTO customer.consent (tenant_id,id,customer_id,purpose,notice_version,granted,recorded_at,evidence_asset_id,channel) "
        "VALUES (%s,%s,%s,'marketing','v1',true,%s,%s,'line')", (TENANT, CONSENT, MEMBER_A, NOW, ASSET))
    for producer, event_type, aggregate, aggregate_id, payload in (
        ("M01", "customer.consent_changed", "customer", MEMBER_A,
         {"customer_id": MEMBER_A, "consent_id": CONSENT, "purpose": "marketing", "granted": True}),
        ("M01", "customer.identity_linked", "customer", MEMBER_B,
         {"customer_id": MEMBER_B, "identity_id": str(uuid4()), "provider": "line"}),
        ("M02", "entitlement.changed", "entitlement", ENTITLEMENT_A1,
         {"entitlement_id": ENTITLEMENT_A1, "customer_id": MEMBER_A, "contract_id": str(uuid4()), "state": "active",
          "decision_id": str(uuid4()), "valid_until": "2027-11-23T01:02:03Z"}),
    ):
        assert consumer.consume(_envelope(
            event_type, aggregate, aggregate_id, payload, producer=producer, event_id=str(uuid4()))).status == "applied"
    preference = {"channel": "line", "purpose": "marketing", "enabled": True, "consent_id": CONSENT}
    service.set_communication_preference(member_a, preference, idempotency_key="preference-0001")
    changed = service.set_communication_preference(member_a, {**preference, "enabled": False}, idempotency_key="preference-0002")
    _queue_batch(host, member_a)
    host.channel_send.queue(KEYS[2], SendOutcome("timeout", "ref-b"))
    result = host.dispatch_worker(environment="test").run_once("worker", TENANT)
    assert (result.leased, result.accepted, result.unknown) == (3, 2, 1)
    delivered = next(m for m in _read(host, "staff_list").deliveries.values() if m.provider_idempotency_key == KEYS[0])
    send_receipt({"service": service, "clock": host.clock}, {
        "event_id": str(uuid4()), "provider_message_ref": delivered.provider_message_ref, "delivery_id": delivered.id,
        "provider_status": "delivered", "provider_occurred_at": wire_time(NOW), "provider_receipt_asset_id": ASSET,
    }, idempotency_key="receipt-0001")
    unknown = next(m for m in _read(host, "staff_list").deliveries.values() if m.status == "unknown")
    host.channel_send.seed_accepted(KEYS[2], "ref-b")
    reconciled = service.reconcile_delivery(operator, unknown.id, {"reason_code": "lookup"},
                                            expected_version=unknown.version, idempotency_key="reconcile-0001")
    assert replace(host, publisher=LocalEventBus()).outbox_publisher(environment="test").run_once(
        "relay", limit=2, tenant_id=TENANT).processed == 2

    commands = [key[1:] for key in committed["idempotency"]]
    assert len(commands) == 5
    with ProcessPoolExecutor(1, mp_context=multiprocessing.get_context("spawn")) as pool:
        pid, stored = pool.submit(_load, pg.dsn, commands).result()
    assert pid != os.getpid()
    # A second reader sees the same rows, including the versions PostgreSQL assigned.
    assert stored == _load(pg.dsn, commands)[1]
    for name, rows in stored.items():
        assert rows or name in {"provider_pending", "suppressions"}, name
        assert _comparable(name, rows) == _comparable(name, committed.get(name, {})), name
    assert (len(stored["deliveries"]), len(stored["attempts"]), len(stored["receipts"]), len(stored["jobs"])) == (3, 4, 1, 3)
    assert {event.status for event in stored["outbox"].values()} == {"published", "pending"}

    # The version a caller was given is the version the next caller must present.
    assert f'"{stored["deliveries"][TENANT, unknown.id].version}"' == reconciled.etag
    assert f'"{stored["preferences"][TENANT, changed.data["id"]].version}"' == changed.etag == '"2"'

    rows = pg.db.execute("SELECT a.*, l.position FROM core.audit_event a JOIN delivery.audit_link l USING (tenant_id,id) "
                         "ORDER BY l.position").fetchall()
    assert [(str(r["id"]), str(r["actor_id"]), r["action"], str(r["correlation_id"]), r["occurred_at"],
             r["redacted_changes"]["result"], r["redacted_changes"]["aggregate_version"]) for r in rows] == [
        (e.id, e.actor_id, e.action, e.correlation_id, e.recorded_at, e.result, e.aggregate_version) for e in audits]
    assert [r["prior_hash"] for r in rows] == [None, *(r["event_hash"] for r in rows[:-1])]


def test_renewed_channel_proof_keeps_the_returned_version(pg, member_a):  # noqa: F811
    """Storing a newer proof changes the row, so the version given to the member must move with it."""
    host = _instance(pg)
    service = host.service(environment="test")
    first = service.bind_member_channel(member_a, BIND, idempotency_key="bind-first-0001")
    same = service.bind_member_channel(member_a, BIND, idempotency_key="bind-same-0001")
    assert first.etag == same.etag == '"1"'
    host.channel_proof.register(CHANNEL_PROOF_LINE_OK, VerifiedChannelProof(
        masked_destination="LINE:****abcd", destination_fingerprint="f" * 64, proof_asset_id=REPORT_VERSION_X,
        verified_at=NOW + timedelta(days=1),
    ))
    renewed = service.bind_member_channel(member_a, BIND, idempotency_key="bind-renewed-0001")
    binding, = _read(_instance(pg), "channel").channel_bindings.values()
    assert (binding.proof_asset_id, binding.verified_at) == (REPORT_VERSION_X, NOW + timedelta(days=1))
    assert (renewed.data["version"], renewed.etag) == (binding.version, '"2"')


def test_other_tenant_cannot_read_change_or_lease_deliveries(pg, member_a):  # noqa: F811
    host = _instance(pg)
    _queue_batch(host, member_a)
    pg.db.execute("INSERT INTO core.tenant (id, code) VALUES (%s, 'other-tenant')", (OTHER_TENANT,))
    pg.db.execute("INSERT INTO core.actor (tenant_id, id, subject_ref, actor_type, display_label) "
                  "VALUES (%s,%s,'other','human','fixture')", (OTHER_TENANT, OPERATOR))
    service, repository = host.service(environment="test"), host.repository
    delivery, *_ = _read(host, "staff_list").deliveries.values()
    before = _load(pg.dsn, [])[1]
    outsider = ActorContext(OTHER_TENANT, OPERATOR, frozenset({"delivery_operator"}), principal_type="staff")
    for area, names in _STORED.items():
        state = repository.read(lambda state: state, scope=Scope(OTHER_TENANT, area))
        assert not any(getattr(state, name) for name in names), area
    assert service.list_deliveries(outsider).data["items"] == []
    with pytest.raises(NotFoundError):
        service.reconcile_delivery(outsider, delivery.id, {"reason_code": "probe"}, expected_version=1,
                                   idempotency_key="outsider-0001")
    assert service.lease_jobs("outsider", OTHER_TENANT) == []
    bus = LocalEventBus()
    assert OutboxPublisher(repository, bus).run_once("outsider", tenant_id=OTHER_TENANT).processed == 0

    def forge(state):
        state.deliveries[TENANT, delivery.id] = replace(delivery, id=str(uuid4()))

    with pytest.raises(DependencyUnavailableError):
        repository.atomic(forge, scope=Scope(OTHER_TENANT, "staff_list"))
    assert _load(pg.dsn, [])[1] == before and not bus.envelopes


@pytest.mark.parametrize("table", ["idempotency_record", "outbox"])
def test_failed_receipt_commit_leaves_no_partial_write(pg, member_a, table):  # noqa: F811
    host = _instance(pg)
    _queue_batch(host, member_a)
    host.dispatch_worker(environment="test").run_once("worker", TENANT)
    message = next(m for m in _read(host, "staff_list").deliveries.values() if m.provider_idempotency_key == KEYS[0])
    env = {"service": host.service(environment="test"), "clock": host.clock}
    body = {"event_id": str(uuid4()), "provider_message_ref": message.provider_message_ref, "delivery_id": message.id,
            "provider_status": "delivered", "provider_occurred_at": wire_time(NOW), "provider_receipt_asset_id": ASSET}
    command = [(actor, "receive_message_receipt", "receipt-0001") for actor in (
        str(pg.db.execute("SELECT id FROM core.actor WHERE subject_ref=id::text AND actor_type='service' AND id<>%s",
                          ("00000000-0000-0000-0000-000000000001",)).fetchone()["id"]),)]
    before, counts = _load(pg.dsn, command)[1], _counts(pg)
    _break_commit(pg, table)
    with pytest.raises(DependencyUnavailableError):
        send_receipt(env, body, idempotency_key="receipt-0001")
    assert pg.db.execute("SELECT is_called FROM delivery.failure_probe").fetchone()["is_called"]
    assert (_load(pg.dsn, command)[1], _counts(pg)) == (before, counts)
    pg.db.execute(f"DROP TRIGGER fail_commit ON core.{table}")
    assert send_receipt(env, body, idempotency_key="receipt-0001").data["status"] == "accepted"
    after, now = _load(pg.dsn, command)[1], _counts(pg)
    assert after["deliveries"][TENANT, message.id].status == "delivered" and len(after["idempotency"]) == 1
    for name in ("delivery.receipt", "delivery.webhook_nonce", "delivery.audit_link", "core.audit_event",
                 "core.outbox", "core.idempotency_record"):
        assert now[name] == counts[name] + 1, name


# ---- two instances -----------------------------------------------------


def _together(*calls):
    barrier = threading.Barrier(len(calls))

    def run(call):
        barrier.wait(timeout=10)
        return call()

    with ThreadPoolExecutor(len(calls)) as pool:
        return list(pool.map(run, calls))


def test_two_instances_repeating_one_command_or_event_have_one_effect(pg, member_a):  # noqa: F811
    first = _instance(pg)
    second = _instance(pg, first)
    bound = _together(*(lambda service=host.service(environment="test"): service.bind_member_channel(
        member_a, BIND, idempotency_key="bind-race-0001") for host in (first, second)))
    assert sorted(response.idempotency_replayed for response in bound) == [False, True]
    assert bound[0].data == bound[1].data
    consumed = _together(*(lambda consumer=host.consumer(tenant_id=TENANT, environment="test"): consumer.consume(_created())
                           for host in (first, second)))
    assert sorted(result.status for result in consumed) == ["applied", "duplicate"]
    counts = _counts(pg)
    assert counts["delivery.message"] == counts["delivery.dispatch_job"] == counts["core.outbox"] == 3
    assert counts["core.idempotency_record"] == counts["core.inbox"] == 1


@pytest.mark.parametrize("unknown", [False, True])
def test_two_workers_racing_for_the_same_jobs_send_each_message_once(pg, member_a, unknown):  # noqa: F811
    first = _instance(pg)
    _queue_batch(first, member_a)
    channel = first.channel_send
    if unknown:
        for key in KEYS:
            channel.queue(key, SendOutcome("timeout"))
        assert first.dispatch_worker(environment="test").run_once("initial", TENANT).unknown == 3
        for key in KEYS:
            channel.seed_accepted(key, f"original-{key}")
        first.clock.advance(31)
        channel.looked_up.clear()
    second = _instance(pg, first)
    results = _together(*(lambda worker=host.dispatch_worker(environment="test"), name=name: worker.run_once(name, TENANT)
                          for name, host in (("one", first), ("two", second))))
    assert sum(result.leased for result in results) == sum(result.accepted for result in results) == 3
    assert sorted(channel.sent) == sorted(KEYS)
    assert sorted(channel.looked_up) == (sorted(KEYS) if unknown else [])
    messages = _read(second, "staff_list").deliveries.values()
    assert sorted(m.provider_idempotency_key for m in messages) == sorted(KEYS)
    assert {m.status for m in messages} == {"accepted"}
    prefix = "original" if unknown else "synthetic"
    assert {m.provider_message_ref for m in messages} == {f"{prefix}-{key}" for key in KEYS}


# ---- one lost lease does not stop the batch ----------------------------


def _after_lease(monkeypatch, owner, method, action):
    """Runs ``action`` between leasing the batch and handling its first item."""
    lease = getattr(owner, method)

    def leased(*args, **kwargs):
        batch = lease(*args, **kwargs)
        action(batch)
        return batch

    monkeypatch.setattr(owner, method, leased)


def _take_over(pg, host, table, target, lease):  # noqa: F811
    """After the lease time, a rival leases ``target`` and nothing else."""
    key, due = {"delivery.dispatch_job": ("id", "next_attempt_at"), "core.outbox": ("event_id", "available_at")}[table]
    host.clock.advance(31)
    pg.db.execute(f"UPDATE {table} SET {due}=%s WHERE {key}<>%s", (host.clock() + timedelta(days=1), target))
    taken = lease()
    pg.db.execute(f"UPDATE {table} SET {due}=NULL WHERE {key}<>%s", (target,))
    return taken


@pytest.mark.parametrize("finished", [False, True])
@pytest.mark.parametrize("rival_name", ["rival", "slow"])  # a restarted worker may keep its name
def test_job_taken_over_before_processing_does_not_stop_the_batch(pg, member_a, monkeypatch, rival_name, finished):  # noqa: F811
    host = _instance(pg)
    _queue_batch(host, member_a)
    rival, worker, batch = _instance(pg, host), host.dispatch_worker(environment="test"), []
    rival_service = rival.service(environment="test")

    def take_over(leased):
        batch.extend(leased)
        taken, = _take_over(pg, host, "delivery.dispatch_job", batch[0].id, lambda: rival_service.lease_jobs(rival_name, TENANT))
        if finished:
            assert rival_service.process_job(rival_name, TENANT, taken.id).result == "accepted"

    _after_lease(monkeypatch, worker.service, "lease_jobs", take_over)
    result = worker.run_once("slow", TENANT)
    assert (result.leased, result.accepted, result.lease_lost) == (3, 2, 1)
    jobs = _read(host, "staff_list").jobs
    assert [jobs[TENANT, job.id].status for job in batch[1:]] == ["sent", "sent"]
    if not finished:
        lost = jobs[TENANT, batch[0].id]
        assert (lost.status, lost.lease_owner, lost.lease_until) == ("leased", rival_name, host.clock() + timedelta(seconds=30))
        assert _message_key(host, lost) not in host.channel_send.sent
        assert rival_service.process_job(rival_name, TENANT, lost.id).result == "accepted"
    assert sorted(host.channel_send.sent) == sorted(KEYS)
    assert _counts(pg)["delivery.message"] == _counts(pg)["delivery.attempt"] == 3


def test_job_taken_over_during_the_send_keeps_the_new_holders_result(pg, member_a):  # noqa: F811
    host = _instance(pg)
    _queue_batch(host, member_a)
    rival_service, finished = _instance(pg, host).service(environment="test"), []

    def finish_first(key):
        if not finished:
            target = next(j.id for j in _read(host, "staff_list").jobs.values() if _message_key(host, j) == key)
            taken, = _take_over(pg, host, "delivery.dispatch_job", target, lambda: rival_service.lease_jobs("rival", TENANT))
            finished.append(taken)
            assert rival_service.process_job("rival", TENANT, taken.id).result == "accepted"
            finished.append(_read(host, "staff_list"))

    host.channel_send.on_send = finish_first
    result = host.dispatch_worker(environment="test").run_once("slow", TENANT)
    job, winner = finished
    after = _read(host, "staff_list")
    assert (result.accepted, result.lease_lost) == (2, 1)
    assert after.jobs[TENANT, job.id] == winner.jobs[TENANT, job.id]
    assert after.deliveries[TENANT, job.message_id] == winner.deliveries[TENANT, job.message_id]
    # The new holder looked the original up; nobody sent it a second time.
    assert host.channel_send.looked_up == [_message_key(host, job)] == host.channel_send.sent[:1]
    assert sorted(host.channel_send.sent) == sorted(KEYS) and len(after.attempts) == 3


def test_jobs_cancelled_after_leasing_are_skipped_without_sending(pg, member_a, monkeypatch):  # noqa: F811
    host = _instance(pg)
    _queue_batch(host, member_a)
    worker, consumer = host.dispatch_worker(environment="test"), host.consumer(tenant_id=TENANT, environment="test")
    withdrawn = _envelope("publication.withdrawn", "publication", PUBLICATION_X, {
        "publication_id": PUBLICATION_X, "withdrawal_record_id": str(uuid4()), "effective_at": wire_time(NOW),
        "notify_recipients": True,
    }, sequence_no=2, event_id=str(uuid4()))
    _after_lease(monkeypatch, worker.service, "lease_jobs", lambda _: consumer.consume(withdrawn))
    result = worker.run_once("worker", TENANT)
    assert (result.leased, result.accepted, result.lease_lost, host.channel_send.sent) == (3, 0, 3, [])
    assert {job.status for job in _read(host, "staff_list").jobs.values()} == {"cancelled"}


def test_slow_first_send_does_not_expire_the_rest_of_the_batch(pg, member_a):  # noqa: F811
    host = _instance(pg)
    _queue_batch(host, member_a)
    host.channel_send.on_send = lambda _: host.clock.advance(31)
    result = host.dispatch_worker(environment="test").run_once("slow", TENANT)
    assert (result.leased, result.accepted, result.lease_lost) == (3, 3, 0)
    assert sorted(host.channel_send.sent) == sorted(KEYS) and not host.channel_send.looked_up


def _outbox_pair(pg, host, monkeypatch, bus):  # noqa: F811
    monkeypatch.setattr(tasks, "utc_now", host.clock)
    outbox, rival = OutboxPublisher(host.repository, bus), OutboxPublisher(_instance(pg, host).repository, bus)

    def take_over(event_id, name="rival"):
        _take_over(pg, host, "core.outbox", event_id, lambda: rival._lease(name, 50, tenant_id=TENANT))
        return _read(host, "outbox").outbox[TENANT, event_id]

    return outbox, take_over


@pytest.mark.parametrize("rival_name", ["rival", "slow"])
def test_event_taken_over_before_publishing_is_left_to_its_new_holder(pg, member_a, monkeypatch, rival_name):  # noqa: F811
    host, bus, held = _instance(pg), LocalEventBus(), []
    _queue_batch(host, member_a)
    outbox, take_over = _outbox_pair(pg, host, monkeypatch, bus)
    first = min(_read(host, "outbox").outbox)[1]
    # Only the first event of the batch is older, so it is handled first.
    pg.db.execute("ALTER TABLE core.outbox DISABLE TRIGGER USER")
    pg.db.execute("UPDATE core.outbox SET emitted_at=emitted_at-interval '1 hour' WHERE event_id=%s", (first,))
    pg.db.execute("ALTER TABLE core.outbox ENABLE TRIGGER USER")
    _after_lease(monkeypatch, outbox, "_lease", lambda _: held.append(take_over(first, rival_name)))
    result = outbox.run_once("slow", tenant_id=TENANT)
    rows = _read(host, "outbox").outbox
    assert first not in bus.envelopes and rows[TENANT, first] == held[0]
    assert sorted(event.status for event in rows.values()) == ["leased", "published", "published"]
    assert (result.processed, result.retried, result.dead_lettered, result.lease_lost) == (2, 0, 0, 1)

    host.clock.advance(31)
    restarted = OutboxPublisher(_instance(pg, host).repository, bus)
    assert restarted.run_once("restarted", tenant_id=TENANT).processed == 1
    assert set(bus.envelopes) == {event_id for _, event_id in rows}


@pytest.mark.parametrize("rival_name", ["rival", "slow"])
@pytest.mark.parametrize("mode", [None, "timeout", "unknown"])
def test_event_taken_over_while_publishing_keeps_the_new_holders_lease(pg, member_a, monkeypatch, mode, rival_name):  # noqa: F811
    """No status, attempt, error code or backoff of the old holder lands on the new lease."""
    host, bus, held = _instance(pg), LocalEventBus(), []
    _queue_batch(host, member_a)
    outbox, take_over = _outbox_pair(pg, host, monkeypatch, bus)
    bus.failure_mode, publish = mode, bus.publish

    def lose_first(envelope):
        if not held:
            held.append(take_over(envelope["event_id"], rival_name))
        return publish(envelope)

    monkeypatch.setattr(bus, "publish", lose_first)
    result = outbox.run_once("slow", tenant_id=TENANT)
    rows = _read(host, "outbox").outbox
    assert rows[TENANT, held[0].event_id] == held[0] and held[0].lease_owner == rival_name
    others = [event for event in rows.values() if event.event_id != held[0].event_id]
    assert [(e.status, e.attempt_count) for e in others] == [("retry", 1) if mode else ("published", 0)] * 2
    assert (result.processed, result.retried, result.lease_lost) == ((0, 2, 1) if mode else (2, 0, 1))


def test_every_event_is_published_under_a_full_lease(pg, member_a, monkeypatch):  # noqa: F811
    host, bus = _instance(pg), LocalEventBus()
    _queue_batch(host, member_a)
    outbox, _ = _outbox_pair(pg, host, monkeypatch, bus)
    publish = bus.publish

    def slow(envelope):
        event = _read(host, "outbox").outbox[TENANT, envelope["event_id"]]
        assert (event.lease_owner, event.lease_until) == ("slow", host.clock() + timedelta(seconds=30))
        host.clock.advance(31)
        return publish(envelope)

    monkeypatch.setattr(bus, "publish", slow)
    result = outbox.run_once("slow", tenant_id=TENANT)
    assert (result.processed, result.lease_lost) == (3, 0)


# ---- everything else still stops the batch -----------------------------


def test_storage_failure_during_a_batch_is_not_a_lost_lease(pg, member_a, monkeypatch):  # noqa: F811
    host = _instance(pg)
    _queue_batch(host, member_a)
    monkeypatch.setattr(tasks, "utc_now", host.clock)
    for table, owner, method, run in (
        ("delivery.dispatch_job", *(lambda w: (w.service, "lease_jobs", lambda: w.run_once("worker", TENANT)))(
            host.dispatch_worker(environment="test"))),
        ("core.outbox", *(lambda o: (o, "_lease", lambda: o.run_once("worker", tenant_id=TENANT)))(
            OutboxPublisher(host.repository, LocalEventBus()))),
    ):
        role = "longhao_m09" if table.startswith("delivery") else "longhao_tenant_access"
        with monkeypatch.context() as patched:
            _after_lease(patched, owner, method, lambda _: pg.db.execute(f"REVOKE UPDATE ON {table} FROM {role}"))
            with pytest.raises(DependencyUnavailableError):
                run()
        pg.db.execute(f"GRANT UPDATE ON {table} TO {role}")
        host.clock.advance(31)
        result = run()
        assert getattr(result, "accepted", None) == 3 or getattr(result, "processed", None) == 6


@pytest.mark.parametrize("error", [
    ConflictError("provider reference changed", code="receipt_reference_mismatch"), ConflictError("other"),
    DependencyUnavailableError("down", code="persistence_unavailable"), KeyError("bug"), RuntimeError("worker_lease_lost"),
])
def test_other_errors_still_stop_the_batch(m09, monkeypatch, error):
    """In memory: only the exact lease conflict is isolated, not its type or its text."""
    set_entitlement(m09)
    seed_publication(m09)
    dispatch(m09)

    def fail(*_, **__):
        raise error

    with monkeypatch.context() as patched:
        patched.setattr(m09["service"], "process_job", fail)
        with pytest.raises(type(error)) as caught:
            DispatchWorker(m09["service"]).run_once("worker", TENANT)
        assert caught.value is error
    bus = LocalEventBus()
    monkeypatch.setattr(bus, "publish", fail)
    with pytest.raises(type(error)) as caught:
        OutboxPublisher(m09["repository"], bus).run_once("worker", tenant_id=TENANT)
    assert caught.value is error
