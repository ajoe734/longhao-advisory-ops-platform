"""Exercise host qualification lookup through the registered M13 service."""
from contextlib import contextmanager
from dataclasses import replace
from datetime import timedelta
from unittest.mock import Mock, call, patch

import pytest
from fastapi.testclient import TestClient

from longhao_platform.app import Authenticator, PlatformRuntime
from longhao_platform.contracts import PlatformConfig
from longhao_platform.http import create_app
from longhao_platform.synthetic_seed import Seeder, onboard_customer, seed_configuration
from longhao_platform.synthetic_world import existing_world
from longhao_platform.types import PlatformError
from modules.service_cases import plugin
from modules.service_cases.domain import DependencyUnavailableError, ForbiddenError, utc_now, wire_time
from modules.service_cases.fulfillment import COMPLAINT, INVESTMENT, QualifiedHandler, ServiceQualificationPort
from modules.service_cases.synthetic_fulfillment import FakeServiceQualifications
from tests.modules.service_cases.conftest import OTHER_TENANT, create_case
from tests.modules.service_cases.test_ux5_cost_composition import staff_context


class FalseyDirectory(FakeServiceQualifications):
    def __bool__(self):
        return False


@pytest.mark.parametrize("stale", [False, True], ids=["empty", "expired-and-wrong-capability"])
def test_ineligible_host_directory_does_not_offer_synthetic_analysts(stale):
    config = PlatformConfig(environment="test", synthetic_providers=True)
    runtime = PlatformRuntime.bootstrap(config, discover_modules=False)
    supplied = Mock(spec=ServiceQualificationPort, is_fake=True)
    now = utc_now()
    analyst = staff_context(runtime, "analyst-signer")
    expired = QualifiedHandler(analyst.actor_id, "過期", INVESTMENT, "expired", now)
    supplied.handlers.return_value = (
        expired, replace(expired, capability=COMPLAINT, valid_until=now + timedelta(days=1)),
    ) if stale else ()
    runtime.service_qualifications = supplied
    plugin.register(runtime)

    world = existing_world(runtime)
    service = world.service("M13", "service")
    assert service.qualifications is supplied
    assert world.service("M13", "service_qualifications") is supplied
    service._clock = lambda: now
    agent = staff_context(runtime, "service-agent")
    case = create_case(service, agent, "empty-directory", category="research_question").data
    assert service.get_service_case(agent, case["id"]).data["eligible_handlers"] == []
    supplied.handlers.assert_called_once_with(world.tenant_id, INVESTMENT, now)


def register_and_capture(runtime):
    with (
        patch.object(plugin, "create_fastapi_router", wraps=plugin.create_fastapi_router) as router,
        patch.object(plugin, "FakeServiceQualifications", wraps=FakeServiceQualifications) as synthetic,
    ):
        plugin.register(runtime)
    return router.call_args.args[0], existing_world(runtime), synthetic


@pytest.mark.parametrize("environment", ["development", "test"])
@pytest.mark.parametrize("synthetic_providers", [True, False])
def test_falsey_host_is_bound_and_queried(environment, synthetic_providers):
    config = PlatformConfig(environment=environment, synthetic_providers=synthetic_providers)
    runtime = PlatformRuntime.bootstrap(config, discover_modules=False)
    supplied = FalseyDirectory()
    runtime.service_qualifications = supplied
    service, world, synthetic = register_and_capture(runtime)
    assert service.qualifications is supplied
    synthetic.assert_not_called()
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
    service, world, synthetic = register_and_capture(runtime)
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


@contextmanager
def rejected(service, operation, code):
    before = service.repository.snapshot()
    unavailable = code == "dependency_unavailable"
    with pytest.raises(DependencyUnavailableError if unavailable else ForbiddenError) as error:
        yield
    assert error.value.code == code
    assert (error.value.status, error.value.retryable) == ((503, True) if unavailable else (403, False))
    after = service.repository.snapshot()
    audit = after.audit_events.pop()
    assert (audit.action, audit.result, audit.reason_code) == (f"m13.{operation}", "rejected", code)
    assert after == before


@patch.object(plugin, "FakeServiceQualifications", wraps=FakeServiceQualifications)
def test_assignment_and_fulfillment_recheck_the_same_host_after_recovery(synthetic):
    runtime = PlatformRuntime.bootstrap(PlatformConfig(environment="test"), discover_modules=False)
    directory = FakeServiceQualifications()
    supplied = Mock(spec=ServiceQualificationPort, is_fake=True)
    supplied.handlers.side_effect = directory.handlers
    runtime.service_qualifications = supplied
    runtime.discover_modules()
    world = existing_world(runtime)
    with TestClient(create_app(runtime)) as client:
        seed = Seeder(client, world)
        profile = onboard_customer(seed, seed_configuration(seed), "member-a", "合成資格測試", "+886900000101")
        evidence = seed.asset("合成顧問交接").asset_id

    service = world.service("M13", "service")
    agent = staff_context(runtime, "service-agent")
    supervisor = staff_context(runtime, "service-supervisor")
    analyst = staff_context(runtime, "analyst-signer")
    now = utc_now()
    service._clock = lambda: now
    opened = create_case(
        service, agent, "qualification-case", category="research_question", service_origin="contract_service",
        customer_id=profile["customer_id"], contract_id=profile["contract_id"],
    ).data
    case_id = opened["id"]
    route = {
        "target_queue": "analyst", "reason_code": "professional_request", "due_at": wire_time(now + timedelta(days=1)),
        "minimum_necessary_context_asset_id": evidence,
    }
    # This actor would be eligible if registration had silently seeded its own directory.
    with rejected(service, "escalate_service_case", "case_assignee_not_eligible"):
        service.escalate_service_case(
            agent, case_id, {**route, "target_actor_id": analyst.actor_id},
            expected_version=opened["version"], idempotency_key="empty-escalation",
        )
    pending = service.escalate_service_case(
        agent, case_id, route, expected_version=opened["version"], idempotency_key="route-analyst",
    ).data

    def assign():
        return service.assign_service_case(
            supervisor, case_id, {"assignee_id": analyst.actor_id, "reason_code": "qualified"},
            expected_version=pending["version"], idempotency_key="assign-analyst",
        ).data

    row = QualifiedHandler(analyst.actor_id, "宿主顧問", INVESTMENT, "host-v1", now + timedelta(days=1))
    directory.register(OTHER_TENANT, row)
    with rejected(service, "assign_service_case", "case_assignee_not_eligible"):
        assign()
    directory.register(world.tenant_id, replace(row, valid_until=now))
    with rejected(service, "assign_service_case", "case_assignee_not_eligible"):
        assign()
    supplied.handlers.side_effect = TimeoutError()
    with rejected(service, "assign_service_case", "dependency_unavailable"):
        assign()
    directory.register(world.tenant_id, row)
    supplied.handlers.side_effect = directory.handlers
    assigned = assign()
    assert assigned["assignee_id"] == analyst.actor_id
    before = service.repository.snapshot()
    assert before.cases[world.tenant_id, case_id].handoff_credential_ref == row.credential_ref

    def fulfill():
        return service.record_service_fulfillment(
            analyst, case_id, {
                "occurred_at": wire_time(now), "minutes_spent": 20,
                "outcome": "request_addressed", "outcome_summary": "合成專業服務",
            }, expected_version=assigned["version"], idempotency_key="complete-request",
        )

    supplied.handlers.side_effect = None
    # A stale or mis-scoped host response cannot authorize work either.
    supplied.handlers.return_value = (replace(row, valid_until=now), replace(row, capability=COMPLAINT))
    with rejected(service, "record_service_fulfillment", "case_fulfillment_not_authorized"):
        fulfill()
    supplied.handlers.return_value = ()  # Revoked after assignment.
    with rejected(service, "record_service_fulfillment", "case_fulfillment_not_authorized"):
        fulfill()
    supplied.handlers.side_effect = DependencyUnavailableError("directory offline")
    with rejected(service, "record_service_fulfillment", "dependency_unavailable"):
        fulfill()
    supplied.handlers.side_effect = directory.handlers
    receipt = fulfill()
    assert receipt.status == 201 and receipt.data["performed_by"] == analyst.actor_id
    replay = fulfill()
    assert replay.idempotency_replayed and replay.data == receipt.data
    after = service.repository.snapshot()
    assert len(after.fulfillments) == 1 and len(after.idempotency) == len(before.idempotency) + 1
    assert len(after.outbox) == len(before.outbox) + 1
    assert [e.aggregate_id for e in after.outbox.values() if e.event_type == "support.service_fulfilled"] == [
        receipt.data["id"],
    ]
    supplied.handlers.side_effect = None
    with rejected(service, "record_service_fulfillment", "case_fulfillment_not_authorized"):
        fulfill()  # A receipt cannot bypass the latest revocation.
    assert all(lookup == call(world.tenant_id, INVESTMENT, now) for lookup in supplied.handlers.call_args_list)
    assert service.qualifications is world.service("M13", "service_qualifications") is supplied
    synthetic.assert_not_called()
