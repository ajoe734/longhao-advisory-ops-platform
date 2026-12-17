"""``longhao_platform.app.PlatformRuntime.discover_modules()`` registration hook.

Wires this module's InMemory repository and its own fake/synthetic adapters
(the same composition used by tests/modules/aml_cft). The service's own
environment guard rejects fake ports outside local/development/test, so in
production module discovery reports M04 as broken instead of silently
serving through synthetic adapters.

The module's synthetic filing adapter is injected only when synthetic providers
are enabled in ``development`` or ``test``, and remains unconfigured otherwise.
Proposed S17.3 HTTP routes stay unpublished pending shared contract integration.

With synthetic providers the module also joins the development
``SyntheticWorld``: its consumer receives the events it subscribes to, its fake
evidence store learns every registered synthetic asset, and its fakes are
exposed to the world's cross-module projections.
"""
from __future__ import annotations

from dataclasses import fields
from typing import Any

from longhao_platform.synthetic_projections import SyntheticOriginalPaymentAccess
from longhao_platform.synthetic_world import world_for
from longhao_platform.types import PlatformError, Principal, Request as PlatformRequest

from .domain import ActorContext
from .http import create_fastapi_router
from .ports import FakeApplicationAccess, FakeEvidenceStore, FakeScreeningProvider
from .repository import InMemoryRepository
from .service import AmlCftService
from .synthetic_filing import synthetic_filing_for

MODULE_ID = "M04"


def _context_resolver(runtime: Any):
    names = {f.name for f in fields(ActorContext)}
    world = world_for(runtime)

    def resolve(request: Any) -> ActorContext:
        principal: Principal = runtime.authenticator.authenticate(
            PlatformRequest(request.method, request.url.path, dict(request.headers))
        )
        if not principal.enabled or principal.actor_type not in {"human", "customer", "service"}:
            raise PlatformError(403, "PRINCIPAL_NOT_ALLOWED", "This identity type cannot use this module.")
        principal_type = "staff" if principal.actor_type == "human" else principal.actor_type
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
    env = runtime.config.environment
    filing_provider = synthetic_filing_for(runtime.config)
    repository = InMemoryRepository()
    screening = FakeScreeningProvider()
    evidence = FakeEvidenceStore()
    applications = FakeApplicationAccess()
    world = world_for(runtime)
    service = AmlCftService(
        repository, screening, evidence, applications, environment=env,
        original_payments=SyntheticOriginalPaymentAccess(world) if world is not None else None,
        filing_provider=filing_provider,
    )
    router = create_fastapi_router(service, _context_resolver(runtime))

    if world is not None:
        from workers.tasks.aml_cft.consumer import AmlEventConsumer

        world.bind(
            MODULE_ID,
            repository,
            consumer=AmlEventConsumer(repository),
            evidence_sink=lambda tenant, asset_id, record: evidence.add(
                tenant, asset_id, restricted_preview=record.content if record.classification == "aml_restricted" else None,
            ),
            service=service,
            screening=screening,
            applications=applications,
            filing_provider=filing_provider,
        )
        from workers.tasks.aml_cft.tasks import ScreeningDispatchWorker

        dispatch = ScreeningDispatchWorker(repository, screening)
        world.add_worker("M04.screening_dispatch", lambda: dispatch.run_once("dev-world"))
    runtime.include_router(router)
