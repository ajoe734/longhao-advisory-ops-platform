"""M08 discovery for a configured host or an explicit SyntheticWorld.

``runtime.m08_host`` is the only configured composition: one tenant's
PostgreSQL repository plus trusted adapters, all checked before a service or
router exists. Without it, registration fails and module discovery reports M08
as broken; there is no in-memory fallback.

Only the explicit synthetic mode in development or test uses the in-memory
repository and fake adapters. It also joins the ``SyntheticWorld``: its
consumer receives the events it subscribes to, its fake evidence store learns
every registered synthetic asset, and its fakes are exposed to the world's
cross-module projections.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Protocol

from longhao_platform.synthetic_world import world_for
from longhao_platform.types import PlatformError, Principal, Request as PlatformRequest

from .domain import ActorContext, ValidationError
from .http import create_fastapi_router
from .ports import ContentAssetPort, EntitlementAudiencePort, EvidencePort, ReportBundlePort
from .postgres_repository import PostgresPublicationRepository
from .send_journal import SendJournal
from .service import PublicationService

MODULE_ID = "M08"


class CustomerBindings(Protocol):
    is_fake: bool

    def customer_for(self, principal: Principal) -> str | None:
        """Return the verified M01 customer for this tenant and subject."""


def _trusted(name: str, port: Any, *methods: str) -> None:
    if getattr(port, "is_fake", None) is not False or not all(
        callable(getattr(port, method, None)) for method in methods
    ):
        raise RuntimeError(f"M08 host requires an explicitly trusted {name}")


@dataclass(frozen=True)
class M08Host:
    """Everything M08 needs for the one tenant its repository is bound to."""

    repository: PostgresPublicationRepository
    content_assets: ContentAssetPort
    evidence: EvidencePort
    report_bundles: ReportBundlePort
    audiences: EntitlementAudiencePort
    bindings: CustomerBindings

    def validate(self, runtime: Any) -> None:
        from longhao_platform.app import SyntheticAuthenticator

        if type(self.repository) is not PostgresPublicationRepository:
            raise RuntimeError("M08 host requires the PostgreSQL repository")
        journal = getattr(self.repository, "send_journal", None)
        if type(journal) is not SendJournal or journal.is_fake is not False:
            raise RuntimeError("M08 host requires a persistent send_journal")
        _trusted("content_assets", self.content_assets, "store")
        _trusted("evidence", self.evidence, "exists")
        _trusted("report_bundles", self.report_bundles, "verify")
        _trusted("audiences", self.audiences, "resolve")
        _trusted("bindings", self.bindings, "customer_for")
        if isinstance(getattr(runtime, "base_authenticator", None), SyntheticAuthenticator):
            raise RuntimeError("M08 host requires a verified authenticator")
        _trusted("authenticator", runtime.authenticator, "authenticate")


def _context_resolver(runtime: Any, customer_for, served_tenant: str | None = None):
    def resolve(request: Any) -> ActorContext:
        principal: Principal = runtime.authenticator.authenticate(
            PlatformRequest(request.method, request.url.path, dict(request.headers))
        )
        if not principal.enabled or principal.actor_type not in {"human", "customer", "service"}:
            raise PlatformError(403, "PRINCIPAL_NOT_ALLOWED", "This identity type cannot use this module.")
        if served_tenant is not None and str(principal.tenant_id) != served_tenant:
            # Refused here so no adapter is ever called for a tenant this host does not store.
            raise PlatformError(403, "TENANT_NOT_SERVED", "This service does not serve the signed-in tenant.")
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
        except ValidationError as exc:  # M08 routes are staff and service only, even for a bound customer.
            raise PlatformError(403, "PRINCIPAL_NOT_ALLOWED", "This identity type cannot use this module.") from exc

    return resolve


def _synthetic(runtime: Any):
    from .ports import (
        FakeContentAssetStore,
        FakeEntitlementAudienceRegistry,
        FakeEvidenceStore,
        FakeReportBundleRegistry,
    )
    from .repository import InMemoryRepository

    world = world_for(runtime)
    if world is None:
        raise RuntimeError("M08 synthetic world unavailable")
    from workers.tasks.publication.consumer import M08EventConsumer
    from workers.tasks.publication.tasks import PublicationWorker

    repository = InMemoryRepository()
    evidence = FakeEvidenceStore()
    report_bundles = FakeReportBundleRegistry()
    audiences = FakeEntitlementAudienceRegistry()
    service = PublicationService(
        repository, FakeContentAssetStore(), evidence, report_bundles, audiences,
        environment=runtime.config.environment,
    )
    world.bind(
        MODULE_ID,
        repository,
        consumer=M08EventConsumer(service),
        evidence_sink=lambda tenant, asset_id, record: evidence.add(tenant, asset_id),
        service=service,
        report_bundles=report_bundles,
        audiences=audiences,
    )
    publisher = PublicationWorker(service)
    world.add_worker("M08.publication", lambda: publisher.run_once("dev-world"))
    # A signed-in member acts as the M01 customer its LegendFlow identity is linked to.
    return service, lambda principal: world.customer_for(str(principal.actor_id))


def register(runtime: Any) -> None:
    env = getattr(runtime.config, "environment", None)
    synthetic = getattr(runtime.config, "synthetic_providers", None)
    host = getattr(runtime, "m08_host", None)
    if synthetic is True and env in {"test", "development"} and host is None:
        service, customer_for = _synthetic(runtime)
        resolve = _context_resolver(runtime, customer_for)
    elif synthetic is False and env in {"test", "development", "production"} and type(host) is M08Host:
        host.validate(runtime)
        service = PublicationService(
            host.repository, host.content_assets, host.evidence, host.report_bundles, host.audiences, environment=env,
        )
        resolve = _context_resolver(runtime, host.bindings.customer_for, host.repository.tenant_id)
    else:
        raise RuntimeError("M08 requires an explicit provider mode and matching host configuration")

    runtime.include_router(create_fastapi_router(service, resolve))
    # Same service for the event consumer and publication worker of a configured deployment.
    runtime.m08_publication = service
