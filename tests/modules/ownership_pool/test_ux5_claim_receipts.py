"""UX5-ATTRIBUTION-DEV-3. Real M11 commands, synthetic people and clocks."""
from datetime import timedelta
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
