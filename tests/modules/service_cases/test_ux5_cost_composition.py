"""UC-14 synthetic registration. Only the service supervisor's own role carries cost permission."""
from contextlib import contextmanager
from dataclasses import replace
from datetime import timedelta
from decimal import Decimal
from unittest.mock import Mock, patch
from uuid import uuid4

import pytest
from fastapi import Request
from fastapi.testclient import TestClient

from longhao_platform.app import Authenticator, PlatformRuntime
from longhao_platform.contracts import PlatformConfig
from longhao_platform.http import create_app
from longhao_platform.synthetic_identities import PERSONAS_BY_KEY
from longhao_platform.synthetic_seed import Seeder, onboard_customer, seed_configuration
from longhao_platform.synthetic_world import existing_world
from longhao_platform.types import PlatformError
from modules.service_cases import plugin
from modules.service_cases.domain import (
    ConflictError, DependencyUnavailableError, ForbiddenError, NotFoundError, utc_now, wire_time,
)
from modules.service_cases.fulfillment import FulfillmentRef
from modules.service_cases.ports import ActivityCost, AllocationWeight, FinanceCostPort, FinanceCosts, LaborRate
from tests.modules.service_cases.conftest import OTHER_TENANT, create_case


@pytest.mark.parametrize("environment", ["development", "test"])
def test_register_exposes_the_injected_synthetic_source(environment):
    runtime = PlatformRuntime.bootstrap(PlatformConfig(environment=environment), discover_modules=False)
    with patch.object(plugin, "SyntheticFinanceCosts", wraps=plugin.SyntheticFinanceCosts) as synthetic:
        plugin.register(runtime)
    synthetic.assert_called_once_with(environment=environment)
    world = existing_world(runtime)
    service = world.service("M13", "service")
    assert isinstance(service.finance_costs, plugin.SyntheticFinanceCosts)
    assert service.finance_costs is world.service("M13", "finance_costs")
    assert service.finance_costs.is_fake is True
    costs = [(route.path, route.methods) for router in runtime.routers for route in router.routes if "cost" in route.path]
    assert costs == [("/service-cases/{case_id}/costs", {"GET"})]  # Read only. No route can register a cost.


def test_disabled_synthetic_providers_do_not_create_a_source():
    config = PlatformConfig(environment="test", synthetic_providers=False)
    runtime = PlatformRuntime.bootstrap(config, discover_modules=False)
    with (
        patch.object(plugin, "create_fastapi_router", wraps=plugin.create_fastapi_router) as build_router,
        patch.object(plugin, "SyntheticFinanceCosts", wraps=plugin.SyntheticFinanceCosts) as synthetic,
    ):
        plugin.register(runtime)
    synthetic.assert_not_called()
    assert build_router.call_args.args[0].finance_costs is None
    assert existing_world(runtime) is None and len(runtime.routers) == 1


@pytest.mark.parametrize("explicit", [False, True])
def test_production_rejects_fake_adapters_before_binding(explicit):
    with pytest.raises(PlatformError) as error:
        PlatformConfig(environment="production", synthetic_providers=True)
    assert error.value.code == "SYNTHETIC_PROVIDER_FORBIDDEN"
    config = PlatformConfig(environment="production", synthetic_providers=False, allow_missing_modules=False)
    runtime = PlatformRuntime.bootstrap(config, authenticator=Mock(spec=Authenticator), discover_modules=False)
    if explicit:
        # A marker on a test double cannot clear the other M13 adapter guards.
        runtime.finance_costs = Mock(spec=FinanceCostPort, is_fake=False)
    with pytest.raises(RuntimeError, match="fake M13 adapters are forbidden in production"):
        plugin.register(runtime)
    assert existing_world(runtime) is None and not runtime.routers


@pytest.mark.parametrize("environment", ["production", "staging", "local"])
def test_source_requires_development_or_test(environment):
    with pytest.raises(RuntimeError, match="development or test"):
        plugin.SyntheticFinanceCosts(environment=environment)


@pytest.mark.parametrize("version", [True, 1.0])
def test_non_integer_versions_cannot_alias_an_original(version):
    runtime = PlatformRuntime.bootstrap(PlatformConfig(environment="test"), discover_modules=False)
    plugin.register(runtime)
    world = existing_world(runtime)
    source = world.service("M13", "finance_costs")
    ref = FulfillmentRef(str(uuid4()), 1, str(uuid4()), str(uuid4()), utc_now())
    facts = FinanceCosts(world.tenant_id, 1, (ref,), "TWD", (), (), True)
    source.register(facts)
    wrong = (replace(ref, version=version),)
    with pytest.raises(ValueError, match="version"):
        source.register(replace(facts, targets=wrong, currency="USD"))
    assert source.lookup(world.tenant_id, facts.targets) == facts
    with pytest.raises(ValueError, match="version"):
        source.lookup(world.tenant_id, wrong)


def staff_context(runtime, persona):
    authorization = PERSONAS_BY_KEY[persona].authorization.encode()
    request = Request({
        "type": "http", "method": "GET", "path": "/api/v1/service-cases",
        "headers": [(b"authorization", authorization)],
    })
    return plugin._context_resolver(runtime)(request)


@pytest.fixture
def work():
    runtime = PlatformRuntime.bootstrap(PlatformConfig(environment="test"))
    with recorded_work(runtime) as scenario:
        yield scenario


@contextmanager
def recorded_work(runtime):
    world = existing_world(runtime)
    with TestClient(create_app(runtime)) as client:
        seed = Seeder(client, world)
        profile = onboard_customer(seed, seed_configuration(seed), "member-a", "合成履約會員", "+886900000101")

    service = world.service("M13", "service")
    performer = staff_context(runtime, "service-agent")
    supervisor = staff_context(runtime, "service-supervisor")
    assert not performer.scopes
    assert supervisor.scopes == {"service_cost:read"}
    reader = supervisor
    case = create_case(
        service, performer, "synthetic-cost-case", customer_id=profile["customer_id"], category="contract",
        service_origin="contract_service", contract_id=profile["contract_id"],
        contract_service_id=profile["contract_service_id"],
    ).data
    logged = service.record_service_fulfillment(
        performer, case["id"], {
            "occurred_at": wire_time(utc_now()), "minutes_spent": 30, "outcome": "review_completed",
            "outcome_summary": "合成契約服務回顧",
        }, expected_version=case["version"], idempotency_key="synthetic-cost-work",
    ).data
    before = service.repository.snapshot()
    row = before.fulfillments[world.tenant_id, logged["id"]]
    assert len(before.idempotency) == len(before.outbox) == 2
    assert len(before.fulfillments) == 1 and not before.jobs
    financial = {name: world.modules[name].repository.snapshot() for name in ("M12", "M14")}
    yield world, service, reader, row

    # Only cost evidence and read audits may change, even on timeout or rejection.
    after = service.repository.snapshot()
    assert after == replace(
        before, audit_events=after.audit_events, cost_snapshots=after.cost_snapshots,
        cost_source_heads=after.cost_source_heads, cost_finance_versions=after.cost_finance_versions,
        cost_memberships=after.cost_memberships,
    )
    assert after.audit_events[:len(before.audit_events)] == before.audit_events
    assert all(event.action == "m13.get_service_costs" for event in after.audit_events[len(before.audit_events):])
    for name, original in financial.items():
        assert world.modules[name].repository.snapshot() == original
    assert world.service("M14", "refund_provider").submit_calls == []


def assert_reads(service, results, revisions):
    state = service.repository.snapshot()
    assert [e.result for e in state.audit_events if e.action == "m13.get_service_costs"] == results
    assert len(state.cost_snapshots) == revisions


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
    assert_reads(service, ["succeeded"], 0)

    world.service("M13", "finance_costs").register(snapshot(row))
    actual = service.get_service_costs(reader, row.case_id).data
    assert actual["status"] == "actual" and actual["total"] == "77.51"
    item, = actual["items"]
    assert item["fulfillment_id"] == row.id and item["labor"] == "67.5"
    assert item["allocations"][0]["share"] == "10.01"
    assert service.get_service_costs(reader, row.case_id).data == actual
    assert_reads(service, ["succeeded"] * 3, 1)


def test_registered_gaps_never_infer_a_price_or_allocation(work):
    world, service, reader, row = work
    source = world.service("M13", "finance_costs")
    facts = snapshot(row)
    source.register(replace(facts, rates=()))
    missing = service.get_service_costs(reader, row.case_id).data
    assert missing["status"] == "unknown" and missing["total"] is None
    assert missing["gaps"] == ["missing_approved_rate"] and missing["items"][0]["labor"] is None

    pending = replace(facts.activities[0], version=2, amount=None)
    source.register(replace(facts, version=2, activities=(pending,), complete=False))
    incomplete = service.get_service_costs(reader, row.case_id).data
    assert incomplete["status"] == "unknown" and incomplete["total"] is None
    assert set(incomplete["gaps"]) == {"incomplete_allocation", "incomplete_finance_evidence"}
    assert incomplete["items"][0]["allocations"][0]["share"] is None
    assert_reads(service, ["succeeded", "succeeded"], 2)


def test_tenant_and_entire_original_reference_must_match(work):
    world, service, reader, row = work
    source = world.service("M13", "finance_costs")
    facts = snapshot(row)
    other = replace(facts, tenant_id=OTHER_TENANT, currency="USD")
    source.register(other)
    ref, = facts.targets
    different = replace(ref, fulfillment_id=str(uuid4()))
    for targets in (
        (different,), (ref, different), (replace(ref, version=2),),
        (replace(ref, actor_id=str(uuid4())),), (replace(ref, contract_service_id=str(uuid4())),),
        (replace(ref, occurred_at=ref.occurred_at + timedelta(seconds=1)),),
    ):
        source.register(replace(facts, targets=targets))
    missing = service.get_service_costs(reader, row.case_id).data
    assert missing["status"] == "unknown" and missing["revision"] is None and missing["total"] is None

    # An exact target with an inconsistent allocation still reaches M13's evidence checks.
    bad = replace(facts.activities[0], weights=(AllocationWeight(row.id, row.version + 1, 1),))
    source.register(replace(facts, activities=(bad,)))
    with pytest.raises(ConflictError) as error:
        service.get_service_costs(reader, row.case_id)
    assert error.value.code == "cost_source_conflict"
    assert_reads(service, ["succeeded", "rejected"], 0)
    source.register(facts)
    actual = service.get_service_costs(reader, row.case_id).data
    assert actual["currency"] == "TWD" and actual["total"] == "77.51"
    assert source.lookup(OTHER_TENANT, facts.targets) == other
    assert_reads(service, ["succeeded", "rejected", "succeeded"], 1)


def test_outage_rechecks_domain_access_and_recovery_reads_the_new_snapshot(work):
    world, service, reader, row = work
    source = world.service("M13", "finance_costs")
    facts = snapshot(row)
    source.register(facts)
    first = service.get_service_costs(reader, row.case_id).data
    source.set_offline(True)
    for revision in (None, first["revision"]):
        with pytest.raises(ForbiddenError):
            service.get_service_costs(replace(reader, scopes=frozenset()), row.case_id, revision=revision)
        with pytest.raises(NotFoundError):
            service.get_service_costs(replace(reader, tenant_id=OTHER_TENANT), row.case_id, revision=revision)
    with pytest.raises(DependencyUnavailableError) as error:
        service.get_service_costs(reader, row.case_id)
    assert error.value.status == 503 and error.value.retryable
    assert service.get_service_costs(reader, row.case_id, revision=first["revision"]).data == first
    results = ["succeeded"] + ["rejected"] * 5 + ["succeeded"]
    assert_reads(service, results, 1)

    corrected = replace(facts.rates[0], version=2, per_minute=Decimal("3"))
    source.register(replace(facts, version=2, rates=(corrected,)))
    source.set_offline(False)
    current = service.get_service_costs(reader, row.case_id).data
    assert current["total"] == "100.01" and current["finance_version"] == 2
    assert current["revision"] != first["revision"]
    assert service.get_service_costs(reader, row.case_id, revision=first["revision"]).data == first
    assert_reads(service, results + ["succeeded", "succeeded"], 2)
