from __future__ import annotations

from dataclasses import dataclass, field
import inspect
from time import perf_counter
from typing import Any, Callable

from .domain import ActorContext, DomainError, ValidationError, new_id
from .service import ReportSignatureService, ServiceResponse
from .signing import SigningBatchChanged, SigningDesk
from .telemetry import M07Telemetry


@dataclass(frozen=True)
class ApiResponse:
    status: int
    body: dict[str, Any]
    headers: dict[str, str] = field(default_factory=dict)


_IDEMPOTENT_OPERATIONS = {
    "create_report", "create_report_version", "record_report_review", "freeze_report_version",
    "request_analyst_signature", "receive_analyst_signature", "revoke_signature",
    "query_original_signature", "request_signing_batch",
}


class M07Controller:
    """Framework-neutral HTTP adapter for all published M07 operationIds."""

    def __init__(self, service: ReportSignatureService, telemetry: M07Telemetry | None = None) -> None:
        self.service = service
        self.desk = SigningDesk(service)
        self.telemetry = telemetry or M07Telemetry()

    def handle(
        self,
        operation_id: str,
        context: ActorContext,
        *,
        body: dict[str, Any] | None = None,
        path: dict[str, str] | None = None,
        query: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
    ) -> ApiResponse:
        body = body or {}
        path = path or {}
        query = query or {}
        headers = {key.lower(): value for key, value in (headers or {}).items()}
        correlation_id = headers.get("x-correlation-id") or new_id()
        started = perf_counter()
        try:
            response = self._dispatch(operation_id, context, body, path, query, headers, correlation_id)
            response_headers = {"X-Correlation-Id": correlation_id}
            if operation_id == "preview_signing":
                response_headers["Cache-Control"] = "no-store"
            if response.etag:
                response_headers["ETag"] = response.etag
            if operation_id in _IDEMPOTENT_OPERATIONS:
                response_headers["Idempotency-Replayed"] = str(response.idempotency_replayed).lower()
            result = ApiResponse(response.status, response.data, response_headers)
            self.telemetry.observe_request(operation_id, "success", perf_counter() - started)
            # receive_analyst_signature never raises for a mismatched/invalid callback — it
            # persists a 202 "quarantined" receipt instead (UAT-M07-009 requires the frozen
            # package to survive, not a 4xx) — so the alert for a quarantined callback has to
            # fire from this success path, not the DomainError branch below.
            if operation_id == "receive_analyst_signature" and response.data.get("status") == "quarantined":
                self.telemetry.alert("receive_analyst_signature_quarantined")
            return result
        except DomainError as exc:
            field_errors = []
            if exc.field_name:
                field_errors.append({"field": exc.field_name, "code": exc.code, "message": exc.detail})
            if isinstance(exc, SigningBatchChanged):
                field_errors = [{"field": item["report_version_id"], "code": item["code"], "message": exc.detail} for item in exc.items]
            problem = {
                "type": f"https://problems.example.invalid/m07/{exc.code}",
                "title": exc.code.replace("_", " ").title(),
                "status": exc.status,
                "detail": exc.detail,
                "instance": f"urn:longhao:correlation:{correlation_id}",
                "code": exc.code,
                "correlation_id": correlation_id,
                "retryable": exc.retryable,
                "field_errors": field_errors,
                "current_version": exc.current_version,
            }
            error_headers = {"X-Correlation-Id": correlation_id, "Content-Type": "application/problem+json"}
            if exc.idempotency_replayed:
                error_headers["Idempotency-Replayed"] = "true"
            result = ApiResponse(exc.status, problem, error_headers)
            self.telemetry.observe_request(operation_id, exc.code, perf_counter() - started)
            if exc.status == 503:
                self.telemetry.dependency_failure("signature_provider")
            return result

    def _dispatch(
        self,
        operation_id: str,
        context: ActorContext,
        body: dict[str, Any],
        path: dict[str, str],
        query: dict[str, Any],
        headers: dict[str, str],
        correlation_id: str,
    ) -> ServiceResponse:
        key = headers.get("idempotency-key", "")
        version = self._if_match(headers.get("if-match"))
        if operation_id == "create_report":
            return self.service.create_report(context, body, idempotency_key=key, correlation_id=correlation_id)
        if operation_id == "get_report":
            return self.service.get_report(context, path["report_id"], correlation_id=correlation_id)
        if operation_id == "create_report_version":
            return self.service.create_report_version(context, path["report_id"], body, expected_version=version, idempotency_key=key, correlation_id=correlation_id)
        if operation_id == "list_report_versions":
            return self.service.list_report_versions(
                context,
                path["report_id"],
                cursor=query.get("cursor"),
                limit=self._limit(query.get("limit")),
                correlation_id=correlation_id,
            )
        if operation_id == "get_report_version":
            return self.service.get_report_version(context, path["report_version_id"], correlation_id=correlation_id)
        if operation_id == "record_report_review":
            return self.service.record_report_review(context, path["report_version_id"], body, expected_version=version, idempotency_key=key, correlation_id=correlation_id)
        if operation_id == "freeze_report_version":
            return self.service.freeze_report_version(context, path["report_version_id"], body, expected_version=version, idempotency_key=key, correlation_id=correlation_id)
        if operation_id == "preview_signing":
            return self.service.preview_signing(context, path["report_version_id"], body, expected_version=version)
        if operation_id == "request_analyst_signature":
            return self.service.request_analyst_signature(context, path["report_version_id"], body, expected_version=version, idempotency_key=key, correlation_id=correlation_id)
        if operation_id == "query_original_signature":
            self.service._body(body, {"signature_request_id"}, {"signature_request_id"})
            return self.desk.query_original(context, path["report_version_id"], body["signature_request_id"],
                                            idempotency_key=key, correlation_id=correlation_id)
        if operation_id == "list_signing_candidates":
            return ServiceResponse({"items": self.desk.candidates(context, path["report_version_id"])})
        if operation_id == "request_signing_batch":
            return self.desk.request_batch(context, body, idempotency_key=key, correlation_id=correlation_id)
        if operation_id == "find_signing_batch":
            return ServiceResponse(self.desk.batch_by_key(context, path["request_key"]))
        if operation_id == "get_signing_batch":
            return ServiceResponse(self.desk.batch(context, path["signing_batch_id"]))
        if operation_id == "receive_analyst_signature":
            return self.service.receive_analyst_signature(context, body, idempotency_key=key, correlation_id=correlation_id)
        if operation_id == "revoke_signature":
            return self.service.revoke_signature(context, path["signature_id"], body, expected_version=version, idempotency_key=key, correlation_id=correlation_id)
        raise ValidationError("unknown operation_id", code="operation_not_found")

    @staticmethod
    def _if_match(value: str | None) -> int | None:
        if value is None:
            return None
        if len(value) < 3 or not value.startswith('"') or not value.endswith('"') or not value[1:-1].isdigit() or int(value[1:-1]) < 1:
            raise ValidationError("If-Match must be a strong integer ETag", field_name="If-Match")
        return int(value[1:-1])

    @staticmethod
    def _limit(value: Any) -> int:
        try:
            limit = int(value) if value is not None else 50
        except (TypeError, ValueError) as exc:
            raise ValidationError("limit must be an integer", field_name="limit") from exc
        if not 1 <= limit <= 200:
            raise ValidationError("limit must be between 1 and 200", field_name="limit")
        return limit


ROUTES: tuple[tuple[str, str, str], ...] = (
    ("POST", "/reports", "create_report"),
    ("GET", "/reports/{report_id}", "get_report"),
    ("POST", "/reports/{report_id}/versions", "create_report_version"),
    ("GET", "/reports/{report_id}/versions", "list_report_versions"),
    ("GET", "/report-versions/{report_version_id}", "get_report_version"),
    ("POST", "/report-versions/{report_version_id}/reviews", "record_report_review"),
    ("POST", "/report-versions/{report_version_id}/freeze", "freeze_report_version"),
    ("POST", "/report-versions/{report_version_id}/signature", "request_analyst_signature"),
    ("POST", "/report-versions/{report_version_id}/signature-query", "query_original_signature"),
    ("GET", "/report-versions/{report_version_id}/signing-candidates", "list_signing_candidates"),
    ("POST", "/signing-batches", "request_signing_batch"),
    ("GET", "/signing-batches/by-request/{request_key}", "find_signing_batch"),
    ("GET", "/signing-batches/{signing_batch_id}", "get_signing_batch"),
    ("POST", "/webhooks/analyst-signatures", "receive_analyst_signature"),
    ("POST", "/signatures/{signature_id}/revocation", "revoke_signature"),
)


def create_fastapi_router(
    service: ReportSignatureService,
    context_resolver: Callable[[Any], ActorContext],
) -> Any:
    """Build the integration router without forcing FastAPI into this module's lockfile.

    The build steward owns shared dependencies. Importing this module and running
    domain tests therefore remains possible before FastAPI is installed.
    """

    try:
        from fastapi import APIRouter, Request
        from fastapi.responses import JSONResponse
    except ImportError as exc:  # pragma: no cover - exercised by integration composition
        raise RuntimeError("FastAPI must be supplied by the shared application build") from exc

    controller = M07Controller(service)
    router = APIRouter(tags=["M07"])

    def endpoint_for(operation_id: str, method: str) -> Callable[..., Any]:
        async def endpoint(request: Request) -> JSONResponse:
            context = context_resolver(request)
            if inspect.isawaitable(context):
                context = await context
            request_body: dict[str, Any] = {}
            if method not in {"GET", "HEAD"}:
                try:
                    request_body = await request.json()
                except Exception:  # FastAPI/Starlette raises different decode errors by version.
                    request_body = {}
            result = controller.handle(
                operation_id, context, body=request_body, path=dict(request.path_params),
                query=dict(request.query_params), headers=dict(request.headers),
            )
            return JSONResponse(result.body, status_code=result.status, headers=result.headers)

        endpoint.__name__ = operation_id
        endpoint.__annotations__ = {"request": Request, "return": JSONResponse}
        return endpoint

    for method, path, operation_id in ROUTES:
        router.add_api_route(path, endpoint_for(operation_id, method), methods=[method], operation_id=operation_id)
    # Internal proposal, separate from the published OpenAPI operation catalog.
    router.add_api_route("/report-versions/{report_version_id}/signing-preview",
                         endpoint_for("preview_signing", "POST"), methods=["POST"], include_in_schema=False)
    return router
