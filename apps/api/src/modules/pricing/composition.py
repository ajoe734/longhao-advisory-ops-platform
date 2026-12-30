"""Opt-in M02 wiring. The host supplies the live ports before creating the app."""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from inspect import isasyncgenfunction, iscoroutinefunction
from threading import Lock

from fastapi import APIRouter

from longhao_platform.app import PlatformRuntime
from longhao_platform.types import PlatformError, utc_now

from .assessment_http import create_assessment_router
from .assessment_service import AssessmentAuthority, AssessmentService, AssessmentSource
from .commands import QuoteAuthority, QuoteCommands
from .http import create_plan_router, create_quote_router
from .repository import QuoteRepository


_COMPOSITION_LOCK = Lock()
_APPLIED = ("tenant_id", "application_id", "customer_id", "package_version_id", "preceding_contract_id",
            "service_selections")


@dataclass(frozen=True, slots=True)
class PricingServices:
    quotes: QuoteCommands
    assessments: AssessmentService


def _synchronous(value: object) -> bool:
    # Both services use their ports synchronously, including inside a write transaction.
    return callable(value) and not any(
        iscoroutinefunction(fn) or isasyncgenfunction(fn) for fn in (value, value.__call__)
    )


def _require(port: object, code: str, *methods: str) -> None:
    if isinstance(port, type) or not all(_synchronous(getattr(port, name, None)) for name in methods):
        raise PlatformError(503, code)


def compose_pricing(
    runtime: PlatformRuntime, *, quote_authority: QuoteAuthority, quote_repository: QuoteRepository,
    assessment_authority: AssessmentAuthority, assessment_source: AssessmentSource,
    plan_repository=None, plan_authority=None,
    clock: Callable[[], datetime] = utc_now, application_progress=None, delivery=None,
) -> PricingServices:
    """Install both sets of routes once. Never probe sources or select storage at startup."""
    if not isinstance(runtime, PlatformRuntime) or not _synchronous(clock):
        raise PlatformError(500, "PRICING_CONFIGURATION_INVALID")
    auth = getattr(runtime, "authenticator", None)
    _require(auth, "PRICING_AUTHENTICATOR_UNAVAILABLE", "authenticate")
    _require(quote_authority, "QUOTE_AUTHORITY_UNAVAILABLE", "scope", "fixed_terms", "current_policy",
             "plan", "sale_rights", "verified_review", "verified_receipt")
    _require(quote_repository, "QUOTE_PERSISTENCE_UNAVAILABLE", "read", "write")
    _require(assessment_authority, "ASSESSMENT_AUTHORITY_UNAVAILABLE", "current")
    _require(assessment_source, "ASSESSMENT_AUTHORITY_UNAVAILABLE", "load")

    if delivery is not None:
        _require(delivery, "QUOTE_DELIVERY_UNAVAILABLE", "send_once", "lookup")
        _require(quote_repository, "QUOTE_PERSISTENCE_UNAVAILABLE", "pending_sends")
    if application_progress is not None and not _synchronous(application_progress):
        raise PlatformError(503, "QUOTE_APPLICATION_UNAVAILABLE")

    assessed = AssessmentService(assessment_authority, assessment_source, repository=quote_repository, clock=clock)
    services = PricingServices(
        QuoteCommands(quote_repository, quote_authority, clock=clock, application_progress=application_progress,
                      delivery=delivery, assessments=assessed),
        assessed,
    )
    quotes = create_quote_router(auth, services.quotes)
    assessments = create_assessment_router(auth, services.assessments)
    router = APIRouter()
    router.include_router(quotes)
    router.include_router(assessments)
    if plan_repository is not None or plan_authority is not None:
        _require(plan_repository, "PLAN_PERSISTENCE_UNAVAILABLE", "read", "write")
        _require(plan_authority, "PLAN_AUTHORITY_UNAVAILABLE", "allowed", "decision", "content", "availability")
        router.include_router(create_plan_router(auth, plan_repository, plan_authority, clock))

    # PlatformRuntime only detects identical router objects. Reserve the runtime
    # before calling the host so concurrent or recursive installs cannot win twice.
    with _COMPOSITION_LOCK:
        if hasattr(runtime, "_pricing_router") or any(
            getattr(existing, "prefix", None) in (quotes.prefix, assessments.prefix, "/pricing/plans") for existing in runtime.routers
        ):
            raise PlatformError(500, "PRICING_ALREADY_CONFIGURED")
        runtime._pricing_router = router
    try:
        runtime.include_router(router)
    except BaseException:
        with _COMPOSITION_LOCK:
            if router in runtime.routers:
                runtime.routers.remove(router)
            del runtime._pricing_router
        raise
    return services


def subscription_progress(resolve_application, applications):
    """Resolve only a server-bound UC-04 application, never a caller-supplied application ID.

    applications.progress is the UC-04 progress. applications.records is what M01 and M02 each hold for
    it. One application only counts when both name the same owner, contract, package and service lines.
    """
    def load(snapshot):
        key = (snapshot.tenant_id, snapshot.customer_id, snapshot.opportunity_id, snapshot.quote_id, snapshot.digest)
        application_id = resolve_application(*key)
        if application_id is None:
            return None
        applied, selected = applications.records(snapshot.tenant_id, application_id)
        terms = {name: applied[name] for name in _APPLIED}
        if ((terms["tenant_id"], terms["application_id"], terms["customer_id"])
                != (snapshot.tenant_id, application_id, snapshot.customer_id)
                or terms != {name: selected[name] for name in _APPLIED}
                or type(applied["application_version"]) is not int or applied["application_version"] < 1
                # Python considers True and 1 equal. Check the stored types on both sides.
                or any(type(line["quantity"]) is not int for row in (applied, selected)
                       for line in row["service_selections"])):
            raise PlatformError(409, "QUOTE_APPLICATION_MISMATCH")
        reply = applications.progress(snapshot.tenant_id, application_id, customer=snapshot.customer_id)
        if (not isinstance(reply, dict) or reply.get("application_id") != application_id
                or type(reply.get("application_version")) is not int
                or any(reply[name] != applied[name] for name in ("application_version", "package_version_id",
                                                                 "preceding_contract_id"))
                # The progress, both records and the binding must still be about one version of one application.
                or applications.records(snapshot.tenant_id, application_id) != (applied, selected)
                or resolve_application(*key) != application_id):
            raise PlatformError(409, "QUOTE_APPLICATION_MISMATCH")
        return {**reply, "service_selections": applied["service_selections"]}
    return load
