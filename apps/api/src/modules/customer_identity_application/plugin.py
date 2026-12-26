"""M01 discovery for a configured host or the explicit synthetic world."""
from __future__ import annotations

from typing import Any

from longhao_platform.types import PlatformError, Principal, Request as PlatformRequest

from .composition import M01Host, require_trusted
from .domain import ActorContext, ValidationError
from .http import M01Controller, create_fastapi_router
from .service import CustomerIdentityApplicationService

MODULE_ID = "M01"


def _context_resolver(runtime, customer_for):
    def resolve(request: Any) -> ActorContext:
        principal: Principal = runtime.authenticator.authenticate(
            PlatformRequest(request.method, request.url.path, dict(request.headers))
        )
        if not principal.enabled or principal.actor_type not in {"human", "customer", "service"}:
            raise PlatformError(403, "PRINCIPAL_NOT_ALLOWED")
        customer = None
        if principal.actor_type == "customer":
            customer = customer_for(principal)
            if not customer:
                raise PlatformError(403, "CUSTOMER_BINDING_REQUIRED")
        try:
            return ActorContext(
                tenant_id=str(principal.tenant_id), actor_id=str(principal.actor_id), roles=principal.roles,
                principal_type="staff" if principal.actor_type == "human" else principal.actor_type,
                customer_id=customer,
            )
        except ValidationError as exc:
            raise PlatformError(403, "PRINCIPAL_NOT_ALLOWED") from exc

    return resolve


def _synthetic(runtime):
    from longhao_platform.synthetic_world import world_for
    from modules.profile import SyntheticCustomer360Sources

    from .ports import FakeEvidenceStore, FakeIdentityProvider
    from .repository import InMemoryRepository

    world = world_for(runtime)
    if world is None:
        raise RuntimeError("M01 synthetic world unavailable")
    from workers.tasks.customer_identity_application.consumer import M01EventConsumer
    from workers.tasks.customer_identity_application.tasks import LegendFlowCorrectionWorker, LocalLegendFlowCorrectionAdapter

    repository = InMemoryRepository()
    identity_provider = FakeIdentityProvider({"https://legendflow.example.invalid"}, "longhao-ops")
    evidence = FakeEvidenceStore()
    customer_sources = SyntheticCustomer360Sources(world)
    service = CustomerIdentityApplicationService(
        repository, identity_provider, evidence, customer_sources,
        hmac_key=b"m01-synthetic-platform-hmac-key-32-bytes-min!!", environment=runtime.config.environment,
    )
    correction_adapter = LocalLegendFlowCorrectionAdapter()
    correction_worker = LegendFlowCorrectionWorker(repository, correction_adapter)
    world.bind(
        MODULE_ID, repository, consumer=M01EventConsumer(repository),
        evidence_sink=lambda tenant, asset_id, record: evidence.add(
            tenant, asset_id, record.customer_id, sha256=record.sha256, content=record.content,
        ),
        service=service, identity_provider=identity_provider,
        customer_sources=customer_sources, correction_adapter=correction_adapter,
    )
    world.add_worker("M01.legendflow_correction", lambda: correction_worker.run_once("dev-world"))
    return service, lambda principal: world.customer_for(str(principal.actor_id))


def register(runtime: Any) -> None:
    from .work_items import REGISTRATION_SOURCE, mount_work_items

    env = getattr(runtime.config, "environment", None)
    synthetic = getattr(runtime.config, "synthetic_providers", None)
    host = getattr(runtime, "m01_host", None)
    if synthetic is True and env in {"development", "test"} and host is None:
        service, customer_for = _synthetic(runtime)
    elif synthetic is False and env in {"production", "development", "test"} and type(host) is M01Host:
        require_trusted(getattr(runtime, "authenticator", None), "authenticate")
        service, customer_for = host.service(), host.bindings.customer_for
    else:
        raise RuntimeError("M01 requires an explicit provider mode and matching host configuration")

    resolve = _context_resolver(runtime, customer_for)
    router = create_fastapi_router(service, resolve)
    mount_work_items(router, M01Controller(service), resolve)
    runtime.include_router(router)
    runtime.register_work_item_source(REGISTRATION_SOURCE)
