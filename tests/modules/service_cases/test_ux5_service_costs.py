"""UC-14 cost evidence uses the real M13 commands and read authorization."""
from dataclasses import replace
from datetime import timedelta
from decimal import Decimal
from uuid import uuid4

import pytest

from modules.service_cases.domain import ConflictError, DependencyUnavailableError, ForbiddenError, NotFoundError, wire_time
from modules.service_cases.fulfillment import ContractServiceReference
from modules.service_cases.ports import ActivityCost, AllocationWeight, FinanceCosts, LaborRate
from tests.modules.service_cases.conftest import (
    AGENT, CUSTOMER_ID, CUSTOMER_ID_TWO, NOW, OTHER_TENANT, TENANT, create_case,
)


class Contracts:
    is_fake = True

    def __init__(self):
        self.services = {}

    def contracted_service(self, tenant_id, customer_id, contract_id, at, contract_service_id=None):
        return self.services.get((tenant_id, customer_id, contract_id, contract_service_id))


def record(service, actor, customer=CUSTOMER_ID, *, minutes=35, at=NOW):
    contract, line, entitlement = (str(uuid4()) for _ in range(3))
    service.service_evidence.services[actor.tenant_id, customer, contract, line] = ContractServiceReference(
        line, entitlement,
    )
    case = create_case(
        service, actor, f"case-{line}", customer_id=customer, category="contract",
        service_origin="annual_review", contract_id=contract, contract_service_id=line,
    ).data
    return service.record_service_fulfillment(
        actor, case["id"], {
            "occurred_at": wire_time(at), "minutes_spent": minutes, "outcome": "review_completed",
            "outcome_summary": "private notes",
        }, expected_version=case["version"], idempotency_key=f"work-{line}",
    ).data


RATE = LaborRate("rate-A", 1, AGENT, NOW - timedelta(days=1), NOW, Decimal("2.25"), True)


class Finance:
    is_fake = True

    def __init__(self):
        self.calls = []
        self.version = 1
        self.rates = (RATE,)
        self.activities = ()
        self.complete = True
        self.offline = False

    def lookup(self, tenant_id, targets):
        self.calls.append((tenant_id, targets))
        if self.offline:
            raise TimeoutError()
        return FinanceCosts(tenant_id, self.version, targets, "TWD", self.rates, self.activities, self.complete)


@pytest.fixture
def service(m13):
    service = m13["service"]
    service.service_evidence = Contracts()
    service.finance_costs = Finance()
    return service


@pytest.fixture
def reader(supervisor):
    return replace(supervisor, scopes=frozenset({"service_cost:read"}))


def activity(*records, amount="100.01", share_labor=False):
    return ActivityCost(
        "event-A", "expense-A", 1, "attendance-v1", Decimal(amount),
        tuple(AllocationWeight(row["id"], 1, 1) for row in records), share_labor, True,
    )


def test_actual_labor_uses_performer_work_time_and_service_line(service, agent, reader):
    # The approved rate expired between the work and its recording.
    row = record(service, agent, at=RATE.valid_from)
    result = service.get_service_costs(reader, row["case_id"]).data
    assert result["status"] == "actual" and result["currency"] == "TWD"
    assert result["customer_id"] == CUSTOMER_ID
    assert Decimal(result["total"]) == Decimal("78.75")
    item, = result["items"]
    assert item["fulfillment_id"] == row["id"] and item["version"] == 1
    for key in ("contract_id", "contract_service_id", "entitlement_id", "performed_by", "occurred_at", "minutes_spent"):
        assert item[key] == row[key]
    assert item["rate"] == {
        "source_id": RATE.source_id, "version": 1, "per_minute": "2.25",
        "valid_from": wire_time(RATE.valid_from), "valid_until": wire_time(RATE.valid_until),
    }
    assert Decimal(item["labor"]) == Decimal("78.75") and item["allocations"] == []
    assert "private notes" not in repr(result) + repr(service.finance_costs.calls)


def test_two_customers_never_receive_the_full_activity_or_shared_hour_twice(service, agent, reader):
    first, second = (
        record(service, agent, customer, at=RATE.valid_from, minutes=60)
        for customer in (CUSTOMER_ID, CUSTOMER_ID_TWO)
    )
    pool = activity(first, second, share_labor=True)
    service.finance_costs.activities = (pool, pool)
    results = [service.get_service_costs(reader, row["case_id"]).data for row in (first, second)]
    assert sum(Decimal(r["total"]) for r in results) == Decimal("235.01")
    for result, other in zip(results, (second, first)):
        item, = result["items"]
        assert Decimal(item["labor"]) == Decimal("67.50")
        allocation, = item["allocations"]
        assert Decimal(allocation["share"]) == Decimal("50.005")
        assert allocation["weight"] == 1 and allocation["denominator"] == 2
        assert allocation["activity_id"] == pool.activity_id and allocation["source_id"] == pool.source_id
        assert allocation["version"] == 1 and allocation["policy_version"] == pool.policy_version
        assert other["id"] not in repr(result) and other["contract_id"] not in repr(result)
