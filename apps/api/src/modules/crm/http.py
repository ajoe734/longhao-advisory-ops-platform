from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
import inspect
from time import perf_counter
from typing import Any, Callable

from .domain import ActorContext, DependencyUnavailableError, DomainError, ValidationError, new_id
from .service import CrmService, ServiceResponse
from .telemetry import M10Telemetry
from .ux_sources import SourceCrmService


@dataclass(frozen=True)
class ApiResponse:
    status: int
    body: dict[str, Any]
    headers: dict[str, str] = field(default_factory=dict)


#: operations whose success response must echo whether the Idempotency-Key
#: request was replayed rather than newly applied.
_IDEMPOTENT_OPERATIONS = {
    "create_opportunity",
    "record_sales_activity",
    "set_next_action",
    "claim_conversion",
    "decide_conversion",
    "request_conversion_evidence",
    "review_sales_promise",
    "create_crm_suppression",
    "change_crm_source_rule",
    "generate_crm_source",
    "change_crm_source_case",
}


SOURCE_OPERATIONS = {
    "get_crm_source", "change_crm_source_rule", "generate_crm_source",
    "get_crm_source_case", "change_crm_source_case", "get_crm_source_cohorts",
}


class M10Controller:
    """Framework-neutral HTTP adapter for all published M10 operationIds."""

    def __init__(self, service: CrmService, telemetry: M10Telemetry | None = None) -> None:
        self.service = service
        self.telemetry = telemetry or M10Telemetry()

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
            if response.etag:
                response_headers["ETag"] = response.etag
            if operation_id in _IDEMPOTENT_OPERATIONS:
                response_headers["Idempotency-Replayed"] = str(response.idempotency_replayed).lower()
            result = ApiResponse(response.status, response.data, response_headers)
            self.telemetry.observe_request(operation_id, "success", perf_counter() - started)
            return result
        except DomainError as exc:
            field_errors = []
            if exc.field_name:
                field_errors.append({"field": exc.field_name, "code": exc.code, "message": exc.detail})
            problem = {
                "type": f"https://problems.example.invalid/m10/{exc.code}",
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
            result = ApiResponse(
                exc.status, problem, {"X-Correlation-Id": correlation_id, "Content-Type": "application/problem+json"}
            )
            self.telemetry.observe_request(operation_id, exc.code, perf_counter() - started)
            if exc.status == 503:
                self.telemetry.dependency_failure("crm_upstream")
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
        if operation_id == "list_crm_worklists":
            return self.service.list_crm_worklists(
                context, state_filter=query.get("state"), cursor=query.get("cursor"),
                limit=self._limit(query.get("limit")), as_of=self._as_of(query.get("as_of")), correlation_id=correlation_id,
            )
        if operation_id == "create_opportunity":
            return self.service.create_opportunity(context, body, idempotency_key=key, correlation_id=correlation_id)
        if operation_id == "list_opportunities":
            return self.service.list_opportunities(
                context, state_filter=query.get("state"), cursor=query.get("cursor"),
                limit=self._limit(query.get("limit")), as_of=self._as_of(query.get("as_of")), correlation_id=correlation_id,
            )
        if operation_id == "get_opportunity":
            return self.service.get_opportunity(context, path["opportunity_id"], correlation_id=correlation_id)
        if operation_id == "record_sales_activity":
            return self.service.record_sales_activity(
                context, path["opportunity_id"], body, expected_version=version, idempotency_key=key, correlation_id=correlation_id
            )
        if operation_id == "set_next_action":
            return self.service.set_next_action(
                context, path["opportunity_id"], body, expected_version=version, idempotency_key=key, correlation_id=correlation_id
            )
        if operation_id == "claim_conversion":
            return self.service.claim_conversion(
                context, path["opportunity_id"], body, expected_version=version, idempotency_key=key, correlation_id=correlation_id
            )
        if operation_id == "decide_conversion":
            return self.service.decide_conversion(
                context, path["conversion_id"], body, expected_version=version, idempotency_key=key, correlation_id=correlation_id
            )
        if operation_id == "request_conversion_evidence":
            return self.service.request_conversion_evidence(
                context, path["conversion_id"], body, expected_version=version, idempotency_key=key, correlation_id=correlation_id
            )
        if operation_id == "review_sales_promise":
            return self.service.review_sales_promise(
                context, path["activity_id"], body, expected_version=version, idempotency_key=key, correlation_id=correlation_id
            )
        if operation_id == "get_conversion_context":
            return self.service.get_conversion_context(context, path["opportunity_id"], correlation_id=correlation_id)
        if operation_id == "get_customer_redevelopment":
            return self.service.get_customer_redevelopment(context, path["customer_id"], correlation_id=correlation_id)
        if operation_id == "create_crm_suppression":
            return self.service.create_crm_suppression(context, body, idempotency_key=key, correlation_id=correlation_id)
        if operation_id == "get_funnel_metrics":
            return self.service.get_funnel_metrics(context, correlation_id=correlation_id)
        if operation_id not in SOURCE_OPERATIONS:
            raise ValidationError("unknown operation_id", code="operation_not_found")
        source_service = self.service
        if not isinstance(source_service, SourceCrmService):
            raise DependencyUnavailableError("CRM source policy is not configured")
        if operation_id == "get_crm_source":
            return source_service.list_source(context, path["source_code"], correlation_id=correlation_id)
        if operation_id == "change_crm_source_rule":
            return source_service.change_source_rule(
                context, path["source_code"], body, expected_version=version, key=key, correlation_id=correlation_id,
            )
        if operation_id == "generate_crm_source":
            return source_service.generate_source(
                context, path["source_code"], body, expected_version=version, key=key, correlation_id=correlation_id,
            )
        if operation_id == "get_crm_source_case":
            return source_service.get_source_case(context, path["opportunity_id"], correlation_id=correlation_id)
        if operation_id == "change_crm_source_case":
            return source_service.change_source_case(
                context, path["opportunity_id"], body, expected_version=version, key=key, correlation_id=correlation_id,
            )
        return source_service.source_cohorts(context, path["source_code"], correlation_id=correlation_id)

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
            return int(value) if value is not None else 50
        except (TypeError, ValueError) as exc:
            raise ValidationError("limit must be an integer", field_name="limit") from exc

    @staticmethod
    def _as_of(value: str | None) -> datetime | None:
        if value is None:
            return None
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
            if parsed.tzinfo is None:
                raise ValueError
            return parsed
        except (ValueError, AttributeError) as exc:
            raise ValidationError("as_of must be an RFC3339 timestamp", field_name="as_of") from exc


ROUTES: tuple[tuple[str, str, str], ...] = (
    ("GET", "/crm/worklists", "list_crm_worklists"),
    ("POST", "/crm/opportunities", "create_opportunity"),
    ("GET", "/crm/opportunities", "list_opportunities"),
    ("GET", "/crm/opportunities/{opportunity_id}", "get_opportunity"),
    ("POST", "/crm/opportunities/{opportunity_id}/activities", "record_sales_activity"),
    ("POST", "/crm/opportunities/{opportunity_id}/next-actions", "set_next_action"),
    ("POST", "/crm/opportunities/{opportunity_id}/conversion-claims", "claim_conversion"),
    ("POST", "/crm/conversions/{conversion_id}/decision", "decide_conversion"),
    ("POST", "/crm/conversions/{conversion_id}/evidence-requests", "request_conversion_evidence"),
    ("POST", "/crm/activities/{activity_id}/promise-review", "review_sales_promise"),
    ("GET", "/crm/opportunities/{opportunity_id}/conversion-context", "get_conversion_context"),
    ("GET", "/crm/customers/{customer_id}/redevelopment", "get_customer_redevelopment"),
    ("POST", "/crm/suppressions", "create_crm_suppression"),
    ("GET", "/crm/funnel-metrics", "get_funnel_metrics"),
    ("GET", "/crm/sources/{source_code}", "get_crm_source"),
    ("POST", "/crm/sources/{source_code}/rules", "change_crm_source_rule"),
    ("POST", "/crm/sources/{source_code}/generations", "generate_crm_source"),
    ("GET", "/crm/sources/{source_code}/cohorts", "get_crm_source_cohorts"),
    ("GET", "/crm/opportunities/{opportunity_id}/source-case", "get_crm_source_case"),
    ("POST", "/crm/opportunities/{opportunity_id}/source-case", "change_crm_source_case"),
)


def create_fastapi_router(
    service: CrmService,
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

    controller = M10Controller(service)
    # No prefix here: longhao_platform.http.create_app() mounts every module
    # router with app.include_router(router, prefix="/api/v1") itself.
    router = APIRouter(tags=["M10"])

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
        # Imports are intentionally local so module tests do not own the shared
        # FastAPI dependency. Replace postponed strings with the real classes
        # before FastAPI inspects the callable signature.
        endpoint.__annotations__ = {"request": Request, "return": JSONResponse}
        return endpoint

    for method, path, operation_id in ROUTES:
        router.add_api_route(path, endpoint_for(operation_id, method), methods=[method], operation_id=operation_id)
    return router
