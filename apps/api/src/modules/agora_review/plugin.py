"""``longhao_platform.app.PlatformRuntime.discover_modules()`` registration hook.

Only the explicit synthetic mode of development and test wires this module's
InMemory repository and its fake adapters. Every other configuration goes
through ``composition.register_configured``, which needs a trusted
``runtime.agora_review_host``; without one module discovery reports M06 as
broken and none of its routes are served.

In synthetic mode the module also joins the development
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
from .http import create_fastapi_router
from .ports import FakeArtifactDiff, FakeServant, StaticWebhookSecretStore
from .repository import InMemoryRepository
from .service import AgoraReviewService

MODULE_ID = "M06"
_SYNTHETIC_WEBHOOK_KEY_ID = "servant-webhook-integration-key-01"
_SYNTHETIC_WEBHOOK_SECRET = b"m06-synthetic-webhook-secret-32-bytes-minimum!!"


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
    config = runtime.config
    if config.synthetic_providers is not True or config.environment not in {"development", "test"}:
        # The PostgreSQL driver is only needed here.
        from .composition import register_configured

        register_configured(runtime)
    elif getattr(runtime, "agora_review_host", None) is not None:
        raise RuntimeError("M06 synthetic mode does not accept a configured host")
    else:
        _register_synthetic(runtime)


def _register_synthetic(runtime: Any) -> None:
    repository = InMemoryRepository()
    servant = FakeServant()
    diff = FakeArtifactDiff()

    def assignee_denial(case: Any, assignee_id: str) -> str | None:
        # Research routes are composed after module discovery.
        research = getattr(runtime, "research_workbench", None)
        return research.assignee_denial(case, assignee_id) if research is not None else None

    service = AgoraReviewService(
        repository, servant, diff,
        StaticWebhookSecretStore({_SYNTHETIC_WEBHOOK_KEY_ID: _SYNTHETIC_WEBHOOK_SECRET}),
        environment=runtime.config.environment, assignee_denial=assignee_denial,
    )
    router = create_fastapi_router(service, _context_resolver(runtime))

    world = world_for(runtime)
    if world is not None:
        from workers.tasks.agora_review.consumer import M06EventConsumer

        world.bind(
            MODULE_ID,
            repository,
            consumer=M06EventConsumer(repository),
            evidence_sink=None,
            service=service,
            servant=servant,
            diff=diff,
        )
    runtime.include_router(router)
