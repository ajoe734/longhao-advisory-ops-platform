"""UX5-ATTRIBUTION-DEV-3. Real M11 commands, synthetic people and clocks."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import timedelta
from hashlib import sha256
import json
from threading import Barrier, Event
from uuid import uuid4

import pytest

from conftest import HR_EVIDENCE, NOW, OTHER_TENANT, SALES_A, TENANT, seed_customer_with_contract, seed_policy
from modules.commissions.ports import FakeRevenueBasis
from modules.commissions.repository import InMemoryRepository as CommissionRepository
from modules.crm.ports import FakeEvidencePort
from modules.crm.repository import InMemoryRepository as CrmRepository
from modules.crm.service import CrmService
from modules.ownership_pool.domain import (
    ConflictError, ForbiddenError, StaleVersionError, UnauthorizedError, ValidationError, wire_time,
)
from workers.tasks.commissions.consumer import CommissionEventConsumer
from workers.tasks.crm.consumer import M10EventConsumer


KEY = "claim_pool_customer:50000000-0000-0000-0000-000000000001"
RECEIPT = (TENANT, SALES_A, "claim_pool_customer", KEY)
RAW = (
    f'{{"salesperson_id":"{SALES_A}","first_contact_due_at":"2027-01-02T10:30:00+08:00",'
    '"reason_code":"pool_claim"}'
).encode()


@pytest.fixture
def entry(m11, supervisor):
    seed_policy(m11["service"], supervisor)
    seed_customer_with_contract(
        m11["consumer"], str(uuid4()), str(uuid4()), starts_at=NOW, ends_at=NOW + timedelta(days=365),
    )
    m11["clock"].advance(minutes=1)
    row, = m11["repository"].snapshot().pool_entries.values()
    return row


def counts(state):
    return len(state.assignments), len(state.idempotency), len(state.audit_events), len(state.outbox)


@pytest.fixture
def downstream(m11, entry):
    """Deliver new M11 assignment events to both real in-process consumers."""
    crm = CrmRepository()
    commissions = CommissionRepository()
    consumers = (
        M10EventConsumer(crm, CrmService(crm, FakeEvidencePort(), clock=m11["clock"])),
        CommissionEventConsumer(commissions, FakeRevenueBasis()),
    )
    delivered = set(m11["repository"].snapshot().outbox)

    def check(expected_claims):
        for key, event in m11["repository"].snapshot().outbox.items():
            if key in delivered:
                continue
            assert event.event_type == "ownership.assignment_changed"
            for consumer in consumers:
                assert consumer.consume(event.envelope()).status == "applied"
            delivered.add(key)
        m10, m12 = crm.snapshot(), commissions.snapshot()
        assert len(m10.inbox) == len(m12.inbox) == expected_claims
        assert not m10.conversions
        assert not (m12.entries or m12.runs or m12.payout_lines or m12.adjustments)

    check(0)
    return check


def test_post_miss_executes_and_replay_cannot_supply_missing_bytes(m11, sales_a, entry):
    service = m11["service"]
    snapshot = m11["repository"].snapshot
    before = snapshot()
    assert RECEIPT not in before.idempotency

    # Existing controller passes only parsed JSON. Drop the response after commit.
    service.claim_pool_customer(
        sales_a, entry.id, json.loads(RAW), expected_version=entry.version, idempotency_key=KEY,
    )
    committed = snapshot()
    assert counts(committed) == tuple(n + 1 for n in counts(before))
    receipt = committed.idempotency[RECEIPT]
    assert receipt.response_status == 201

    # Same canonical payload, different bytes AND version still replays the POST.
    other = json.dumps(json.loads(RAW), sort_keys=True).encode()
    assert other != RAW
    replay = service.claim_pool_customer(
        sales_a, entry.id, json.loads(other), expected_version=99, idempotency_key=KEY,
    )
    assert replay.idempotency_replayed and replay.data == receipt.response_value
    assert snapshot() == committed
    assert receipt.claim_evidence.expected_version == entry.version
    assert receipt.claim_evidence.raw_body is None
    assert send(service, sales_a, entry).idempotency_replayed
    assert lookup(service, sales_a, entry) == {"kind": "unknown"}
    assert snapshot() == committed


def send(service, actor, entry, raw=RAW, **overrides):
    args = dict(expected_version=entry.version, idempotency_key=KEY, raw_body=raw)
    return service.claim_pool_customer(actor, entry.id, json.loads(raw), **{**args, **overrides})


def lookup(service, actor, entry, **overrides):
    args = dict(
        pool_entry_id=entry.id, customer_id=entry.customer_id, idempotency_key=KEY,
        expected_version=entry.version, raw_body_sha256=sha256(RAW).hexdigest(),
    )
    return service.lookup_claim_receipt(actor, **{**args, **overrides}).data


def test_lost_response_recovers_original_without_post(m11, sales_a, entry, monkeypatch, downstream):
    service = m11["service"]
    snapshot = m11["repository"].snapshot
    before = snapshot()
    assert lookup(service, sales_a, entry) == {"kind": "unknown"}
    assert snapshot() == before
    downstream(0)

    with pytest.raises(ConnectionError):
        send(service, sales_a, entry)
        raise ConnectionError("response lost after commit")
    committed = snapshot()
    assert counts(committed) == tuple(n + 1 for n in counts(before))
    receipt = committed.idempotency[RECEIPT]
    assert receipt.claim_evidence.raw_body == RAW
    assert committed.pool_entries[TENANT, entry.id].version == entry.version + 1
    assert receipt.response_value["commission_entitlement_granted"] is False
    assert committed.audit_events[-1].action == "m11.claim_pool_customer"
    event, = [v for k, v in committed.outbox.items() if k not in before.outbox]
    assert event.event_type == "ownership.assignment_changed"
    assert event.aggregate_id == receipt.response_value["id"]
    downstream(1)

    monkeypatch.setattr(service, "claim_pool_customer", lambda *a, **kw: pytest.fail("POST during lookup"))
    result = lookup(service, sales_a, entry)
    assert result == {
        "kind": "accepted", "status": 201, "assignment": receipt.response_value,
        "command": {
            "operation": "claim_pool_customer", "key": KEY, "actor_id": SALES_A, "tenant_id": TENANT,
            "customer_id": entry.customer_id, "pool_entry_id": entry.id, "version": entry.version,
            "ifMatch": f'"{entry.version}"', "dueAt": "2027-01-02T10:30:00+08:00", "body": RAW.decode(),
        },
    }
    result["assignment"].clear()
    assert lookup(service, sales_a, entry)["assignment"] == receipt.response_value
    assert snapshot() == committed
    downstream(1)


def test_commit_version_is_not_assignment_version_or_post_replay_version(m11, entry, sales_a):
    repo = m11["repository"]
    service = m11["service"]
    # A versioned pool row need not have the version of a newly created assignment.
    state = repo.snapshot()
    entry = state.pool_entries[TENANT, entry.id]
    entry.version = 7
    repo.replace_for_test(state)
    pretty = json.dumps(json.loads(RAW), indent=2, sort_keys=True).encode() + b"\n"
    first = send(service, sales_a, entry, pretty)
    assert first.etag == '"1"'
    before = repo.snapshot()
    assert send(service, sales_a, entry, expected_version=99).idempotency_replayed
    digest = sha256(pretty).hexdigest()
    original = lookup(service, sales_a, entry, raw_body_sha256=digest)
    assert original["command"]["version"] == 7
    assert original["command"]["ifMatch"] == '"7"'
    assert original["command"]["body"].encode() == pretty
    assert lookup(service, sales_a, entry) == {"kind": "unknown"}
    assert lookup(service, sales_a, entry, raw_body_sha256=digest, expected_version=1) == {"kind": "unknown"}
    assert repo.snapshot() == before

    with pytest.raises(ConflictError) as exc:
        send(service, sales_a, entry, RAW.replace(b"10:30", b"11:30"))
    assert exc.value.code == "idempotency_conflict"
    assert_only_rejection(before, repo.snapshot())


def assert_only_rejection(before, after):
    rejected = after.audit_events.pop()
    assert rejected.action == "m11.claim_pool_customer" and rejected.result == "rejected"
    assert after == before


@pytest.mark.parametrize("bad_bytes", [
    b"", b"\xff", b"[]", RAW.replace(b"10:30", b"11:30"),
    RAW.replace(b'{"salesperson_id"', b'{"reason_code":"wrong","salesperson_id"'),
    RAW.decode(),
])
def test_wrong_or_ambiguous_receive_bytes_rejected(m11, entry, sales_a, bad_bytes, downstream):
    service = m11["service"]
    snapshot = m11["repository"].snapshot
    before = snapshot()
    with pytest.raises(ValidationError):
        send(service, sales_a, entry, raw_body=bad_bytes)
    assert_only_rejection(before, snapshot())
    rejected = snapshot()
    assert lookup(service, sales_a, entry) == {"kind": "unknown"}
    assert snapshot() == rejected
    downstream(0)


def test_legacy_receipt_remains_unconfirmed_even_after_replay(m11, entry, sales_a):
    repo = m11["repository"]
    service = m11["service"]
    first = send(service, sales_a, entry)
    legacy = repo.snapshot()
    legacy.idempotency[RECEIPT].claim_evidence = None
    repo.replace_for_test(legacy)
    replay = send(service, sales_a, entry)
    assert replay.idempotency_replayed and replay.data == first.data
    assert lookup(service, sales_a, entry) == {"kind": "unknown"}
    assert repo.snapshot() == legacy


def test_missing_mismatched_or_other_principal_never_dispatches(m11, sales_a, sales_b, entry, monkeypatch):
    service = m11["service"]
    repo = m11["repository"]

    def no_write(*args, **kwargs):
        pytest.fail("receipt lookup attempted a command or write transaction")

    def check_misses():
        before = repo.snapshot()
        with monkeypatch.context() as guard:
            guard.setattr(service, "claim_pool_customer", no_write)
            guard.setattr(service, "_run_command", no_write)
            guard.setattr(repo, "atomic", no_write)
            for changes in (
                {"pool_entry_id": str(uuid4())}, {"customer_id": str(uuid4())},
                {"idempotency_key": KEY + "-other"}, {"expected_version": 2}, {"expected_version": True},
                {"raw_body_sha256": sha256(RAW + b" ").hexdigest()},
                {"raw_body_sha256": sha256(RAW.replace(b"10:30", b"10:31")).hexdigest()},
            ):
                assert lookup(service, sales_a, entry, **changes) == {"kind": "unknown"}
            for actor in (sales_b, replace(sales_a, tenant_id=OTHER_TENANT)):
                assert lookup(service, actor, entry) == {"kind": "unknown"}
            with pytest.raises(UnauthorizedError):
                lookup(service, None, entry)
            for actor in (replace(sales_a, roles=frozenset()), replace(sales_a, principal_type="service")):
                with pytest.raises(ForbiddenError):
                    lookup(service, actor, entry)
        assert repo.snapshot() == before

    check_misses()
    send(service, sales_a, entry)
    check_misses()


def test_object_access_rechecked_on_restriction_and_reassignment(m11, entry, sales_a, sales_b, supervisor):
    service = m11["service"]
    snapshot = m11["repository"].snapshot
    dual_role = replace(sales_a, roles=sales_a.roles | {"sales_supervisor"})
    first = send(service, dual_role, entry)
    assert "release_maintenance_owner" in first.data["allowed_actions"]
    before = snapshot()
    m11["restriction"].restrict(TENANT, entry.customer_id)
    assert lookup(service, sales_a, entry) == {"kind": "unknown"}
    m11["restriction"].clear(TENANT, entry.customer_id)
    assert lookup(service, sales_a, entry)["assignment"]["allowed_actions"] == []
    assert snapshot() == before

    for new_owner in (sales_b, sales_a):
        m11["clock"].advance(minutes=1)
        service.assign_maintenance_owner(
            supervisor, entry.customer_id,
            {"salesperson_id": new_owner.actor_id, "effective_from": wire_time(m11["clock"]()),
             "reason_code": "handoff"},
            expected_version=1, idempotency_key=f"reassign:{new_owner.actor_id}",
        )
        changed = snapshot()
        assert lookup(service, sales_a, entry) == {"kind": "unknown"}
        assert lookup(service, sales_b, entry) == {"kind": "unknown"}
        assert snapshot() == changed


def test_departed_claimant_loses_read_even_with_old_sales_context(m11, entry, sales_a, hr_operator):
    service = m11["service"]
    send(service, sales_a, entry)
    m11["clock"].advance(minutes=1)
    service.record_employee_departure(
        hr_operator, {"employee_id": SALES_A, "effective_at": wire_time(m11["clock"]()),
                      "hr_evidence_asset_id": HR_EVIDENCE, "reason_code": "resignation"},
        idempotency_key="departure:ux5",
    )
    before = m11["repository"].snapshot()
    with pytest.raises(ForbiddenError) as exc:
        lookup(service, sales_a, entry)
    assert exc.value.code == "actor_departed"
    assert m11["repository"].snapshot() == before


@pytest.mark.parametrize("same_actor", [True, False])
def test_racing_claims_confirm_only_original_actor_and_bytes(
    m11, entry, sales_a, sales_b, same_actor, downstream,
):
    service = m11["service"]
    snapshot = m11["repository"].snapshot
    before = snapshot()
    start = Barrier(2)
    other = sales_a if same_actor else sales_b
    inputs = [(sales_a, RAW), (other, RAW.replace(SALES_A.encode(), other.actor_id.encode()) + b"\n")]

    def compete(pair):
        start.wait(timeout=5)
        try:
            return send(service, pair[0], entry, pair[1])
        except StaleVersionError as error:
            return error

    with ThreadPoolExecutor(max_workers=2) as pool:
        replies = list(pool.map(compete, inputs))
    winner, = [i for i, r in enumerate(replies) if r.status == 201 and not r.idempotency_replayed]
    loser = replies[1 - winner]
    if same_actor:
        assert loser.idempotency_replayed and loser.data == replies[winner].data
    else:
        assert loser.status == 412
    committed = snapshot()
    assignments, receipts, audits, events = counts(before)
    assert counts(committed) == (assignments + 1, receipts + 1, audits + (1 if same_actor else 2), events + 1)
    active, = [a for a in committed.assignments.values() if a.valid_until is None]
    assert active.id == replies[winner].data["id"]
    downstream(1)
    for i, (actor, raw) in enumerate(inputs):
        result = lookup(service, actor, entry, raw_body_sha256=sha256(raw).hexdigest())
        if i == winner:
            assert result["command"]["body"].encode() == raw
            assert result["assignment"]["id"] == active.id
        else:
            assert result == {"kind": "unknown"}
    assert snapshot() == committed
    downstream(1)


@pytest.mark.parametrize("abort", [False, True])
def test_concurrent_read_observes_only_commit_or_complete_rollback(
    m11, entry, sales_a, downstream, monkeypatch, abort,
):
    service = m11["service"]
    repo = m11["repository"]
    before = repo.snapshot()
    atomic, read = repo.atomic, repo.read
    staged, reading = Event(), Event()

    def at_commit(callback):
        def pause(working):
            result = callback(working)
            assert counts(working) == tuple(n + 1 for n in counts(before))
            assert working.idempotency[RECEIPT].claim_evidence.raw_body == RAW
            staged.set()
            assert reading.wait(timeout=5)
            if abort:
                raise OSError("synthetic commit failure")
            return result

        return atomic(pause)

    def observe_read(callback):
        reading.set()
        return read(callback)

    # Rendezvous inside the real copy-on-write transaction, before publication.
    with monkeypatch.context() as hooks, ThreadPoolExecutor(max_workers=2) as pool:
        hooks.setattr(repo, "atomic", at_commit)
        hooks.setattr(repo, "read", observe_read)
        writer = pool.submit(send, service, sales_a, entry)
        assert staged.wait(timeout=5)
        reader = pool.submit(lookup, service, sales_a, entry)
        if abort:
            with pytest.raises(OSError, match="synthetic commit failure"):
                writer.result(timeout=5)
            assert reader.result(timeout=5) == {"kind": "unknown"}
        else:
            assert reader.result(timeout=5)["assignment"] == writer.result(timeout=5).data

    if abort:
        assert repo.snapshot() == before
        downstream(0)
        # Only a separate explicit command may now use the key.
        assert not send(service, sales_a, entry).idempotency_replayed
    committed = repo.snapshot()
    assert counts(committed) == tuple(n + 1 for n in counts(before))
    downstream(1)
    assert lookup(service, sales_a, entry)["kind"] == "accepted"
    assert repo.snapshot() == committed
    downstream(1)


def test_lookup_honors_the_commands_uuid_normalization_without_rewriting_bytes(m11, entry, sales_a):
    actor = replace(sales_a, actor_id="aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee")
    raw = RAW.replace(SALES_A.encode(), actor.actor_id.upper().encode())
    service = m11["service"]
    first = send(service, actor, entry, raw)
    result = lookup(service, actor, entry, raw_body_sha256=sha256(raw).hexdigest())
    assert result["kind"] == "accepted"
    assert result["command"]["actor_id"] == actor.actor_id
    assert result["command"]["body"].encode() == raw
    assert result["assignment"] == first.data


@pytest.mark.parametrize("field", ["actor", "operation", "object", "fingerprint", "result", "incomplete"])
def test_inconsistent_or_incomplete_receipt_cannot_confirm(m11, sales_a, sales_b, entry, field):
    service = m11["service"]
    repo = m11["repository"]
    send(service, sales_a, entry)
    state = repo.snapshot()
    receipt = state.idempotency[RECEIPT]
    if field == "actor":
        receipt.actor_id = sales_b.actor_id
    elif field == "operation":
        receipt.operation = "assign_maintenance_owner"
    elif field == "object":
        receipt.claim_evidence = replace(receipt.claim_evidence, pool_entry_id=str(uuid4()))
    elif field == "fingerprint":
        receipt.request_sha256 = "0" * 64
    elif field == "result":
        receipt.response_value["salesperson_id"] = sales_b.actor_id
    elif field == "incomplete":
        receipt.completed_at = None
    repo.replace_for_test(state)
    assert lookup(service, sales_a, entry) == {"kind": "unknown"}
    assert repo.snapshot() == state
