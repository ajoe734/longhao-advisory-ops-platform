"""``longhao_platform.app.PlatformRuntime.discover_modules()`` registration hook.

Wires this module's InMemory repository and its own fake/synthetic adapters
(the same composition used by tests/modules/crm). The service's own
environment guard rejects fake ports outside local/development/test, so in
production module discovery reports M10 as broken instead of silently
serving through synthetic adapters.

With synthetic providers the module also joins the development
``SyntheticWorld``: its consumer receives the events it subscribes to, its fake
evidence store learns every registered synthetic asset, and its fakes are
exposed to the world's cross-module projections.
"""
from __future__ import annotations

from dataclasses import fields
import os
from pathlib import Path
from typing import Any

from longhao_platform.synthetic_world import world_for
from longhao_platform.types import PlatformError, Principal, Request as PlatformRequest

from .domain import ActorContext, utc_now
from .http import create_fastapi_router
from .ports import FakeEvidencePort
from .repository import InMemoryRepository, SqliteRepository
from .synthetic_sources import SyntheticSourceInputs
from .ux_sources import SourceCrmService

MODULE_ID = "M10"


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
    env = runtime.config.environment
    durable_state_path = os.environ.get("LONGHAO_M10_STATE_PATH")
    if durable_state_path:
        if env not in {"development", "test"}:
            raise PlatformError(500, "M10_DURABLE_STATE_PATH_FORBIDDEN")
        repository = SqliteRepository(Path(durable_state_path))
    else:
        repository = InMemoryRepository()
    evidence = FakeEvidencePort()
    world = world_for(runtime)
    inputs = SyntheticSourceInputs(world, utc_now()) if world is not None else None
    service = SourceCrmService(repository, evidence, environment=env, source_inputs=inputs)
    router = create_fastapi_router(service, _context_resolver(runtime))

    if world is not None:
        from workers.tasks.crm.consumer import M10EventConsumer

        world.bind(
            MODULE_ID,
            repository,
            consumer=M10EventConsumer(repository, service),
            evidence_sink=lambda tenant, asset_id, record: evidence.register(tenant, asset_id),
            service=service,

        )
        from workers.tasks.crm.tasks import WorklistSweepWorker

        sweep = WorklistSweepWorker(service)
        world.add_worker("M10.worklist_sweep", lambda: sweep.run_once([world.tenant_id]))
    runtime.include_router(router)
