"""Exercise host qualification lookup through the registered M13 service."""
from datetime import timedelta
from unittest.mock import Mock, patch

import pytest

from longhao_platform.app import Authenticator, PlatformRuntime
from longhao_platform.contracts import PlatformConfig
from longhao_platform.synthetic_world import existing_world
from longhao_platform.types import PlatformError
from modules.service_cases import plugin
from modules.service_cases.domain import utc_now
from modules.service_cases.fulfillment import COMPLAINT, INVESTMENT, QualifiedHandler, ServiceQualificationPort
from modules.service_cases.synthetic_fulfillment import FakeServiceQualifications
from tests.modules.service_cases.conftest import create_case
from tests.modules.service_cases.test_ux5_cost_composition import staff_context


class FalseyDirectory(FakeServiceQualifications):
    def __bool__(self):
        return False


def test_empty_host_directory_does_not_offer_synthetic_analysts():
    config = PlatformConfig(environment="test", synthetic_providers=True)
    runtime = PlatformRuntime.bootstrap(config, discover_modules=False)
    supplied = Mock(spec=ServiceQualificationPort, is_fake=True)
    supplied.handlers.return_value = ()
    runtime.service_qualifications = supplied
    plugin.register(runtime)

    world = existing_world(runtime)
    service = world.service("M13", "service")
    assert service.qualifications is supplied
    assert world.service("M13", "service_qualifications") is supplied
    agent = staff_context(runtime, "service-agent")
    case = create_case(service, agent, "empty-directory", category="research_question").data
    assert service.get_service_case(agent, case["id"]).data["eligible_handlers"] == []
    assert supplied.handlers.call_args.args[:2] == (world.tenant_id, INVESTMENT)


@pytest.mark.parametrize("environment", ["development", "test"])
@pytest.mark.parametrize("synthetic_providers", [True, False])
def test_falsey_host_is_bound_and_queried(environment, synthetic_providers):
    config = PlatformConfig(environment=environment, synthetic_providers=synthetic_providers)
    runtime = PlatformRuntime.bootstrap(config, discover_modules=False)
    supplied = FalseyDirectory()
    runtime.service_qualifications = supplied
    with (
        patch.object(plugin, "create_fastapi_router", wraps=plugin.create_fastapi_router) as router,
        patch.object(plugin, "FakeServiceQualifications", wraps=FakeServiceQualifications) as synthetic,
    ):
        plugin.register(runtime)
    service = router.call_args.args[0]
    assert service.qualifications is supplied
    synthetic.assert_not_called()
    world = existing_world(runtime)
    if synthetic_providers:
        assert world.service("M13", "service") is service
        assert world.service("M13", "service_qualifications") is supplied
    else:
        assert world is None

    agent = staff_context(runtime, "service-agent")
    analyst = staff_context(runtime, "analyst-2")
    row = QualifiedHandler(analyst.actor_id, "宿主顧問", INVESTMENT, "host-v1", utc_now() + timedelta(days=1))
    supplied.register(agent.tenant_id, row)
    case = create_case(service, agent, "falsey-directory", category="research_question").data
    assert service.get_service_case(agent, case["id"]).data["eligible_handlers"] == [
        {"actor_id": row.actor_id, "label": row.label},
    ]


@pytest.mark.parametrize("environment", ["development", "test"])
@pytest.mark.parametrize("synthetic_providers", [True, False])
def test_only_synthetic_mode_seeds_an_absent_directory(environment, synthetic_providers):
    config = PlatformConfig(environment=environment, synthetic_providers=synthetic_providers)
    runtime = PlatformRuntime.bootstrap(config, discover_modules=False)
    with (
        patch.object(plugin, "create_fastapi_router", wraps=plugin.create_fastapi_router) as router,
        patch.object(plugin, "FakeServiceQualifications", wraps=FakeServiceQualifications) as synthetic,
    ):
        plugin.register(runtime)
    service = router.call_args.args[0]
    world = existing_world(runtime)
    if not synthetic_providers:
        synthetic.assert_not_called()
        assert service.qualifications is None and world is None
        return
    synthetic.assert_called_once_with()
    source = world.service("M13", "service_qualifications")
    assert source is service.qualifications
    for capability, personas in (
        (INVESTMENT, ["analyst-signer"]),
        (COMPLAINT, ["service-supervisor", "compliance-reviewer"]),
    ):
        handlers = source.handlers(world.tenant_id, capability, utc_now())
        assert {row.actor_id for row in handlers} == {staff_context(runtime, key).actor_id for key in personas}


@pytest.mark.parametrize("explicit", [True, False])
def test_production_never_constructs_a_synthetic_directory(explicit):
    with pytest.raises(PlatformError) as error:
        PlatformConfig(environment="production", synthetic_providers=True)
    assert error.value.code == "SYNTHETIC_PROVIDER_FORBIDDEN"
    config = PlatformConfig(environment="production", synthetic_providers=False, allow_missing_modules=False)
    runtime = PlatformRuntime.bootstrap(config, authenticator=Mock(spec=Authenticator), discover_modules=False)
    if explicit:
        runtime.service_qualifications = Mock(spec=ServiceQualificationPort, is_fake=False)
    with patch.object(plugin, "FakeServiceQualifications", wraps=FakeServiceQualifications) as synthetic:
        with pytest.raises(RuntimeError, match="fake M13 adapters are forbidden in production"):
            plugin.register(runtime)
    synthetic.assert_not_called()
    assert existing_world(runtime) is None and not runtime.routers
