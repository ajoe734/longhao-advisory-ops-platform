"""Exercise host qualification lookup through the registered M13 service."""
from unittest.mock import Mock

from longhao_platform.app import PlatformRuntime
from longhao_platform.contracts import PlatformConfig
from longhao_platform.synthetic_world import existing_world
from modules.service_cases import plugin
from modules.service_cases.fulfillment import INVESTMENT, ServiceQualificationPort
from tests.modules.service_cases.conftest import create_case
from tests.modules.service_cases.test_ux5_cost_composition import staff_context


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
