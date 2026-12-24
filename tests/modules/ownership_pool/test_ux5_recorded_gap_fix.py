"""G25 (UC-12-F-E04): a lapse entry cannot be claimed while a paid service is in force.

The recorded gap, its reproduction before the fix and the remaining gaps are in
ux5-recorded-gap-fix.md. Everything is synthetic and seven days is not an approved value.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from longhao_platform.synthetic_seed import iso
from tests.modules.ownership_pool.test_ux5_attribution_subflow_behavior import (
    ASSIGNED, ENTERED, SUPERVISOR, desk,  # noqa: F401 - desk is a fixture
)

EVALUATIONS = "/ownership/pool-evaluations"
UNAVAILABLE = 409, "pool_entry_not_available"


def lapsed(desk):
    """A customer released by a formal evaluation under the approved policy."""
    desk.policy()
    customer, now = desk.customer(), datetime.now(timezone.utc)
    desk.contract_event(customer, now - timedelta(days=40), now - timedelta(days=10))
    desk.assign(customer, "sales")
    at = datetime.now(timezone.utc)
    result = desk.done("M11", "ownership-service", EVALUATIONS, desk.evaluation(customer, at, dry_run=False),
                       events=[ASSIGNED, ASSIGNED, ENTERED])
    assert (result.body["rule_status"], result.body["eligible_count"]) == ("approved", 1)
    entry, path, etag = desk.available(customer)
    assert entry["entry_reason"] == "paid_service_lapse"
    return customer, entry, path, etag


def resume(desk, customer):
    now = datetime.now(timezone.utc)
    desk.contract_event(customer, now, now + timedelta(days=365))


def ownership(desk, customer):
    """Stored intervals and contract facts, including the company-owned intervals."""
    state = desk.state("M11")
    return ([row for row in state.assignments.values() if row.customer_id == customer],
            [row for row in state.contracts.values() if row.customer_id == customer])


def owners(desk, customer):
    """Every interval still open for the customer: exactly one at any time."""
    return [row.owner_actor_id for row in ownership(desk, customer)[0] if row.valid_until is None]


def attempts(desk, entry):
    """Audited results of the claim command."""
    return [(row.result, row.reason_code) for row in desk.state("M11").audit_events
            if row.action == "m11.claim_pool_customer" and row.aggregate_id in (None, entry["id"])]


def test_a_resumed_service_refuses_the_outdated_claim(desk):
    customer, entry, path, etag = lapsed(desk)
    resume(desk, customer)
    kept = ownership(desk, customer)
    desk.refused("sales-2", path, desk.pool_claim("sales-2"), etag, *UNAVAILABLE)

    assert ownership(desk, customer) == kept and owners(desk, customer) == [None]
    assert attempts(desk, entry) == [("rejected", "pool_entry_not_available")]
    released, = desk.history(customer)
    assert (released["salesperson_id"], released["state"]) == (desk.actor("sales"), "released")
    # The list tells the same story, at the version the claim was refused with.
    shown, = desk.entries(customer)
    assert (shown["id"], shown["version"], shown["state"], shown["allowed_actions"]) == (entry["id"], entry["version"], "suppressed", [])
