"""S13.2 authorized reads and optional trial persistence. The trusted host supplies identity and the assessment service."""
from __future__ import annotations

from datetime import UTC
from decimal import Decimal
import re
from uuid import UUID

from fastapi import APIRouter, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse

from longhao_platform.app import Authenticator
from longhao_platform.store import IDEMPOTENCY_PATTERN
from longhao_platform.types import PlatformError, Request as PlatformRequest

from .assessment import Forecast
from .assessment_service import AssessmentRead, AssessmentService
from .http import _correlation, _references, _required


def _revision(request: Request) -> str:
    values = request.headers.getlist("if-match")
    if not values:
        raise PlatformError(428, "ASSESSMENT_REVISION_REQUIRED")
    if len(values) != 1 or not re.fullmatch(r'"[A-Za-z0-9._:-]{1,128}"', values[0]):
        raise PlatformError(422, "INVALID_ASSESSMENT_REVISION")
    return values[0][1:-1]


def _decimal(value: Decimal | None) -> str | None:
    if value is None:
        return None
    # A compact exponent can survive assess when a forecast is incomplete.
    # Bound implicit padding before rendering. The view accepts unsigned input zeros.
    if value.is_zero():
        return "0" if value.adjusted() < -1_000_000 else format(value.copy_abs(), "f")
    if value.adjusted() < -1_000_001:
        raise PlatformError(503, "INVALID_ASSESSMENT_SOURCE")
    return format(value, "f")


def _forecast(forecast: Forecast) -> dict:
    scenario = forecast.scenario
    return {
        "scenario": {
            "start": scenario.start.isoformat(), "end": scenario.end.isoformat(),
            "currency": scenario.currency, "fixed_fee": _decimal(scenario.fixed_fee),
            "retention_probability": _decimal(scenario.retention_probability),
            "costs": [{"ref": row.ref, "kind": row.kind, "amount": _decimal(row.amount)}
                      for row in scenario.costs],
            "allocation_basis": scenario.allocation_basis, "assumptions_version": scenario.assumptions_version,
        },
        "expected_contribution": _decimal(forecast.expected_contribution),
        "missing_inputs": forecast.missing_inputs,
    }


def _response(read: AssessmentRead, saved: dict) -> JSONResponse:
    grant, result = read.grant, read.result
    headers = {"Cache-Control": "no-store", "ETag": f'"{grant.revision}"'}
    if result is None:
        return JSONResponse({"kind": "unknown"}, headers=headers)
    # Project only the view's fields. Never serialize the grant, principal or source object.
    return JSONResponse({
        **saved, "kind": "authorized", "case_id": str(grant.ref.case_id), "identity_scope": grant.identity_scope,
        "revision": grant.revision, "source_version": grant.ref.source_version,
        "result": {
            "mode": result.mode, "policy_version": result.policy_version,
            "original": _forecast(result.original), "proposal": _forecast(result.proposal),
            "delta": _decimal(result.delta),
            "evidence": {
                "source": result.evidence.source, "purpose": result.evidence.purpose,
                "as_of": result.evidence.as_of.astimezone(UTC).isoformat().replace("+00:00", "Z"),
            },
        },
    }, headers=headers)


def create_assessment_router(authenticator: Authenticator | None, service: AssessmentService | None) -> APIRouter:
    router = APIRouter(prefix="/pricing/opportunities", tags=["M02"])

    def authenticate(identity: PlatformRequest):
        if authenticator is None:
            raise PlatformError(503, "ASSESSMENT_AUTHORITY_UNAVAILABLE")
        try:
            return authenticator.authenticate(identity)
        except PlatformError:
            raise
        except Exception:
            raise PlatformError(503, "ASSESSMENT_AUTHORITY_UNAVAILABLE") from None

    @router.get("/{opportunity_id}/assessment", operation_id="read_pricing_assessment")
    async def read(request: Request, opportunity_id: str):
        if len(request.headers.getlist("authorization")) > 1:
            raise PlatformError(401, "AUTHENTICATION_REQUIRED")
        identity = PlatformRequest(request.method, request.url.path, dict(request.headers))
        actor = await run_in_threadpool(authenticate, identity)
        if service is None:
            raise PlatformError(503, "ASSESSMENT_AUTHORITY_UNAVAILABLE")
        if request.query_params:
            raise PlatformError(422, "INVALID_ASSESSMENT_REFERENCE")
        if request.method == "GET":
            async for chunk in request.stream():
                if chunk:
                    raise PlatformError(422, "INVALID_ASSESSMENT_REFERENCE")
        try:
            case_id = UUID(opportunity_id)
        except ValueError:
            raise PlatformError(422, "INVALID_ASSESSMENT_REFERENCE") from None
        if str(case_id) != opportunity_id:
            raise PlatformError(422, "INVALID_ASSESSMENT_REFERENCE")
        revision = _revision(request)

        try:
            if request.method == "POST":
                key = _required(request, "idempotency-key")
                payload = await _references(request, {"choice", "version"})
                if (not IDEMPOTENCY_PATTERN.fullmatch(key)
                        or not re.fullmatch(r"0|[1-9][0-9]{0,9}", payload["version"])):
                    raise PlatformError(422, "INVALID_ASSESSMENT_REFERENCE")
                saved, replay = await run_in_threadpool(service.save, actor, case_id, revision, key,
                                                        int(payload["version"]), payload["choice"],
                                                        lambda: authenticate(identity), _correlation(request))
                return JSONResponse({"version": saved, "choice": payload["choice"]},
                                    headers={"Cache-Control": "no-store", "Idempotency-Replayed": str(replay).lower()})

            def resolve():
                reply = service.read(actor, case_id, expected_revision=revision)
                try:
                    response = _response(reply, service.saved(reply))
                except (ValueError, OverflowError, TypeError):
                    raise PlatformError(503, "INVALID_ASSESSMENT_SOURCE") from None
                # Also discard the reply if the issuer or current staff projection changed during I/O.
                if authenticate(identity) != actor:
                    raise PlatformError(403, "ASSESSMENT_ACCESS_DENIED")
                return response

            return await run_in_threadpool(resolve)

        except PlatformError as exc:
            if (exc.code == "ASSESSMENT_PURPOSE_RESTRICTED"
                    and await run_in_threadpool(authenticate, identity) != actor):
                raise PlatformError(403, "ASSESSMENT_ACCESS_DENIED") from None
            raise

    if service and service.writable:
        router.add_api_route("/{opportunity_id}/assessment", read, methods=["POST"], operation_id="save_pricing_assessment")
    return router
