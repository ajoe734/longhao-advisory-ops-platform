"""G25 (UC-12-F-E04): a lapse entry cannot be claimed while a paid service is in force.

The recorded gap, its reproduction before the fix and the remaining gaps are in
ux5-recorded-gap-fix.md. Everything is synthetic and seven days is not an approved value.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from threading import Barrier
from uuid import uuid4

import pytest

from longhao_platform.synthetic_seed import iso
from modules.ownership_pool.domain import ConflictError, DomainError, wire_time
from tests.modules.ownership_pool.conftest import (
    NOW, OTHER_TENANT, SALES_A, SALES_B, TENANT, contract_effective_envelope, contract_service_ended_envelope,
    contract_terminated_envelope, current_version, seed_customer_with_contract, seed_policy,
)
from tests.modules.ownership_pool.test_ux5_attribution_subflow_behavior import (
    ASSIGNED, ENTERED, SALES, SUPERVISOR, desk,  # noqa: F401 - desk is a fixture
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


def attempts(desk):
    """Every audited result of the claim command, in order."""
    return [(row.result, row.reason_code) for row in desk.state("M11").audit_events if row.action == "m11.claim_pool_customer"]


def listed(desk, customer, entry):
    return next(row for row in desk.entries(customer) if row["id"] == entry["id"])


def test_a_resumed_service_refuses_the_outdated_claim(desk):
    customer, entry, path, etag = lapsed(desk)
    resume(desk, customer)
    kept = ownership(desk, customer)
    desk.refused("sales-2", path, desk.pool_claim("sales-2"), etag, *UNAVAILABLE)

    assert ownership(desk, customer) == kept and owners(desk, customer) == [None]
    assert attempts(desk) == [("rejected", "pool_entry_not_available")]
    released, = desk.history(customer)
    assert (released["salesperson_id"], released["state"]) == (desk.actor("sales"), "released")
    # The list agrees with the refusal, at the version the claim was refused with.
    shown = listed(desk, customer, entry)
    assert (shown["version"], shown["state"], shown["allowed_actions"]) == (entry["version"], "suppressed", [])


def test_a_refused_command_can_be_resent_and_later_claims_once(desk):
    customer, entry, path, etag = lapsed(desk)
    resume(desk, customer)
    kept, key, body = desk.books(), str(uuid4()), desk.pool_claim("sales-2")
    for _ in range(2):  # A refusal keeps no receipt, so the original key is checked again.
        response = desk.send("sales-2", path, body, etag, key)
        assert (response.status_code, response.json().get("code")) == UNAVAILABLE
    desk.refused("marketing", path, body, etag, 403, "forbidden")
    desk.refused("sales", path, body, etag, 403, "claim_requires_self")
    desk.refused("sales-2", path, body, None, 428, "precondition_required")
    desk.refused("sales-2", path, body, '"9"', 412, "stale_version")
    assert desk.books() == kept and owners(desk, customer) == [None]

    # The new service also ends: the same entry is claimable again, by one person.
    later = datetime.now(timezone.utc) + timedelta(days=400)
    desk.m11._clock = lambda: later
    assert listed(desk, customer, entry)["allowed_actions"] == ["claim_pool_customer"]
    first = desk.send("sales-2", path, body, etag, key)
    assert (first.status_code, first.headers["Idempotency-Replayed"]) == (201, "false")
    desk.refused("sales", path, desk.pool_claim("sales"), etag, 412, "stale_version")
    assert owners(desk, customer) == [desk.actor("sales-2")]
    refusals = ["pool_entry_not_available"] * 2 + ["forbidden", "claim_requires_self", "stale_version"]
    assert attempts(desk) == [("rejected", code) for code in refusals] + [("succeeded", None), ("rejected", "stale_version")]


def test_a_service_after_the_claim_changes_neither_owner_nor_receipt(desk):
    customer, entry, path, etag = lapsed(desk)
    key, body = str(uuid4()), desk.pool_claim("sales-2")
    first = desk.send("sales-2", path, body, etag, key)
    assert first.status_code == 201
    resume(desk, customer)
    kept = desk.books()
    again = desk.send("sales-2", path, body, etag, key)
    assert (again.status_code, again.json(), again.headers["Idempotency-Replayed"]) == (201, first.json(), "true")
    assert desk.books() == kept and owners(desk, customer) == [desk.actor("sales-2")]
    shown = listed(desk, customer, entry)
    assert (shown["state"], shown["claimed_by"], shown["version"]) == ("claimed", desk.actor("sales-2"), 2)
    events = [row for row in desk.state("M11").outbox.values() if row.aggregate_id == first.json()["id"]]
    assert [row.event_type for row in events] == [ASSIGNED]


def test_a_supervisor_can_still_correct_the_owner_of_a_resumed_customer(desk):
    customer, _entry, path, etag = lapsed(desk)
    resume(desk, customer)
    contracts = ownership(desk, customer)[1]
    company = next(row for row in ownership(desk, customer)[0] if row.valid_until is None)
    desk.assign(customer, "sales", f'"{company.version}"', reason_code="service_resumed")
    assert owners(desk, customer) == [desk.actor("sales")] and ownership(desk, customer)[1] == contracts
    released, active = desk.history(customer)
    assert (released["state"], active["state"], active["reason_code"]) == ("released", "active", "service_resumed")
    desk.refused("sales-2", path, desk.pool_claim("sales-2"), etag, 412, "stale_version")
    desk.refused("sales-2", path, desk.pool_claim("sales-2"), '"2"', *UNAVAILABLE)


def test_two_claims_on_an_outdated_entry_both_fail(desk):
    customer, _entry, path, etag = lapsed(desk)
    resume(desk, customer)
    kept, barrier = desk.books(), Barrier(2)

    def attempt(actor):
        barrier.wait()
        return desk.send(actor, path, desk.pool_claim(actor), etag)

    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(attempt, SALES))
    assert [(row.status_code, row.json().get("code")) for row in results] == [UNAVAILABLE] * 2
    assert desk.books() == kept and attempts(desk) == [("rejected", "pool_entry_not_available")] * 2


def test_an_unapproved_policy_opens_nothing_to_claim(desk):
    desk.policy(approved=False)
    customer, now = desk.customer(), datetime.now(timezone.utc)
    desk.contract_event(customer, now - timedelta(days=40), now - timedelta(days=10))
    desk.assign(customer, "sales")
    kept, at = ownership(desk, customer), datetime.now(timezone.utc)
    simulated = desk.done("M11", "ownership-service", EVALUATIONS, desk.evaluation(customer, at, dry_run=True))
    assert (simulated.body["rule_status"], simulated.body["eligible_count"]) == ("proposed", 1)
    desk.refused("ownership-service", EVALUATIONS, desk.evaluation(customer, at, dry_run=False), None, 422, "policy_not_approved")
    assert ownership(desk, customer) == kept and owners(desk, customer) == [desk.actor("sales")]
    assert not [row for row in desk.entries(customer) if row["state"] == "available"]


@pytest.mark.parametrize("reason", ["unassigned_web", "employee_departure", "manual_release"])
def test_other_entry_reasons_stay_claimable_with_a_service_in_force(desk, reason):
    desk.policy()
    customer = desk.customer()
    resume(desk, customer)
    if reason != "unassigned_web":
        owner = desk.assign(customer, "sales")
    if reason == "employee_departure":
        desk.call("hr-operator", "POST", "/ownership/departures", {
            "employee_id": desk.actor("sales"), "effective_at": iso(datetime.now(timezone.utc)), "reason_code": "resignation",
            "hr_evidence_asset_id": desk.asset("合成離職證明").asset_id})
    if reason == "manual_release":
        desk.call(SUPERVISOR, "POST", f"/ownership/assignments/{owner.body['id']}/release", {"reason_code": "handoff"}, etag=owner.etag)
    entry, path, etag = desk.available(customer)
    assert (entry["entry_reason"], entry["allowed_actions"]) == (reason, ["claim_pool_customer"])
    desk.done("M11", "sales-2", path, desk.pool_claim("sales-2"), etag, events=[ASSIGNED])
    assert owners(desk, customer) == [desk.actor("sales-2")]


# ------------------------------------------------------------ the shared judgement, on the module's fixed clock
CUSTOMER, OTHER, MONTHLY, ANNUAL = (str(uuid4()) for _ in range(4))


def take(m11, actor, entry, key="claim-gap-fix-1"):
    return m11["service"].claim_pool_customer(actor, entry.id, {
        "salesperson_id": actor.actor_id, "first_contact_due_at": wire_time(NOW + timedelta(days=1)), "reason_code": "redevelopment",
    }, expected_version=entry.version, idempotency_key=key)


@pytest.fixture
def pooled(m11, supervisor, ownership_service):
    """The service entry point's own lapse entry; the monthly fee ended ten days ago."""
    service, version = m11["service"], seed_policy(m11["service"], supervisor)
    seed_customer_with_contract(m11["consumer"], CUSTOMER, MONTHLY, starts_at=NOW - timedelta(days=40), ends_at=NOW - timedelta(days=10))
    m11["clock"].advance(seconds=1)
    service.assign_maintenance_owner(supervisor, CUSTOMER, {
        "salesperson_id": SALES_A, "effective_from": wire_time(m11["clock"]()), "reason_code": "assignment",
    }, expected_version=current_version(m11, CUSTOMER), idempotency_key="assign-gap-fix-1")
    m11["clock"].advance(minutes=1)

    def evaluate(dry_run, key):
        service.evaluate_company_pool(ownership_service, {
            "as_of": wire_time(m11["clock"]()), "policy_version": version, "dry_run": dry_run, "customer_ids": [CUSTOMER],
        }, idempotency_key=key)
        return max(m11["repository"].snapshot().evaluations.values(), key=lambda row: row.created_at).evaluated[0]

    assert evaluate(False, "evaluate-gap-fix-1")["outcome"] == "eligible"
    entry, = (row for row in m11["repository"].snapshot().pool_entries.values() if row.entry_reason == "paid_service_lapse")
    m11["clock"].advance(minutes=1)
    return entry, evaluate


START = NOW + timedelta(minutes=1)
END = NOW + timedelta(days=30)


@pytest.mark.parametrize("events, at, active", [
    ([("effective", CUSTOMER)], END - timedelta(microseconds=1), True),
    ([("effective", CUSTOMER)], END, False),
    ([("effective", CUSTOMER), ("terminated", CUSTOMER)], NOW + timedelta(days=1), False),
    ([("effective", CUSTOMER), ("service_ended", CUSTOMER)], NOW + timedelta(days=1), False),
    ([("effective", OTHER)], NOW + timedelta(days=1), False),
    ([("other_tenant", CUSTOMER)], NOW + timedelta(days=1), False),
], ids=["before-end", "at-end", "terminated", "service-ended", "another-customer", "another-tenant"])
def test_the_evaluation_and_the_claim_agree_on_what_is_in_force(m11, pooled, sales_b, events, at, active):
    entry, evaluate = pooled
    for kind, customer in events:
        stopped = NOW + timedelta(hours=1)
        if kind == "terminated":
            envelope = contract_terminated_envelope(customer, ANNUAL, terminated_at=stopped)
        elif kind == "service_ended":
            envelope = contract_service_ended_envelope(customer, ANNUAL, str(uuid4()), ended_at=stopped)
        else:
            envelope = contract_effective_envelope(customer, ANNUAL, starts_at=START, ends_at=END)
            envelope["tenant_id"] = OTHER_TENANT if kind == "other_tenant" else TENANT
        assert m11["consumer"].consume(envelope).status == "applied"
    m11["clock"].value = at
    assert evaluate(True, "evaluate-gap-fix-2")["all_paid_services_lapsed"] is not active
    shown = next(row for row in m11["service"].list_company_pool(sales_b).data["items"] if row["id"] == entry.id)
    assert shown["state"] == ("suppressed" if active else "available")
    if active:
        with pytest.raises(ConflictError) as refused:
            take(m11, sales_b, entry)
        assert refused.value.code == "pool_entry_not_available"
    else:
        assert take(m11, sales_b, entry).data["salesperson_id"] == SALES_B


def test_a_claim_racing_the_new_service_leaves_one_owner(m11, pooled, sales_a, sales_b):
    entry, _evaluate = pooled
    barrier = Barrier(3)

    def run(action):
        barrier.wait()
        try:
            return action()
        except DomainError as refused:
            return refused.code

    envelope = contract_effective_envelope(CUSTOMER, ANNUAL, starts_at=START, ends_at=END)
    with ThreadPoolExecutor(3) as pool:
        *claims, consumed = pool.map(run, [
            lambda: take(m11, sales_a, entry), lambda: take(m11, sales_b, entry), lambda: m11["consumer"].consume(envelope)])
    won = [row for row in claims if not isinstance(row, str)]
    assert consumed.status == "applied" and len(won) <= 1
    assert {row for row in claims if isinstance(row, str)} <= {"stale_version", "pool_entry_not_available"}
    state = m11["repository"].snapshot()
    active, = (row for row in state.assignments.values() if row.customer_id == CUSTOMER and row.valid_until is None)
    assert active.owner_actor_id == (won[0].data["salesperson_id"] if won else None)
    assert state.pool_entries[TENANT, entry.id].version == entry.version + len(won)
    assert (TENANT, ANNUAL) in state.contracts
