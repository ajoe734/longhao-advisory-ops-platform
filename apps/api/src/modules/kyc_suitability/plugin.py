"""M03 discovery for a configured host or an explicit SyntheticWorld."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Protocol

from longhao_platform.synthetic_world import world_for
from longhao_platform.types import PlatformError, Principal, Request as PlatformRequest
from modules.matching.domain import MatchingInputs
from modules.matching.http import router_for
from modules.matching.overdue_notice import OverdueNoticeProviderPort
from modules.matching.service import MatchingService
from modules.matching.service_impact import ContractLinkPort
from modules.matching.work_items import MATCHING_SOURCE

from .domain import ActorContext, ValidationError
from .http import create_fastapi_router
from .ports import ApplicationGatewayPort, CustomerGatewayPort
from .postgres_repository import PostgresRepository
from .service import KycSuitabilityService

MODULE_ID = "M03"


class CustomerBindings(Protocol):
    is_fake: bool

    def customer_for(self, principal: Principal) -> str | None:
        """Return the verified M01 customer for this tenant and subject."""


def _trusted(port, *methods):
    if getattr(port, "is_fake", None) is not False or not all(
        callable(getattr(port, method, None)) for method in methods
    ):
        raise RuntimeError("M03 host requires explicitly trusted adapters")


@dataclass(frozen=True)
class M03Host:
    repository: PostgresRepository
    applications: ApplicationGatewayPort
    customers: CustomerGatewayPort
    matching_inputs: MatchingInputs
    bindings: CustomerBindings
    # Without it, contract impact stays unknown and no handling can be proposed.
    contract_links: ContractLinkPort | None = None
    overdue_notice_provider: OverdueNoticeProviderPort | None = None

    def validate(self, runtime):
        from longhao_platform.app import SyntheticAuthenticator
        from modules.matching.synthetic import SyntheticMatchingInputs

        if type(self.repository) is not PostgresRepository:
            raise RuntimeError("M03 host requires PostgreSQL")
        _trusted(self.repository, "for_tenant")
        _trusted(self.repository.protection, "seal", "unseal")
        _trusted(runtime.authenticator, "authenticate")
        if isinstance(getattr(runtime, "base_authenticator", None), SyntheticAuthenticator):
            raise RuntimeError("M03 host requires a verified authenticator")
        _trusted(self.applications, "get_signed_application")
        _trusted(self.customers, "get_customer_version")
        _trusted(self.bindings, "customer_for")
        _trusted(self.matching_inputs, "read", "subscribed_portfolios")
        if isinstance(self.matching_inputs, SyntheticMatchingInputs):
            raise RuntimeError("M03 host requires configured matching inputs")
        if self.contract_links is not None:
            _trusted(self.contract_links, "read")
        if self.overdue_notice_provider is not None:
            _trusted(self.overdue_notice_provider, "send", "lookup")


def _context_resolver(runtime: Any, customer_for):
    def resolve(request: Any) -> ActorContext:
        principal: Principal = runtime.authenticator.authenticate(
            PlatformRequest(request.method, request.url.path, dict(request.headers))
        )
        if not principal.enabled or principal.actor_type not in {"human", "customer", "service"}:
            raise PlatformError(403, "PRINCIPAL_NOT_ALLOWED")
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
        except ValidationError as exc:
            raise PlatformError(403, "PRINCIPAL_NOT_ALLOWED") from exc

    return resolve


def _synthetic(runtime):
    from modules.matching.overdue_notice import FakeOverdueNoticeProvider, OverdueNoticeWorker
    from modules.matching.synthetic import SyntheticContractLinks, SyntheticMatchingInputs
    from workers.tasks.kyc_suitability.consumer import M03EventConsumer
    from workers.tasks.kyc_suitability.tasks import DocumentScanWorker, DueDiligenceWorker

    from .ports import FakeApplicationGateway, FakeCustomerGateway, FakeDocumentScanner, FakeExternalVerification
    from .repository import InMemoryRepository

    world = world_for(runtime)
    if world is None:
        raise RuntimeError("M03 synthetic world unavailable")
    repository = InMemoryRepository()
    applications = FakeApplicationGateway()
    customers = FakeCustomerGateway()
    service = KycSuitabilityService(repository, applications, customers, environment=runtime.config.environment)
    inputs = SyntheticMatchingInputs(world, repository)
    matching = MatchingService(
        repository, inputs, service_capabilities=runtime.service_capabilities, catalog=runtime.catalog,
        contract_links=SyntheticContractLinks(world),
    )
    overdue_provider = FakeOverdueNoticeProvider()
    overdue_worker = OverdueNoticeWorker(
        repository, matching, overdue_provider, catalog=runtime.catalog, clock=lambda: matching.clock(),
    )
    world.bind(
        MODULE_ID, repository, consumer=M03EventConsumer(repository), service=service,
        applications=applications, customers=customers, matching_inputs=inputs, matching=matching,
        overdue_notice_provider=overdue_provider, overdue_notice_worker=overdue_worker,
    )
    scan = DocumentScanWorker(repository, FakeDocumentScanner())
    due_diligence = DueDiligenceWorker(repository, FakeExternalVerification())
    world.add_worker("M03.document_scan", lambda: scan.run_once("dev-world"))
    world.add_worker("M03.due_diligence", lambda: due_diligence.run_once("dev-world"))

    def refresh_matching():
        subjects = repository.read(lambda state: {
            (tenant, row.customer_id) for (tenant, _), row in state.assessments.items()
        })
        matching.refresh_tracked(subjects)

    world.add_worker("M03.portfolio_matching", refresh_matching)
    world.add_worker("M03.overdue_notice_delivery", lambda: overdue_worker.run_once())
    return service, matching, overdue_worker, lambda principal: world.customer_for(str(principal.actor_id))


def register(runtime: Any) -> None:
    from modules.matching.overdue_notice import OverdueNoticeWorker

    env = getattr(runtime.config, "environment", None)
    synthetic = getattr(runtime.config, "synthetic_providers", None)
    host = getattr(runtime, "m03_host", None)
    if synthetic is True and env in {"test", "development"} and host is None:
        service, matching, overdue_worker, customer_for = _synthetic(runtime)
    elif synthetic is False and env in {"test", "development", "production"} and type(host) is M03Host:
        host.validate(runtime)
        service = KycSuitabilityService(host.repository, host.applications, host.customers, environment=env)
        matching = MatchingService(
            host.repository, host.matching_inputs, service_capabilities=runtime.service_capabilities, catalog=runtime.catalog,
            contract_links=host.contract_links,
        )
        overdue_worker = (
            OverdueNoticeWorker(host.repository, matching, host.overdue_notice_provider, catalog=runtime.catalog)
            if host.overdue_notice_provider is not None else None
        )
        customer_for = host.bindings.customer_for
    else:
        raise RuntimeError("M03 requires an explicit provider mode and matching host configuration")

    resolve = _context_resolver(runtime, customer_for)
    kyc_router = create_fastapi_router(service, resolve)
    runtime.include_router(router_for(matching, resolve))
    runtime.include_router(kyc_router)
    runtime.register_work_item_source(MATCHING_SOURCE)
    # Same service for the scheduler and UC04's server-side handoff recheck.
    runtime.m03_matching = matching
    runtime.m03_overdue_notice_worker = overdue_worker
