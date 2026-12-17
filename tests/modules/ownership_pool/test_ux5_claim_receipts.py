"""UX5-ATTRIBUTION-DEV-3. Real M11 commands, synthetic people and clocks."""
from datetime import timedelta
from hashlib import sha256
import json
from uuid import uuid4

import pytest

from conftest import NOW, SALES_A, TENANT, seed_customer_with_contract, seed_policy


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


def send(service, actor, entry, raw=RAW, **overrides):
    args = dict(expected_version=entry.version, idempotency_key=KEY, raw_body=raw)
    return service.claim_pool_customer(actor, entry.id, json.loads(raw), **{**args, **overrides})


def lookup(service, actor, entry, **overrides):
    args = dict(
        pool_entry_id=entry.id, customer_id=entry.customer_id, idempotency_key=KEY,
        expected_version=entry.version, raw_body_sha256=sha256(RAW).hexdigest(),
    )
    return service.lookup_claim_receipt(actor, **{**args, **overrides}).data


def test_lost_response_recovers_original_without_post(m11, sales_a, entry, monkeypatch):
    service = m11["service"]
    snapshot = m11["repository"].snapshot
    before = snapshot()
    assert lookup(service, sales_a, entry) == {"kind": "unknown"}
    assert snapshot() == before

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
