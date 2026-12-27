"""``longhao_platform.app.PlatformRuntime.discover_modules()`` registration hook.

Wires this module's repository and its own fake/synthetic adapters (the same
composition used by tests/modules/service_cases). The service's own
environment guard rejects fake ports outside local/development/test, so in
production module discovery reports M13 as broken instead of silently
serving through synthetic adapters.

Set ``runtime.m13_repository`` to an already-constructed :class:`Repository`
(for example a shared pool-backed adapter the host manages) or
``runtime.m13_database_url`` to a PostgreSQL DSN to use
:class:`~.postgres_repository.PostgresRepository` instead of the in-memory
fake. Neither flag changes the existing production guard above: supplying
only the repository and leaving every other M13 adapter as its default fake
still raises, by design -- this registration hook does not claim M13 is
otherwise production-ready.

Set ``runtime.service_qualifications`` before registration to supply the
qualification directory. The development ``SyntheticWorld`` exposes that same
port and seeds a directory only when the host has supplied none.
"""
from __future__ import annotations

from dataclasses import fields
from datetime import datetime, timedelta, timezone
from typing import Any

from longhao_platform.synthetic_identities import PERSONAS_BY_KEY
from longhao_platform.synthetic_world import world_for
from longhao_platform.types import PlatformError, Principal, Request as PlatformRequest

from .domain import ActorContext, DependencyUnavailableError
from .fulfillment import COMPLAINT, INVESTMENT, QualifiedHandler, ServiceQualificationPort
from .http import create_fastapi_router
from .automation import LocalDraftingAssistant
from .ports import (
    FakeChannelBindings,
    FakeIntegrationKeys,
    FakeKnowledgeBase,
    FakeObjectAssetStore,
    FakeSuppressionRequests,
    FakeTechnicalResults,
    FakeContactEvidence,
    FakeRefundOutcomes,
    FakeWorkTimes,
)
from .repository import InMemoryRepository, Repository
from .service import ServiceCaseService
from .synthetic_annual_review import SyntheticAnnualReviewSource
from .synthetic_costs import SyntheticFinanceCosts
from .synthetic_fulfillment import FakeServiceQualifications, SyntheticServiceEvidence
from .synthetic_sources import SyntheticCaseSources, SyntheticRefundOutcomes, SyntheticReviewAvailability

MODULE_ID = "M13"

# Cost evidence belongs to the service supervisor only. Nobody else is given the scope.
_ROLE_SCOPES = {"service_supervisor": frozenset({"service_cost:read"})}


class _RegisteredCaseService(ServiceCaseService):
    """Validate host directory results at the registered service's lookup boundary."""

    def _qualified_handlers(self, tenant_id: str, capability: str) -> tuple[QualifiedHandler, ...]:
        # A directory can be falsey even when it can answer this lookup.
        if self.qualifications is None:
            return ()
        at = self._clock()
        try:
            handlers = self.qualifications.handlers(tenant_id, capability, at)
        except OSError as exc:
            raise DependencyUnavailableError("service qualifications are unavailable") from exc
        return tuple(row for row in handlers if row.capability == capability and row.valid_until > at)


def _context_resolver(runtime: Any):
    names = {f.name for f in fields(ActorContext)}
    world = world_for(runtime)

    def resolve(request: Any) -> ActorContext:
        principal: Principal = runtime.authenticator.authenticate(
            PlatformRequest(request.method, request.url.path, dict(request.headers))
        )
        if not principal.enabled or principal.actor_type not in {"human", "service", "customer"}:
            raise PlatformError(403, "PRINCIPAL_NOT_ALLOWED", "This identity type cannot use this module.")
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
        if principal_type == "staff":
            kwargs["scopes"] = frozenset().union(*(_ROLE_SCOPES.get(role, ()) for role in principal.roles))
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


def _resolve_repository(runtime: Any) -> Repository:
    """Explicit host injection point. Falls back to the in-memory fake, which the
    service's own production guard then rejects -- this never silently substitutes
    a durable-looking adapter the host did not actually configure.
    """
    configured = getattr(runtime, "m13_repository", None)
    if configured is not None:
        return configured
    dsn = getattr(runtime, "m13_database_url", None)
    if dsn:
        from .postgres_repository import PostgresRepository

        return PostgresRepository(dsn)
    return InMemoryRepository()


def register(runtime: Any) -> None:
    env = runtime.config.environment
    repository = _resolve_repository(runtime)
    assets = FakeObjectAssetStore()
    knowledge_base = FakeKnowledgeBase()
    channel_bindings = FakeChannelBindings()
    integration_keys = FakeIntegrationKeys()
    suppression = FakeSuppressionRequests()
    technical = FakeTechnicalResults()
    contacts = FakeContactEvidence()
    work_times = FakeWorkTimes()
    world = world_for(runtime)
    refunds = SyntheticRefundOutcomes(world) if world is not None else FakeRefundOutcomes()
    annual_source = getattr(runtime, "annual_review_source", None)
    if annual_source is None and world is not None and env in {"development", "test"}:
        annual_source = SyntheticAnnualReviewSource(world)
    finance_costs = getattr(runtime, "finance_costs", None)
    if finance_costs is None and world is not None and env in {"development", "test"}:
        finance_costs = SyntheticFinanceCosts(environment=env)
    availability = getattr(runtime, "review_availability", None)
    if availability is None and world is not None and env in {"development", "test"}:
        availability = SyntheticReviewAvailability()
    qualifications: ServiceQualificationPort | None = getattr(runtime, "service_qualifications", None)
    if qualifications is None and world is not None and env in {"development", "test"}:
        qualifications = FakeServiceQualifications()
        until = datetime.now(timezone.utc) + timedelta(days=30)
        for persona_key, capability in (
            ("analyst-signer", INVESTMENT), ("compliance-reviewer", COMPLAINT), ("service-supervisor", COMPLAINT),
        ):
            persona = PERSONAS_BY_KEY[persona_key]
            qualifications.register(world.tenant_id, QualifiedHandler(
                str(persona.id), persona.label, capability, f"synthetic-m13-{persona_key}-v1", until,
            ))
    service = _RegisteredCaseService(
        repository, assets, knowledge_base, channel_bindings, suppression,
        LocalDraftingAssistant(), integration_keys, environment=env,
        refund_outcomes=refunds, technical_results=technical, contact_evidence=contacts,
        no_response_after=timedelta(days=1) if world is not None else None,
        qualifications=qualifications,
        service_evidence=SyntheticServiceEvidence(world) if world is not None else None,
        finance_costs=finance_costs,
        annual_review_source=annual_source,
        review_availability=availability,
        sources=SyntheticCaseSources(world) if world is not None else None,
        work_times=work_times,
    )
    router = create_fastapi_router(service, _context_resolver(runtime))

    if world is not None:
        from workers.tasks.service_cases.consumer import M13EventConsumer

        world.bind(
            MODULE_ID,
            repository,
            consumer=M13EventConsumer(repository, refunds),
            refund_outcomes=refunds, technical_results=technical, contact_evidence=contacts,
            work_times=work_times,
            evidence_sink=lambda tenant, asset_id, record: assets.add(
                tenant, asset_id, record.content,
            ) if record.classification != "aml_restricted" else None,
            service=service,
            knowledge_base=knowledge_base,
            channel_bindings=channel_bindings,
            integration_keys=integration_keys,
            service_qualifications=service.qualifications,
            finance_costs=service.finance_costs,
        )
        from workers.tasks.service_cases.tasks import LocalMessagingProvider, ResponseDispatchSender, SuppressionJobRunner

        sender = ResponseDispatchSender(repository, LocalMessagingProvider())
        suppression_jobs = SuppressionJobRunner(repository, suppression)
        world.add_worker("M13.response_dispatch", lambda: sender.run_once("dev-world", tenant_id=world.tenant_id))
        world.add_worker("M13.suppression_jobs", lambda: suppression_jobs.run_once("dev-world", tenant_id=world.tenant_id))
    runtime.include_router(router)
