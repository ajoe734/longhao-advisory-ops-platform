"""M07 discovery for a configured host or an explicit SyntheticWorld.

``runtime.m07_host`` is the only configured composition: one tenant's
PostgreSQL repository plus trusted adapters, all checked before a service or
router exists. Without it, registration fails and module discovery reports M07
as broken; there is no in-memory fallback.

Only the explicit synthetic mode in development or test uses the in-memory
repository and fake adapters. It also joins the ``SyntheticWorld``: its
consumer receives the events it subscribes to, its fake evidence store learns
every registered synthetic asset, and its fakes are exposed to the world's
cross-module projections.
"""
from __future__ import annotations

from dataclasses import dataclass, fields
from typing import Any, Callable

from longhao_platform.synthetic_world import world_for
from longhao_platform.types import PlatformError, Principal, Request as PlatformRequest

from .domain import ActorContext, DomainError, NotFoundError
from .http import create_fastapi_router
from .ports import (
    CandidateLineagePort,
    ObjectAssetPort,
    ReviewCaseLookupPort,
    SignatureProviderPort,
    SignerQualificationPort,
    SigningEligibilityPort,
)
from .postgres_repository import PostgresReportSignatureRepository
from .service import ReportSignatureService

MODULE_ID = "M07"


def _trusted(name: str, port: Any, *methods: str) -> None:
    if getattr(port, "is_fake", None) is not False or not all(
        callable(getattr(port, method, None)) for method in methods
    ):
        raise RuntimeError(f"M07 host requires an explicitly trusted {name}")


@dataclass(frozen=True)
class M07Host:
    """Trusted composition bound to the one tenant its repository serves."""

    repository: PostgresReportSignatureRepository
    signature_provider: SignatureProviderPort
    qualifications: SignerQualificationPort
    assets: ObjectAssetPort
    review_cases: ReviewCaseLookupPort
    candidates: CandidateLineagePort
    eligibility: SigningEligibilityPort | None = None
    report_access: Callable[..., None] | None = None

    def validate(self, runtime: Any) -> None:
        from longhao_platform.app import SyntheticAuthenticator

        if type(self.repository) is not PostgresReportSignatureRepository:
            raise RuntimeError("M07 host requires the PostgreSQL repository")
        _trusted("repository", self.repository, "atomic", "read", "snapshot")
        _trusted("signature_provider", self.signature_provider, "create_session", "lookup")
        _trusted("qualifications", self.qualifications, "verify")
        _trusted("assets", self.assets, "exists", "sha256_of", "write")
        _trusted("review_cases", self.review_cases, "exists")
        _trusted("candidates", self.candidates, "exists")
        if self.eligibility is not None:
            _trusted("eligibility", self.eligibility, "signing_denial")
        if self.report_access is not None and (
            not callable(self.report_access) or getattr(self.report_access, "is_fake", False) is not False
        ):
            raise RuntimeError("M07 host requires an explicitly trusted report_access")
        if isinstance(getattr(runtime, "base_authenticator", None), SyntheticAuthenticator):
            raise RuntimeError("M07 host requires a verified authenticator")
        _trusted("authenticator", getattr(runtime, "authenticator", None), "authenticate")
        try:
            self.repository.read(lambda state: None)
        except DomainError:
            raise RuntimeError("M07 host PostgreSQL is unavailable") from None


def _context_resolver(runtime: Any, served_tenant: str | None = None):
    names = {f.name for f in fields(ActorContext)}
    world = world_for(runtime)

    def resolve(request: Any) -> ActorContext:
        principal: Principal = runtime.authenticator.authenticate(
            PlatformRequest(request.method, request.url.path, dict(request.headers))
        )
        if not principal.enabled:
            raise PlatformError(403, "PRINCIPAL_NOT_ALLOWED", "This identity type cannot use this module.")
        if served_tenant is not None and str(principal.tenant_id) != served_tenant:
            raise PlatformError(403, "TENANT_NOT_SERVED", "This service does not serve the signed-in tenant.")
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


def _synthetic(runtime: Any) -> ReportSignatureService:
    from workers.tasks.report_signature.consumer import M07EventConsumer
    from workers.tasks.report_signature.tasks import SignatureExpiryReconciler

    from .ports import (
        FakeCandidateLineage,
        FakeObjectAssetStore,
        FakeQualificationRegistry,
        FakeReviewCaseDirectory,
        FakeSignatureProvider,
    )
    from .repository import InMemoryRepository

    world = world_for(runtime)
    if world is None:
        raise RuntimeError("M07 synthetic world unavailable")
    repository = InMemoryRepository()
    signature_provider = FakeSignatureProvider()
    qualifications = FakeQualificationRegistry()
    assets = FakeObjectAssetStore()
    review_cases = FakeReviewCaseDirectory()
    candidates = FakeCandidateLineage()

    def report_access(context, operation, case_id, report, versions, request, signer, store):
        # Research routes are composed after module discovery.
        authority = getattr(runtime, "research_workbench", None)
        if authority is None:
            raise NotFoundError("report authority unavailable")
        try:
            authority.authorize_report(context, operation, case_id, report, versions, request, signer, store)
        except PlatformError:
            raise NotFoundError("report was not found") from None

    service = ReportSignatureService(
        repository, signature_provider, qualifications, assets, review_cases, candidates,
        report_access=report_access, environment=runtime.config.environment, eligibility=getattr(runtime, "people", None),
    )
    world.bind(
        MODULE_ID,
        repository,
        consumer=M07EventConsumer(repository, tenant_id=world.tenant_id),
        evidence_sink=lambda tenant, asset_id, record: assets.add(tenant, asset_id, record.sha256),
        service=service,
        signature_provider=signature_provider,
        qualifications=qualifications,
        review_cases=review_cases,
        candidates=candidates,
    )
    expiry = SignatureExpiryReconciler(repository, signature_provider, tenant_id=world.tenant_id)
    world.add_worker("M07.signature_expiry", lambda: expiry.run_once("dev-world"))
    return service


def register(runtime: Any) -> None:
    env = getattr(runtime.config, "environment", None)
    synthetic = getattr(runtime.config, "synthetic_providers", None)
    host = getattr(runtime, "m07_host", None)
    if synthetic is True and env in {"test", "development"} and host is None:
        service = _synthetic(runtime)
        resolve = _context_resolver(runtime)
    elif synthetic is False and env in {"test", "development", "production"} and type(host) is M07Host:
        host.validate(runtime)
        service = ReportSignatureService(
            host.repository, host.signature_provider, host.qualifications,
            host.assets, host.review_cases, host.candidates,
            environment=env, eligibility=host.eligibility, report_access=host.report_access,
        )
        resolve = _context_resolver(runtime, served_tenant=host.repository.tenant_id)
    else:
        raise RuntimeError("M07 requires an explicit provider mode and matching host configuration")
    runtime.include_router(create_fastapi_router(service, resolve))
    runtime.m07_service = service
