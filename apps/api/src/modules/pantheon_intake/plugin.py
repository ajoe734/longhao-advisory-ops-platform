"""Register M05 candidate, catalogue and Decision routes as one provider mode."""
from __future__ import annotations

from threading import Lock
from typing import Any

from longhao_platform.types import PlatformError, Principal, Request as PlatformRequest
from modules.catalog import PortfolioCatalogService
from modules.catalog.http import create_fastapi_router as create_catalog_router

from .adapter import resolve_pantheon_adapter_context
from .domain import ActorContext
from .http import create_fastapi_router
from .ports import FakeWebhookSignatureVerifier, WebhookSignaturePort
from .repository import InMemoryRepository
from .service import PantheonIntakeService

MODULE_ID = "M05"
_REGISTRATION_LOCK = Lock()
#: synthetic integration key for the Pantheon webhook adapter (development only).
SYNTHETIC_PANTHEON_KEY_ID = "pantheon-integration-01"
SYNTHETIC_PANTHEON_SECRET = b"m05-synthetic-pantheon-webhook-secret-32b!!"


def _pantheon_resolver(runtime: Any, verifier: WebhookSignaturePort, tenant_id: str):
    """Bind signed ingress to the host tenant. Staff use verified platform claims."""
    def resolve(request: Any) -> Any:
        signed_ingress = {
            "/api/v1/research-candidates",
            "/api/v1/catalog/intake",
        }
        if request.method != "POST" or request.url.path not in signed_ingress:
            principal: Principal = runtime.authenticator.authenticate(
                PlatformRequest(request.method, request.url.path, dict(request.headers))
            )
            if (not principal.enabled or principal.actor_type not in {"human", "customer", "service"}
                    or str(principal.tenant_id) != tenant_id):
                raise PlatformError(403, "PRINCIPAL_NOT_ALLOWED")
            return ActorContext(
                tenant_id=tenant_id, actor_id=str(principal.actor_id), roles=principal.roles,
                principal_type="staff" if principal.actor_type == "human" else principal.actor_type,
            )

        async def integration() -> ActorContext:
            raw_body = await request.body()
            try:
                return resolve_pantheon_adapter_context(
                    verifier, tenant_id=tenant_id, method="POST", path=request.url.path,
                    headers=dict(request.headers), raw_body=raw_body,
                )
            except Exception as exc:
                raise PlatformError(401, "INTEGRATION_SIGNATURE_INVALID", "Webhook signature was not accepted.") from exc

        return integration()

    return resolve


def _register(runtime: Any) -> None:
    env = runtime.config.environment
    synthetic = getattr(runtime.config, "synthetic_providers", None)
    host = getattr(runtime, "decision_host", None)
    repository = getattr(runtime, "pantheon_repository", None)
    catalog_repository = getattr(runtime, "catalog_repository", None)
    links = getattr(runtime, "catalog_service_links", None)

    if synthetic is False and env in {"production", "development", "test"}:
        from longhao_platform.app import SyntheticAuthenticator
        from modules.decision.composition import DecisionHost, require_trusted

        if type(host) is not DecisionHost:
            raise RuntimeError("M05 requires a configured DecisionHost")
        if isinstance(getattr(runtime, "base_authenticator", None), SyntheticAuthenticator):
            raise RuntimeError("M05 requires a verified authenticator")
        require_trusted(getattr(runtime, "authenticator", None), "authenticate")
        require_trusted(repository, "atomic", "read")
        require_trusted(catalog_repository, "atomic", "read")
        if links is not None:
            require_trusted(links, "read")
        decision_router = host.router(runtime)
        verifier, tenant_id = host.verifier, host.tenant_id
    elif synthetic is True and env in {"development", "test"} and all(
        port is None for port in (host, repository, catalog_repository, links)
    ):
        from longhao_platform.synthetic_world import world_for
        from modules.catalog import CatalogRepository

        world = world_for(runtime)
        if world is None:
            raise RuntimeError("M05 synthetic world unavailable")
        repository = InMemoryRepository()
        catalog_repository = CatalogRepository()
        verifier = FakeWebhookSignatureVerifier({SYNTHETIC_PANTHEON_KEY_ID: SYNTHETIC_PANTHEON_SECRET})
        tenant_id = world.tenant_id
    else:
        raise RuntimeError("M05 requires an explicit provider mode and matching host configuration")

    # Build all three surfaces before publishing the first configured router.
    resolve = _pantheon_resolver(runtime, verifier, tenant_id)
    service = PantheonIntakeService(repository, environment=env)
    router = create_fastapi_router(service, resolve)
    catalog = PortfolioCatalogService(catalog_repository, environment=env, service_links=links)
    catalog_router = create_catalog_router(catalog, resolve)

    if synthetic:
        from modules.decision.synthetic import register as register_decision
        from workers.tasks.pantheon_intake.consumer import PantheonIntakeEventConsumer

        world.bind(
            MODULE_ID, repository, consumer=PantheonIntakeEventConsumer(repository),
            evidence_sink=None, service=service, signature_verifier=verifier,
        )
        register_decision(runtime, world, verifier, SYNTHETIC_PANTHEON_KEY_ID)
    else:
        runtime.include_router(decision_router)
    runtime.include_router(router)
    runtime.include_router(catalog_router)


def register(runtime: Any) -> None:
    # PlatformRuntime only catches reuse of the very same router instance.
    # Each M05 factory builds a fresh router, including a direct host.router().
    with _REGISTRATION_LOCK:
        if any(MODULE_ID in getattr(router, "tags", ()) for router in runtime.routers):
            raise PlatformError(500, "DUPLICATE_ROUTER")
        _register(runtime)
