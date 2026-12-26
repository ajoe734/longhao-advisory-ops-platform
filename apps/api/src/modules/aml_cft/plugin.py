"""Native M04 registration. Only synthetic test harnesses may use the in-memory fixture."""
from __future__ import annotations

from dataclasses import dataclass, fields
import os
from typing import Any

from longhao_platform.synthetic_projections import SyntheticOriginalPaymentAccess
from longhao_platform.synthetic_world import world_for
from longhao_platform.types import PlatformError, Principal, Request as PlatformRequest

from .domain import ActorContext
from .http import create_fastapi_router
from .ports import (
    ApplicationAccessPort, EvidencePort, FakeApplicationAccess, FakeEvidenceStore, FakeScreeningProvider,
    FilingProviderPort, OriginalPaymentPort, ScreeningProviderPort,
)
from .repository import InMemoryRepository, RestrictedArchive, configured_repository
from .service import AmlCftService
from .synthetic_filing import synthetic_filing_for

MODULE_ID = "M04"


def _context_resolver(runtime: Any):
    names = {f.name for f in fields(ActorContext)}
    world = world_for(runtime)

    def resolve(request: Any) -> ActorContext:
        principal: Principal = runtime.authenticator.authenticate(
            PlatformRequest(request.method, request.url.path, dict(request.headers))
        )
        if not principal.enabled or principal.actor_type not in {"human", "customer", "service"}:
            raise PlatformError(403, "PRINCIPAL_NOT_ALLOWED", "This identity type cannot use this module.")
        principal_type = "staff" if principal.actor_type == "human" else principal.actor_type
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


@dataclass(frozen=True)
class AmlAdapters:
    archive: RestrictedArchive
    screening: ScreeningProviderPort
    evidence: EvidencePort
    applications: ApplicationAccessPort
    original_payments: OriginalPaymentPort | None = None
    filing_provider: FilingProviderPort | None = None


def register(runtime: Any) -> None:
    from longhao_platform.app import SyntheticAuthenticator

    adapters: AmlAdapters | None = getattr(runtime, "aml_adapters", None)
    env = runtime.config.environment
    filing_provider = synthetic_filing_for(runtime.config)
    harness = env == "test" or (
        env == "development" and (
            filing_provider is not None or isinstance(getattr(runtime, "base_authenticator", None), SyntheticAuthenticator)
        )
    )
    if harness and adapters is None and "LONGHAO_M04_DATABASE_URL" not in os.environ:
        world = world_for(runtime)
        repository = InMemoryRepository()
        screening = FakeScreeningProvider()
        evidence = FakeEvidenceStore()
        applications = FakeApplicationAccess()
        payments = SyntheticOriginalPaymentAccess(world) if world is not None else None
    else:
        if runtime.config.synthetic_providers is not False:
            raise RuntimeError("M04 persistent composition requires synthetic world disabled")
        repository = configured_repository(getattr(adapters, "archive", None), environment=env)
        if env == "production" and isinstance(getattr(runtime, "base_authenticator", None), SyntheticAuthenticator):
            raise RuntimeError("M04 requires a verified production authenticator")
        if not adapters or not all((
            callable(getattr(adapters.screening, "start", None)),
            all(callable(getattr(adapters.evidence, method, None))
                for method in ("exists", "restricted_preview", "restricted_sha256")),
            all(callable(getattr(adapters.applications, method, None))
                for method in ("customer_for", "application_ids")),
        )):
            raise RuntimeError("M04 screening, evidence and application access required")
        screening, evidence, applications = adapters.screening, adapters.evidence, adapters.applications
        payments, filing_provider = adapters.original_payments, adapters.filing_provider
        world = None
    service = AmlCftService(
        repository, screening, evidence, applications, environment=env,
        original_payments=payments,
        filing_provider=filing_provider,
    )
    router = create_fastapi_router(service, _context_resolver(runtime))

    if world is not None:
        from workers.tasks.aml_cft.consumer import AmlEventConsumer

        world.bind(
            MODULE_ID,
            repository,
            consumer=AmlEventConsumer(repository),
            evidence_sink=lambda tenant, asset_id, record: evidence.add(
                tenant, asset_id, restricted_preview=record.content if record.classification == "aml_restricted" else None,
            ),
            service=service,
            screening=screening,
            applications=applications,
            filing_provider=filing_provider,
        )
        from workers.tasks.aml_cft.tasks import ReviewDueWorker, ScreeningDispatchWorker

        dispatch = ScreeningDispatchWorker(repository, screening)
        world.add_worker("M04.screening_dispatch", lambda: dispatch.run_once("dev-world"))
        world.add_worker("M04.review_due", ReviewDueWorker(repository).run_once)
    runtime.include_router(router)
