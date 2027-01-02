"""M09 host wiring shared by the service, FastAPI router and workers.

The host always opens PostgreSQL. Only the explicit test environment accepts
synthetic authority and channel ports. No defaults select a storage backend
from request data or switch stores after a connection error.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Callable, Protocol

from longhao_platform.types import PlatformError, Principal, Request

from .domain import ActorContext, ValidationError, require_uuid, utc_now
from .http import create_fastapi_router
from .ports import (
    ChannelProofPort,
    ChannelSendPort,
    EntitlementPort,
    HistoryAuthority,
    HistoryGrant,
    IntegrationKeyPort,
    PublicationPort,
    PublicationRecipientPort,
    ReportAccessPort,
)
from .postgres_repository import PostgresRepository
from .repository import Repository, Scope
from .service import LegendflowDeliveryService

if TYPE_CHECKING:
    from modules.crm.domain import OwnershipProjection
    from longhao_platform.app import Authenticator, PlatformRuntime
    from workers.tasks.legendflow_delivery.consumer import M09EventConsumer
    from workers.tasks.legendflow_delivery.tasks import DispatchWorker, EventPublisherPort, OutboxPublisher


def require_trusted(port: object, *methods: str) -> None:
    if getattr(port, "is_fake", None) is not False or not all(callable(getattr(port, method, None)) for method in methods):
        raise RuntimeError("M09 requires an explicitly trusted (is_fake=False) adapter")


def configured_repository(dsn: str) -> Repository:
    """Validate the supplied private DSN, connecting role and schema on startup."""
    if not dsn or not dsn.strip():
        raise RuntimeError("M09 PostgreSQL DSN is required (LONGHAO_M09_DATABASE_URL)")
    return PostgresRepository(dsn)


class CustomerBindingPort(Protocol):
    """M01 resolves the verified subject within the principal's tenant."""

    is_fake: bool

    def customer_for(self, principal: Principal) -> str | None: ...


class HistorySources(Protocol):
    """Read-only projections supplied by the host, never by request parameters."""

    is_fake: bool

    def ownership(self, tenant: str, customer: str) -> OwnershipProjection | None: ...

    def self_reports(self, context: ActorContext, customer: str) -> dict[tuple[str, str], str] | None: ...

    def supervisor_grant(self, context: ActorContext, customer: str | None) -> HistoryGrant | None: ...


@dataclass(frozen=True)
class ScopedHistoryAuthority:
    repository: Repository
    sources: HistorySources
    clock: Callable[[], datetime] = utc_now

    @property
    def is_fake(self) -> bool:
        return self.repository.is_fake is not False or self.sources.is_fake is not False

    def resolve(self, context: ActorContext, customer_id: str | None) -> HistoryGrant | None:
        if context.principal_type != "staff":
            return None
        if "delivery_supervisor" in context.roles:
            return self.sources.supervisor_grant(context, customer_id)
        if "sales" not in context.roles or not customer_id:
            return None

        tenant, now = context.tenant_id, self.clock()
        owner = self.sources.ownership(tenant, customer_id)
        if (not owner or (owner.tenant_id, owner.customer_id, owner.salesperson_id)
                != (tenant, customer_id, context.actor_id) or not owner.assignment_id
                or owner.state != "active" or owner.in_company_pool
                or not owner.effective_at or owner.effective_at > now):
            return None

        versions = self.repository.read(lambda state: {
            (row.publication_id, row.rendered_asset_id) for row in state.deliveries.values()
            if row.tenant_id == tenant and row.customer_id == customer_id and not row.is_notice
        }, scope=Scope(tenant, area="staff_list"))
        reports = self.sources.self_reports(context, customer_id)
        # Reassignment during the member lookup invalidates this page too.
        if reports is None or self.sources.ownership(tenant, customer_id) != owner:
            return None
        return HistoryGrant(
            tenant_id=tenant, actor_id=context.actor_id, role="sales", customer_id=customer_id,
            valid_until=now + timedelta(seconds=30),
            publications=tuple((pub, version, reports.get((pub, version), "unknown"))
                               for pub, version in sorted(versions)),
        )


@dataclass(frozen=True)
class M09ContextResolver:
    authenticator: Authenticator
    bindings: CustomerBindingPort

    def __post_init__(self) -> None:
        require_trusted(self.authenticator, "authenticate")
        require_trusted(self.bindings, "customer_for")

    def __call__(self, request) -> ActorContext:
        principal = self.authenticator.authenticate(Request(request.method, request.url.path, dict(request.headers)))
        if (not isinstance(principal, Principal) or principal.enabled is not True
                or principal.actor_type not in {"customer", "human", "service"}):
            raise PlatformError(403, "PRINCIPAL_NOT_ALLOWED")
        customer = None
        if principal.actor_type == "customer":
            customer = self.bindings.customer_for(principal)
            if not customer:
                raise PlatformError(403, "CUSTOMER_BINDING_REQUIRED")
        try:
            return ActorContext(
                tenant_id=require_uuid(str(principal.tenant_id), "tenant_id"),
                actor_id=require_uuid(str(principal.actor_id), "actor_id"),
                roles=principal.roles,
                principal_type="staff" if principal.actor_type == "human" else principal.actor_type,
                customer_id=require_uuid(customer, "customer_id") if customer else None,
            )
        except ValidationError as exc:
            raise PlatformError(403, "PRINCIPAL_NOT_ALLOWED") from exc


@dataclass(frozen=True)
class M09Host:
    """Everything one trusted M09 deployment needs, built once per process/tenant scope."""

    repository: Repository
    publications: PublicationPort
    recipients: PublicationRecipientPort
    entitlements: EntitlementPort
    report_access: ReportAccessPort
    channel_proof: ChannelProofPort
    channel_send: ChannelSendPort
    integration_keys: IntegrationKeyPort
    hmac_key: bytes = field(repr=False)
    publisher: "EventPublisherPort | None" = None

    clock: Callable[[], datetime] = utc_now
    history_authority: HistoryAuthority | None = None

    def _validate_repository(self, environment: str) -> None:
        if environment not in {"production", "test"}:
            raise RuntimeError("invalid M09 host environment")
        if type(self.repository) is not PostgresRepository:
            raise RuntimeError("M09Host requires PostgresRepository")
        require_trusted(self.repository, "atomic", "read")

    def service(self, *, environment: str = "production") -> LegendflowDeliveryService:
        self._validate_repository(environment)
        if not isinstance(self.hmac_key, bytes) or len(self.hmac_key) < 32:
            raise RuntimeError("M09 requires a host-supplied HMAC key")
        if environment == "production":
            require_trusted(self.publications, "get", "permits", "report_readable")
            require_trusted(getattr(self.publications, "report_eligibility", None), "resolve")
            require_trusted(self.recipients, "recipients")
            require_trusted(self.entitlements, "current")
            require_trusted(self.report_access, "content_sha256", "sign")
            require_trusted(self.channel_proof, "verify")
            require_trusted(self.channel_send, "send", "lookup")
            require_trusted(self.integration_keys, "resolve")
            if self.history_authority is not None:
                require_trusted(self.history_authority, "resolve")
        return LegendflowDeliveryService(
            self.repository,
            publications=self.publications,
            recipients=self.recipients,
            entitlements=self.entitlements,
            report_access=self.report_access,
            channel_proof=self.channel_proof,
            channel_send=self.channel_send,
            integration_keys=self.integration_keys,
            hmac_key=self.hmac_key,
            environment=environment, clock=self.clock, history_authority=self.history_authority,
        )

    def router(self, context_resolver, *, environment: str = "production"):
        """The HTTP router's only trusted-assembly entry point for a real repository."""
        if not callable(context_resolver) or (environment != "test" and type(context_resolver) is not M09ContextResolver):
            raise RuntimeError("M09 requires a server-side identity resolver")
        return create_fastapi_router(self.service(environment=environment), context_resolver)

    def consumer(self, *, tenant_id: str | None = None, environment: str = "production") -> "M09EventConsumer":
        from workers.tasks.legendflow_delivery.consumer import M09EventConsumer

        return M09EventConsumer(self.repository, self.service(environment=environment), tenant_id=tenant_id)

    def dispatch_worker(self, *, environment: str = "production") -> "DispatchWorker":
        from workers.tasks.legendflow_delivery.tasks import DispatchWorker

        return DispatchWorker(self.service(environment=environment))

    def outbox_publisher(self, *, environment: str = "production") -> "OutboxPublisher":
        from workers.tasks.legendflow_delivery.tasks import OutboxPublisher

        self._validate_repository(environment)
        if self.publisher is None:
            raise RuntimeError("M09Host.outbox_publisher requires a publisher adapter")
        if environment == "production":
            require_trusted(self.publisher, "publish", "lookup")
        return OutboxPublisher(self.repository, self.publisher)


def register_configured(runtime: PlatformRuntime) -> None:
    """Mount the configured M09 router without enabling any synthetic ports."""
    host = getattr(runtime, "m09_host", None)
    resolver = getattr(runtime, "m09_context_resolver", None)
    if (getattr(runtime.config, "synthetic_providers", None) is not False
            or getattr(runtime.config, "environment", None) not in {"production", "development", "test"}
            or type(host) is not M09Host or type(resolver) is not M09ContextResolver
            or resolver.authenticator is not runtime.authenticator):
        raise RuntimeError("M09 requires a configured host and platform identity resolver")
    if any("M09" in getattr(router, "tags", ()) for router in runtime.routers):
        raise RuntimeError("M09 router already registered")
    runtime.include_router(host.router(resolver))
