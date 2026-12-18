"""UC-14 synthetic registration. Cost permission is granted in domain context only."""
from dataclasses import replace
from datetime import timedelta
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient

from longhao_platform.app import PlatformRuntime
from longhao_platform.contracts import PlatformConfig
from longhao_platform.http import create_app
from longhao_platform.synthetic_seed import Seeder, onboard_customer, seed_configuration
from longhao_platform.synthetic_world import existing_world
from modules.service_cases import plugin
from modules.service_cases.domain import utc_now, wire_time
from modules.service_cases.ports import ActivityCost, AllocationWeight, FinanceCosts, LaborRate
from tests.modules.service_cases.conftest import create_case


@pytest.mark.parametrize("environment", ["development", "test"])
def test_register_exposes_the_injected_synthetic_source(environment):
    runtime = PlatformRuntime.bootstrap(PlatformConfig(environment=environment), discover_modules=False)
    plugin.register(runtime)
    world = existing_world(runtime)
    service = world.service("M13", "service")
    assert service.finance_costs is not None
    assert service.finance_costs is world.service("M13", "finance_costs")
    assert service.finance_costs.is_fake is True


@pytest.fixture
def work(agent, supervisor):
    runtime = PlatformRuntime.bootstrap(PlatformConfig(environment="test"))
    world = existing_world(runtime)
    with TestClient(create_app(runtime)) as client:
        seed = Seeder(client, world)
        profile = onboard_customer(seed, seed_configuration(seed), "member-a", "合成履約會員", "+886900000101")

    service = world.service("M13", "service")
    performer = replace(agent, tenant_id=world.tenant_id, actor_id=seed.actor("service-agent"))
    reader = replace(supervisor, tenant_id=world.tenant_id, actor_id=seed.actor("service-supervisor"),
                     scopes=frozenset({"service_cost:read"}))
    case = create_case(
        service, performer, "synthetic-cost-case", customer_id=profile["customer_id"], category="contract",
        service_origin="annual_review", contract_id=profile["contract_id"],
        contract_service_id=profile["contract_service_id"],
    ).data
    logged = service.record_service_fulfillment(
        performer, case["id"], {
            "occurred_at": wire_time(utc_now()), "minutes_spent": 30, "outcome": "review_completed",
            "outcome_summary": "合成年度回顧",
        }, expected_version=case["version"], idempotency_key="synthetic-cost-work",
    ).data
    row = service.repository.snapshot().fulfillments[world.tenant_id, logged["id"]]
    return world, service, reader, row


def snapshot(row):
    rate = LaborRate("synthetic-rate", 1, row.actor_id, row.occurred_at, row.occurred_at + timedelta(days=1),
                     Decimal("2.25"), True)
    expense = ActivityCost("synthetic-activity", "synthetic-expense", 1, "synthetic-policy-v1", Decimal("10.01"),
                           (AllocationWeight(row.id, row.version, 1),), False, True)
    return FinanceCosts(row.tenant_id, 1, (row.cost_ref(),), "TWD", (rate,), (expense,), True)


def test_unregistered_work_stays_unknown_until_explicit_registration(work):
    world, service, reader, row = work
    missing = service.get_service_costs(reader, row.case_id).data
    assert missing["status"] == "unknown" and missing["total"] is None
    assert missing["revision"] is None and missing["items"][0]["rate"] is None
    assert set(missing["gaps"]) == {"incomplete_finance_evidence", "missing_approved_rate"}

    world.service("M13", "finance_costs").register(snapshot(row))
    actual = service.get_service_costs(reader, row.case_id).data
    assert actual["status"] == "actual" and actual["total"] == "77.51"
    item, = actual["items"]
    assert item["fulfillment_id"] == row.id and item["labor"] == "67.5"
    assert item["allocations"][0]["share"] == "10.01"
