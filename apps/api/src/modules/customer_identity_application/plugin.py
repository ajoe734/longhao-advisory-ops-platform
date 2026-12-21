"""``longhao_platform.app.PlatformRuntime.discover_modules()`` registration hook.

Wires this module's InMemory repository and its own fake/synthetic adapters
(the same composition used by tests/modules/customer_identity_application). The service's own
environment guard rejects fake ports outside local/development/test, so in
production module discovery reports M01 as broken instead of silently
serving through synthetic adapters.

With synthetic providers the module also joins the development
``SyntheticWorld``: its consumer receives the events it subscribes to, its fake
evidence store learns every registered synthetic asset, and its fakes are
exposed to the world's cross-module projections.
"""
from __future__ import annotations

from dataclasses import fields
from typing import Any

from longhao_platform.synthetic_world import world_for
from longhao_platform.types import PlatformError, Principal, Request as PlatformRequest

from .domain import ActorContext
from .http import M01Controller, create_fastapi_router
from .ports import FakeCustomerSources, FakeEvidenceStore, FakeIdentityProvider
from .repository import InMemoryRepository
from .service import CustomerIdentityApplicationService

MODULE_ID = "M01"
_SYNTHETIC_HMAC_KEY = b"m01-synthetic-platform-hmac-key-32-bytes-min!!"
_SYNTHETIC_ISSUERS = {"https://legendflow.example.invalid"}
_SYNTHETIC_AUDIENCE = "longhao-ops"


def _context_resolver(runtime: Any):
    names = {f.name for f in fields(ActorContext)}
    world = world_for(runtime)

    def resolve(request: Any) -> ActorContext:
        principal: Principal = runtime.authenticator.authenticate(
            PlatformRequest(request.method, request.url.path, dict(request.headers))
        )
        if principal.actor_type == "service":
            principal_type = "service"
        elif principal.actor_type == "customer":
            principal_type = "customer"
        else:
            principal_type = "staff"
        kwargs: dict[str, Any] = {
            "tenant_id": str(principal.tenant_id),
            "actor_id": str(principal.actor_id),
            "roles": principal.roles,
            "principal_type": principal_type,
        }
        if "customer_id" in names:
            # A signed-in member acts as the M01 customer its LegendFlow identity is linked to.
            customer = world.customer_for(str(principal.actor_id)) if world is not None else str(principal.actor_id)
            kwargs["customer_id"] = customer if principal_type == "customer" else None
        if "actor_type" in names:
            kwargs["actor_type"] = principal.actor_type
        try:
            return ActorContext(**kwargs)
        except Exception as exc:  # the module rejects this principal type (e.g. customers on staff-only modules)
            raise PlatformError(403, "PRINCIPAL_NOT_ALLOWED", "This identity type cannot use this module.") from exc

    return resolve


def register(runtime: Any) -> None:
    from .work_items import REGISTRATION_SOURCE, mount_work_items

    env = runtime.config.environment
    repository = InMemoryRepository()
    identity_provider = FakeIdentityProvider(_SYNTHETIC_ISSUERS, _SYNTHETIC_AUDIENCE)
    evidence = FakeEvidenceStore()
    # Replaced below by the composed synthetic read-model adapter once the
    # development world exists.  Keep the isolated fake for module-only tests.
    customer_sources = FakeCustomerSources()
    service = CustomerIdentityApplicationService(
        repository, identity_provider, evidence, customer_sources,
        hmac_key=_SYNTHETIC_HMAC_KEY, environment=env,
    )
    resolve = _context_resolver(runtime)
    router = create_fastapi_router(service, resolve)
    mount_work_items(router, M01Controller(service), resolve)

    world = world_for(runtime)
    if world is not None:
        from workers.tasks.customer_identity_application.consumer import M01EventConsumer
        from workers.tasks.customer_identity_application.tasks import LegendFlowCorrectionWorker, LocalLegendFlowCorrectionAdapter
        from modules.profile import SyntheticCustomer360Sources

        customer_sources = SyntheticCustomer360Sources(world)
        service.customer_sources = customer_sources
        correction_adapter = LocalLegendFlowCorrectionAdapter()
        correction_worker = LegendFlowCorrectionWorker(repository, correction_adapter)

        world.bind(
            MODULE_ID,
            repository,
            consumer=M01EventConsumer(repository),
            evidence_sink=lambda tenant, asset_id, record: evidence.add(
                tenant, asset_id, record.customer_id, sha256=record.sha256,
            ),
            service=service,
            identity_provider=identity_provider,
            customer_sources=customer_sources,
            correction_adapter=correction_adapter,
        )
        world.add_worker("M01.legendflow_correction", lambda: correction_worker.run_once("dev-world"))
    runtime.include_router(router)
    runtime.register_work_item_source(REGISTRATION_SOURCE)
