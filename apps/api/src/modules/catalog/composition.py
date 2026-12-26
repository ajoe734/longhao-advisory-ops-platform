"""Bind the M05 catalogue router to the platform before serving any HTTP requests."""
from __future__ import annotations

from longhao_platform.synthetic_world import existing_world

from .service import PortfolioCatalogService


def bind_catalog(runtime, service: PortfolioCatalogService) -> PortfolioCatalogService:
    env = runtime.config.environment
    if runtime.config.synthetic_providers:
        from .synthetic import SyntheticCatalogSync

        world = existing_world(runtime)
        if env not in {"test", "development"} or world is None or "M05" not in world.modules:
            raise RuntimeError("catalogue requires the synthetic M05 host")
        sync = SyntheticCatalogSync(world.tenant_id)
        catalog = PortfolioCatalogService(service.repository, environment=env, external_sync=sync)
        world.modules["M05"].services.update(catalog=catalog, catalog_sync=sync)
        return catalog

    # The M05 plugin already verified the repository and any supplied service links.
    return PortfolioCatalogService(
        service.repository, environment=env, service_links=getattr(runtime, "catalog_service_links", None),
        external_sync=runtime.catalog_external_sync,
    )
