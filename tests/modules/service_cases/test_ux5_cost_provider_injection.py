"""M13 must keep the host's cost port for the lifetime of the registered service."""
from dataclasses import replace
from decimal import Decimal
from unittest.mock import Mock, call, patch

import pytest

from longhao_platform.app import PlatformRuntime
from longhao_platform.contracts import PlatformConfig
from longhao_platform.synthetic_world import existing_world
from modules.service_cases import plugin
from modules.service_cases.domain import DependencyUnavailableError, ForbiddenError
from modules.service_cases.ports import FinanceCostPort
from tests.modules.service_cases.test_ux5_cost_composition import assert_reads, recorded_work, snapshot
from tests.modules.service_cases.test_ux5_service_costs import Finance


class FalseyFinance(Finance):
    """An empty provider is still an explicit choice by the host."""

    def __bool__(self):
        return False


@pytest.mark.parametrize("environment", ["development", "test"])
@pytest.mark.parametrize("synthetic_providers", [True, False])
def test_register_preserves_host_port(environment, synthetic_providers):
    config = PlatformConfig(environment=environment, synthetic_providers=synthetic_providers)
    runtime = PlatformRuntime.bootstrap(config, discover_modules=False)
    supplied = FalseyFinance()
    runtime.finance_costs = supplied
    with (
        patch.object(plugin, "create_fastapi_router", wraps=plugin.create_fastapi_router) as router,
        patch.object(plugin, "SyntheticFinanceCosts", wraps=plugin.SyntheticFinanceCosts) as synthetic,
    ):
        plugin.register(runtime)
    service = router.call_args.args[0]
    assert service.finance_costs is supplied
    synthetic.assert_not_called()
    world = existing_world(runtime)
    if synthetic_providers:
        assert world.service("M13", "service") is service
        assert world.service("M13", "finance_costs") is supplied
    else:
        assert world is None


@patch.object(plugin, "SyntheticFinanceCosts", wraps=plugin.SyntheticFinanceCosts)
def test_missing_and_offline_host_recover_without_switching_sources(synthetic):
    runtime = PlatformRuntime.bootstrap(PlatformConfig(environment="test"), discover_modules=False)
    supplied = Mock(spec=FinanceCostPort, is_fake=True)
    runtime.finance_costs = supplied
    runtime.discover_modules()
    with recorded_work(runtime) as (world, service, reader, row):
        facts = snapshot(row)
        corrected = replace(facts.rates[0], version=2, per_minute=Decimal("3"))
        supplied.lookup.side_effect = [facts, None, TimeoutError(), replace(facts, version=2, rates=(corrected,))]

        with pytest.raises(ForbiddenError):
            service.get_service_costs(replace(reader, scopes=frozenset()), row.case_id)
        supplied.lookup.assert_not_called()
        first = service.get_service_costs(reader, row.case_id).data
        assert first["status"] == "actual" and first["total"] == "77.51"

        missing = service.get_service_costs(reader, row.case_id).data
        assert missing["status"] == "unknown" and missing["total"] is missing["revision"] is None
        with pytest.raises(DependencyUnavailableError) as error:
            service.get_service_costs(reader, row.case_id)
        assert error.value.status == 503 and error.value.retryable
        assert service.get_service_costs(reader, row.case_id, revision=first["revision"]).data == first

        current = service.get_service_costs(reader, row.case_id).data
        assert current["finance_version"] == 2 and current["total"] == "100.01"
        assert current["revision"] != first["revision"]
        assert supplied.lookup.call_args_list == [call(row.tenant_id, (row.cost_ref(),))] * 4
        assert service.finance_costs is world.service("M13", "finance_costs") is supplied
        synthetic.assert_not_called()
        assert_reads(service, ["rejected", "succeeded", "succeeded", "rejected", "succeeded", "succeeded"], 2)
