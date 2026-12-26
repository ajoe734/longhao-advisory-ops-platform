"""Bind the M05 catalogue router to the platform before serving any HTTP requests."""
from __future__ import annotations

from longhao_platform.synthetic_world import existing_world

from .service import PortfolioCatalogService


def bind_catalog(runtime, service: PortfolioCatalogService) -> PortfolioCatalogService:
    env = runtime.config.environment
    if runtime.config.synthetic_providers:
        from longhao_platform.synthetic_projections import bind_catalog_events
        from .synthetic import SyntheticCatalogSync, SyntheticServiceLinks

        world = existing_world(runtime)
        if env not in {"test", "development"} or world is None or "M05" not in world.modules:
            raise RuntimeError("catalogue requires the synthetic M05 host")
        sync = SyntheticCatalogSync(world.tenant_id)
        links = SyntheticServiceLinks(world.tenant_id, runtime.people, runtime.catalog_scopes)
        catalog = PortfolioCatalogService(service.repository, environment=env, external_sync=sync, service_links=links)
        world.modules["M05"].services.update(catalog=catalog, catalog_sync=sync, catalog_service_links=links)
        bind_catalog_events(world, runtime.catalog)
        return catalog

    # The M05 plugin already verified the repository and any supplied service links.
    return PortfolioCatalogService(
        service.repository, environment=env, service_links=getattr(runtime, "catalog_service_links", None),
        external_sync=runtime.catalog_external_sync,
    )


def platform_context(runtime):
    """Resolve interactive callers once, through the current issuer and People policy."""
    from longhao_platform.types import PlatformError, Request
    from modules.pantheon_intake.domain import ActorContext

    world = existing_world(runtime)
    tenant_id = world.tenant_id if runtime.config.synthetic_providers else runtime.decision_host.tenant_id

    def resolve(request):
        principal = runtime.authenticator.authenticate(
            Request(request.method, request.url.path, dict(request.headers))
        )
        if (not principal.enabled or principal.actor_type not in {"human", "customer", "service"}
                or str(principal.tenant_id) != tenant_id):
            raise PlatformError(403, "PRINCIPAL_NOT_ALLOWED")
        return ActorContext(
            tenant_id=tenant_id, actor_id=str(principal.actor_id), roles=principal.roles,
            principal_type="staff" if principal.actor_type == "human" else principal.actor_type,
            scopes=runtime.catalog_scopes(principal),
        )

    return resolve
