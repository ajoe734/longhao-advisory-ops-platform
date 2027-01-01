"""``longhao_platform.app.PlatformRuntime.discover_modules()`` registration hook.

Wires this module's InMemory repository and its own fake/synthetic adapters
(the same composition used by tests/modules/contracts_entitlements). The service's own
environment guard rejects fake ports outside local/development/test, so in
production module discovery reports M02 as broken instead of silently
serving through synthetic adapters.

With synthetic providers the module also joins the development
``SyntheticWorld``: its consumer receives the events it subscribes to, its fake
evidence store learns every registered synthetic asset, and its fakes are
exposed to the world's cross-module projections.
"""
from __future__ import annotations

from dataclasses import fields
from typing import Any

from longhao_platform.synthetic_identities import PERSONAS_BY_KEY
from longhao_platform.synthetic_world import world_for
from longhao_platform.types import PlatformError, Principal, Request as PlatformRequest

from .customer_data import M01CustomerData
from .domain import ActorContext
from .http import create_fastapi_router
from .ports import (
    FakeApplicationSource,
    FakeEvidenceStore,
    FakeGateDirectory,
    FakePaymentDirectory,
    FakeRegistrationItems,
    FakeSignatureProvider,
    FakeWebhookVerifier,
)
from .repository import InMemoryRepository
from .service import ContractsEntitlementsService

MODULE_ID = "M02"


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
    repository = InMemoryRepository()
    gates = FakeGateDirectory()
    payments = FakePaymentDirectory()
    world = world_for(runtime)
    if world is None:
        applications = FakeApplicationSource()
        customer_data = FakeRegistrationItems()
    else:
        from longhao_platform.synthetic_projections import current_application_snapshot

        applications = FakeApplicationSource(lambda tenant, app: current_application_snapshot(world, tenant, app))
        customer_data = M01CustomerData(
            lambda: world.service("M01", "service"), str(PERSONAS_BY_KEY["entitlement-service"].id), is_fake=True)
    evidence = FakeEvidenceStore()
    webhook = FakeWebhookVerifier()
    service = ContractsEntitlementsService(
        repository, applications, gates.kyc_port(), gates.suitability_port(), gates.clearance_port(),
        payments, FakeSignatureProvider(), evidence, customer_data, environment=env, service_capabilities=runtime.service_capabilities,
    )
    if world is not None and env != "production":
        def directory(tenant: str):
            for persona in PERSONAS_BY_KEY.values():
                principal = persona.principal()
                if principal.actor_type == "human" and str(principal.tenant_id) == tenant:
                    yield ActorContext(tenant, str(principal.actor_id), principal.roles)
        service.acceptance_directory = directory
    router = create_fastapi_router(service, webhook, _context_resolver(runtime))

    if world is not None:
        payments.not_required.add((world.tenant_id, "payment-not-required-v1"))
        from modules.member_portfolio.http import create_router as create_member_portfolio_router
        from modules.member_portfolio.ports import MemberPortfolioBindingReader
        from modules.member_portfolio.service import MemberPortfolioService
        from modules.member_portfolio.synthetic import SyntheticMemberEligibility, SyntheticMemberInputs
        from workers.tasks.contracts_entitlements.consumer import M02EventConsumer

        member_inputs = SyntheticMemberInputs()
        member_portfolios = MemberPortfolioService(runtime, SyntheticMemberEligibility(world), member_inputs)
        runtime.include_router(create_member_portfolio_router(runtime, member_portfolios))

        from .termination_evidence import termination_before_effect

        world.bind(
            MODULE_ID,
            repository,
            consumer=M02EventConsumer(repository),
            verify_termination=lambda event: termination_before_effect(repository, world.tenant_id, event),
            evidence_sink=lambda tenant, asset_id, record: evidence.add(
                tenant, asset_id, customer_id=record.customer_id, document_sha256=record.sha256),
            service=service,
            applications=applications,
            gates=gates,
            payments=payments,
            webhook=webhook,
            member_portfolio_binding=MemberPortfolioBindingReader(member_portfolios.lookup_binding),
            member_portfolio_inputs=member_inputs,
        )
        from workers.tasks.contracts_entitlements.tasks import (
            CompanyReturnWorker, DueStartWorker, DueTerminationWorker, EntitlementRecheckWorker,
        )

        due_termination = DueTerminationWorker(repository, service)
        world.add_worker("M02.due_termination", due_termination.run_once)
        recheck = EntitlementRecheckWorker(repository, service)
        world.add_worker("M02.entitlement_recheck", lambda: recheck.run_once("dev-world"))
        company_return = CompanyReturnWorker(repository, customer_data, clock=lambda: service._clock())
        world.add_worker("M02.company_return", lambda: company_return.run_once("dev-world"))
        due_start = DueStartWorker(repository, service)
        world.add_worker("M02.due_start", due_start.run_once)
    runtime.include_router(router)
