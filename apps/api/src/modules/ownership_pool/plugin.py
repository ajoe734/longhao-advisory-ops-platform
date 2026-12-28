"""M11 discovery for a configured host or an explicit SyntheticWorld.

``runtime.m11_host`` supplies one PostgreSQL repository per served tenant plus
trusted ports. The InMemory repository and fake ports exist only behind
explicit synthetic providers in development/test. Every other combination,
including an unavailable database, raises before a router is published; there is
no fallback between the two modes.

With synthetic providers the module also joins the development
``SyntheticWorld``: its consumer receives the events it subscribes to, its fake
evidence store learns every registered synthetic asset, and its fakes are
exposed to the world's cross-module projections.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping

from longhao_platform.synthetic_world import world_for
from longhao_platform.types import PlatformError, Principal, Request as PlatformRequest

from .domain import ActorContext, DomainError, ValidationError
from .http import create_fastapi_router
from .ports import EvidencePort, RestrictionPort
from .postgres_repository import PostgresRepository
from .service import OwnershipPoolService

MODULE_ID = "M11"


def _trusted(port: Any, *methods: str) -> None:
    if getattr(port, "is_fake", None) is not False or not all(
        callable(getattr(port, method, None)) for method in methods
    ):
        raise RuntimeError("M11 host requires explicitly trusted adapters")


@dataclass(frozen=True)
class M11Host:
    """Trusted composition; each repository is already bound to its own tenant."""

    repositories: tuple[PostgresRepository, ...]
    evidence: EvidencePort
    restriction: RestrictionPort

    def consumer_for(self, runtime, tenant_id: str, termination_source):
        """Build a tenant-specific worker without granting M11 contract read access."""
        from workers.tasks.ownership_pool.consumer import M11EventConsumer

        self.validate(runtime)
        _trusted(termination_source, "verify_termination")
        repository = next((r for r in self.repositories if r.tenant_id == tenant_id), None)
        if repository is None or getattr(termination_source, "tenant_id", None) != tenant_id:
            raise RuntimeError("M11 termination source tenant mismatch")
        return M11EventConsumer(repository, self.restriction, verify_termination=termination_source.verify_termination)

    def validate(self, runtime: Any) -> None:
        from longhao_platform.app import SyntheticAuthenticator

        if type(self.repositories) is not tuple or not self.repositories or any(
            type(repository) is not PostgresRepository or repository.synthetic_only for repository in self.repositories
        ):
            raise RuntimeError("M11 host requires PostgreSQL with trusted claim protection")
        if len({repository.tenant_id for repository in self.repositories}) != len(self.repositories):
            raise RuntimeError("M11 host requires exactly one repository per tenant")
        _trusted(getattr(runtime, "authenticator", None), "authenticate")
        if isinstance(getattr(runtime, "base_authenticator", None), SyntheticAuthenticator):
            raise RuntimeError("M11 host requires a verified authenticator")
        _trusted(self.evidence, "exists")
        _trusted(self.restriction, "is_restricted")
        for repository in self.repositories:
            _trusted(repository.protection, "seal", "unseal")
            try:
                repository.read(lambda state: None)
            except DomainError:
                raise RuntimeError("M11 host PostgreSQL is unavailable") from None


class _TenantServices:
    """Sends each operation to the service bound to the verified caller's tenant."""

    def __init__(self, services: Mapping[str, OwnershipPoolService]) -> None:
        self._services = services

    def __getattr__(self, operation: str) -> Any:
        def call(context: ActorContext, *args: Any, **kwargs: Any) -> Any:
            return getattr(self._services[context.tenant_id], operation)(context, *args, **kwargs)

        return call


def _context_resolver(runtime: Any, tenants: frozenset[str] | None = None):
    """``tenants`` limits a configured host to the tenants it has storage for."""

    def resolve(request: Any) -> ActorContext:
        principal: Principal = runtime.authenticator.authenticate(
            PlatformRequest(request.method, request.url.path, dict(request.headers))
        )
        if not principal.enabled or (tenants is not None and str(principal.tenant_id) not in tenants):
            raise PlatformError(403, "PRINCIPAL_NOT_ALLOWED")
        try:
            return ActorContext(
                tenant_id=str(principal.tenant_id), actor_id=str(principal.actor_id), roles=principal.roles,
                principal_type="staff" if principal.actor_type == "human" else principal.actor_type,
            )
        except ValidationError as exc:  # M11 has no customer-facing operation
            raise PlatformError(403, "PRINCIPAL_NOT_ALLOWED", "This identity type cannot use this module.") from exc

    return resolve


def _synthetic(runtime: Any) -> OwnershipPoolService:
    from .ports import FakeEvidencePort, FakeRestrictionPort
    from .repository import InMemoryRepository

    world = world_for(runtime)
    if world is None:
        raise RuntimeError("M11 synthetic world unavailable")
    from workers.tasks.ownership_pool.consumer import M11EventConsumer

    def verify_termination(envelope):
        verify = world.service("M02", "verify_termination")
        return verify is not None and verify(envelope)

    repository = InMemoryRepository()
    evidence = FakeEvidencePort()
    restriction = FakeRestrictionPort()
    service = OwnershipPoolService(repository, evidence, restriction, environment=runtime.config.environment)
    world.bind(
        MODULE_ID,
        repository,
        consumer=M11EventConsumer(repository, restriction, verify_termination=verify_termination),
        evidence_sink=lambda tenant, asset_id, record: evidence.register(tenant, asset_id),
        service=service,
        restriction=restriction,
    )
    return service


def register(runtime: Any) -> None:
    env = getattr(runtime.config, "environment", None)
    synthetic = getattr(runtime.config, "synthetic_providers", None)
    host = getattr(runtime, "m11_host", None)
    if synthetic is True and env in {"test", "development"} and host is None:
        service, tenants = _synthetic(runtime), None
    elif synthetic is False and env in {"test", "development", "production"} and type(host) is M11Host:
        host.validate(runtime)
        services = {
            repository.tenant_id: OwnershipPoolService(repository, host.evidence, host.restriction, environment=env)
            for repository in host.repositories
        }
        service, tenants = _TenantServices(services), frozenset(services)
    else:
        raise RuntimeError("M11 requires an explicit provider mode and matching host configuration")
    runtime.include_router(create_fastapi_router(service, _context_resolver(runtime, tenants)))
