from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime
import inspect
import json
from time import perf_counter
from typing import Any, Callable, NoReturn

from .domain import ActorContext, DomainError, UnauthorizedError, ValidationError, new_id, wire_time
from .service import ServiceCaseService, ServiceResponse
from .telemetry import M13Telemetry


@dataclass(frozen=True)
class ApiResponse:
    status: int
    body: dict[str, Any]
    headers: dict[str, str] = field(default_factory=dict)


class _InvalidJSON(DomainError):
    status = 400
    code = "invalid_json"


def _reject_constant(_value: str) -> NoReturn:
    # Python's decoder accepts NaN and +/-Infinity outside the JSON grammar.
    raise ValueError("invalid JSON constant")


def _decode_json(raw_body: bytes) -> object:
    try:
        return json.loads(raw_body, parse_constant=_reject_constant)
    except (ValueError, RecursionError) as exc:
        raise _InvalidJSON("request body must be valid JSON") from exc


def _request_headers(headers: Mapping[str, str]) -> dict[str, str]:
    # Starlette Headers.items() preserves every field, including identical repeats.
    fields: dict[str, str] = {}
    keys: list[str] = []
    for name, value in headers.items():
        name = name.lower()
        if name == "idempotency-key":
            keys.append(value)
        else:
            fields.setdefault(name, value)
    # No unique key: use the existing missing-key path. Both command and webhook
    # validators reject it in their original order, before any receipt lookup.
    fields["idempotency-key"] = keys[0] if len(keys) == 1 else ""
    return fields


_UNSET = object()
_REVIEW_COMMANDS = {"receive_annual_review_due", "update_annual_review"}
# Commands on one case that all take (context, case_id, body, version, key).
_CASE_COMMANDS = {
    "update_annual_review", "save_case_progress", "return_service_case", "link_original_case", "request_case_research",
}
_ACTIVITY_COMMANDS = {"record_activity_attendance", "cancel_service_activity"}
_IDEMPOTENT_OPERATIONS = {
    *_REVIEW_COMMANDS,
    *_CASE_COMMANDS,
    *_ACTIVITY_COMMANDS,
    "correct_fulfillment_time",
    "create_service_activity",
    "create_service_case",
    "record_service_fulfillment",
    "add_case_interaction",
    "assign_service_case",
    "escalate_service_case",
    "draft_service_response",
    "resolve_service_case",
    "reopen_service_case",
    "send_service_response",
    "receive_service_response_receipt",
    "approve_service_response_draft",
}


class M13Controller:
    """Framework-neutral HTTP adapter for all published M13 operationIds."""

    def __init__(self, service: ServiceCaseService, telemetry: M13Telemetry | None = None) -> None:
        self.service = service
        self.telemetry = telemetry or M13Telemetry()

    def handle(
        self,
        operation_id: str,
        context: ActorContext | None,
        *,
        body: object = _UNSET,
        path: dict[str, str] | None = None,
        query: dict[str, Any] | None = None,
        headers: Mapping[str, str] | None = None,
        raw_body: bytes = b"",
    ) -> ApiResponse:
        path = path or {}
        query = query or {}
        headers = _request_headers(headers or {})
        correlation_id = headers.get("x-correlation-id") or new_id()
        response_headers = {"X-Correlation-Id": correlation_id}
        if operation_id in {"get_service_costs", "get_annual_review", "list_service_schedule", *_REVIEW_COMMANDS}:
            response_headers["Cache-Control"] = "private, no-store"
        started = perf_counter()
        try:
            if context is None:
                raise UnauthorizedError("no authenticated principal was supplied")
            # The router supplies the original bytes. Direct callers can supply
            # a decoded object, including {}, but explicit null is never omission.
            if operation_id not in _JSON_OPERATIONS:
                body = {}
            elif body is _UNSET:
                body = _decode_json(raw_body)
            if not isinstance(body, dict):
                raise ValidationError("request body must be an object")
            response = self._dispatch(operation_id, context, body, path, query, headers, correlation_id, raw_body)
            if response.etag:
                response_headers["ETag"] = response.etag
            if operation_id == "get_service_case":
                response_headers["Cache-Control"] = "private, no-store"
                if response.closure_block:
                    response_headers["X-Service-Closure-Block"] = response.closure_block
                if response.notice:
                    response_headers["X-Service-Notice-Id"] = response.notice.asset_id
                    response_headers["X-Service-Notice-State"] = response.notice.state
                    response_headers["X-Service-Notice-At"] = wire_time(response.notice.occurred_at)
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
                "type": f"https://problems.example.invalid/m13/{exc.code}",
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
                exc.status, problem, {**response_headers, "Content-Type": "application/problem+json"},
            )
            self.telemetry.observe_request(operation_id, exc.code, perf_counter() - started)
            if exc.status == 503:
                self.telemetry.dependency_failure("service_cases_dependency")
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
        raw_body: bytes = b"",
    ) -> ServiceResponse:
        # The evidence revision is independent of the case ETag.
        if operation_id == "get_service_costs":
            return self.service.get_service_costs(
                context, path.get("case_id", ""), revision=query.get("revision"), correlation_id=correlation_id,
            )
        key = headers["idempotency-key"]
        version = self._if_match(headers.get("if-match"))
        # Internal relay only. It has no public route or grant.
        if operation_id == "receive_annual_review_due":
            return self.service.receive_annual_review_due(
                context, body, expected_version=version, idempotency_key=key, correlation_id=correlation_id,
            )
        if operation_id == "get_annual_review":
            return self.service.get_annual_review(context, path.get("case_id", ""), correlation_id=correlation_id)
        if operation_id in _CASE_COMMANDS:
            return getattr(self.service, operation_id)(
                context, path.get("case_id", ""), body, expected_version=version,
                idempotency_key=key, correlation_id=correlation_id,
            )
        if operation_id == "correct_fulfillment_time":
            return self.service.correct_fulfillment_time(
                context, path.get("case_id", ""), path.get("fulfillment_id", ""), body, expected_version=version,
                idempotency_key=key, correlation_id=correlation_id,
            )
        if operation_id == "list_service_schedule":
            return self.service.list_service_schedule(
                context, view=query.get("view"), cursor=query.get("cursor"), limit=self._limit(query.get("limit")),
                correlation_id=correlation_id,
            )
        if operation_id == "create_service_activity":
            return self.service.create_service_activity(context, body, idempotency_key=key, correlation_id=correlation_id)
        if operation_id == "list_service_activities":
            return self.service.list_service_activities(
                context, cursor=query.get("cursor"), limit=self._limit(query.get("limit")),
                as_of=self._as_of(query.get("as_of")), correlation_id=correlation_id,
            )
        if operation_id in _ACTIVITY_COMMANDS:
            return getattr(self.service, operation_id)(
                context, path.get("activity_id", ""), body, expected_version=version,
                idempotency_key=key, correlation_id=correlation_id,
            )
        if operation_id == "create_service_case":
            return self.service.create_service_case(context, body, idempotency_key=key, correlation_id=correlation_id)
        if operation_id == "list_service_cases":
            return self.service.list_service_cases(
                context, state_filter=query.get("state"), work_queue=query.get("queue"), cursor=query.get("cursor"),
                limit=self._limit(query.get("limit")), as_of=self._as_of(query.get("as_of")),
                correlation_id=correlation_id,
            )
        if operation_id == "get_service_case":
            return self.service.get_service_case(context, path["case_id"], correlation_id=correlation_id)
        if operation_id == "list_case_interactions":
            return self.service.list_case_interactions(
                context, path["case_id"], cursor=query.get("cursor"), limit=self._limit(query.get("limit")),
                as_of=self._as_of(query.get("as_of")), correlation_id=correlation_id,
            )
        if operation_id == "list_service_fulfillments":
            return self.service.list_service_fulfillments(
                context, path["case_id"], cursor=query.get("cursor"), limit=self._limit(query.get("limit")),
                as_of=self._as_of(query.get("as_of")), correlation_id=correlation_id,
            )
        if operation_id == "record_service_fulfillment":
            return self.service.record_service_fulfillment(
                context, path["case_id"], body, expected_version=version, idempotency_key=key, correlation_id=correlation_id,
            )
        if operation_id == "add_case_interaction":
            return self.service.add_case_interaction(
                context, path["case_id"], body, expected_version=version, idempotency_key=key, correlation_id=correlation_id,
            )
        if operation_id == "assign_service_case":
            return self.service.assign_service_case(
                context, path["case_id"], body, expected_version=version, idempotency_key=key, correlation_id=correlation_id,
            )
        if operation_id == "escalate_service_case":
            return self.service.escalate_service_case(
                context, path["case_id"], body, expected_version=version, idempotency_key=key, correlation_id=correlation_id,
            )
        if operation_id == "draft_service_response":
            return self.service.draft_service_response(
                context, path["case_id"], body, expected_version=version, idempotency_key=key, correlation_id=correlation_id,
            )
        if operation_id == "resolve_service_case":
            return self.service.resolve_service_case(
                context, path["case_id"], body, expected_version=version, idempotency_key=key, correlation_id=correlation_id,
            )
        if operation_id == "reopen_service_case":
            return self.service.reopen_service_case(
                context, path["case_id"], body, expected_version=version, idempotency_key=key, correlation_id=correlation_id,
            )
        if operation_id == "get_service_response_draft":
            return self.service.get_service_response_draft(context, path["draft_id"], correlation_id=correlation_id)
        if operation_id == "send_service_response":
            return self.service.send_service_response(
                context, path["case_id"], body, expected_version=version, idempotency_key=key, correlation_id=correlation_id,
            )
        if operation_id == "list_case_responses":
            return self.service.list_case_responses(
                context, path["case_id"], cursor=query.get("cursor"), limit=self._limit(query.get("limit")),
                as_of=self._as_of(query.get("as_of")), correlation_id=correlation_id,
            )
        if operation_id == "get_service_response":
            return self.service.get_service_response(context, path["response_id"], correlation_id=correlation_id)
        if operation_id == "receive_service_response_receipt":
            provider = headers.get("x-integration-key-id", "")
            return self.service.receive_service_response_receipt(
                context, body, provider=provider, idempotency_key=key,
                webhook_timestamp=headers.get("x-webhook-timestamp", ""),
                webhook_nonce=headers.get("x-webhook-nonce", ""),
                signature=headers.get("x-webhook-signature", ""),
                raw_body=raw_body, correlation_id=correlation_id,
            )
        if operation_id == "approve_service_response_draft":
            return self.service.approve_service_response_draft(
                context, path["draft_id"], body, expected_version=version, idempotency_key=key, correlation_id=correlation_id,
            )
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
    ("POST", "/service-cases", "create_service_case"),
    ("GET", "/service-cases", "list_service_cases"),
    ("GET", "/service-cases/{case_id}", "get_service_case"),
    ("GET", "/service-cases/{case_id}/fulfillments", "list_service_fulfillments"),
    ("POST", "/service-cases/{case_id}/fulfillments", "record_service_fulfillment"),
    ("POST", "/service-cases/{case_id}/interactions", "add_case_interaction"),
    ("GET", "/service-cases/{case_id}/interactions", "list_case_interactions"),
    ("POST", "/service-cases/{case_id}/assignment", "assign_service_case"),
    ("POST", "/service-cases/{case_id}/escalations", "escalate_service_case"),
    ("POST", "/service-cases/{case_id}/response-drafts", "draft_service_response"),
    ("POST", "/service-cases/{case_id}/resolution", "resolve_service_case"),
    ("POST", "/service-cases/{case_id}/reopen", "reopen_service_case"),
    ("GET", "/service-response-drafts/{draft_id}", "get_service_response_draft"),
    ("POST", "/service-cases/{case_id}/responses", "send_service_response"),
    ("GET", "/service-cases/{case_id}/responses", "list_case_responses"),
    ("GET", "/service-responses/{response_id}", "get_service_response"),
    ("POST", "/webhooks/service-response-receipts", "receive_service_response_receipt"),
    ("POST", "/service-response-drafts/{draft_id}/approval", "approve_service_response_draft"),
    ("GET", "/service-schedule", "list_service_schedule"),
    ("GET", "/service-cases/{case_id}/annual-review", "get_annual_review"),
    ("POST", "/service-cases/{case_id}/annual-review", "update_annual_review"),
    ("POST", "/service-cases/{case_id}/progress", "save_case_progress"),
    ("POST", "/service-cases/{case_id}/returns", "return_service_case"),
    ("POST", "/service-cases/{case_id}/original-case", "link_original_case"),
    ("POST", "/service-cases/{case_id}/research-requests", "request_case_research"),
    ("POST", "/service-cases/{case_id}/fulfillments/{fulfillment_id}/corrections", "correct_fulfillment_time"),
    ("GET", "/service-cases/{case_id}/costs", "get_service_costs"),
    ("GET", "/service-activities", "list_service_activities"),
    ("POST", "/service-activities", "create_service_activity"),
    ("POST", "/service-activities/{activity_id}/attendance", "record_activity_attendance"),
    ("POST", "/service-activities/{activity_id}/cancellation", "cancel_service_activity"),
)
_JSON_OPERATIONS = frozenset(operation for method, _, operation in ROUTES if method == "POST") | _REVIEW_COMMANDS


def create_fastapi_router(
    service: ServiceCaseService,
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

    controller = M13Controller(service)
    # No prefix here: longhao_platform.http.create_app() includes every module
    # router with prefix="/api/v1" itself, so adding it again here would
    # double it to "/api/v1/api/v1/...".
    router = APIRouter(tags=["M13"])

    def endpoint_for(operation_id: str, method: str) -> Callable[..., Any]:
        async def endpoint(request: Request) -> JSONResponse:
            # The platform resolver converts headers to a single-value mapping.
            # Give it lowercase ASGI names for lookup and keep command keys on
            # the original request, which also owns the webhook body stream.
            auth_headers = [
                (name.lower(), value) for name, value in request.headers.raw
                if name.lower() != b"idempotency-key"
            ]
            context = context_resolver(Request({**request.scope, "headers": auth_headers}))
            if inspect.isawaitable(context):
                context = await context
            raw_body = await request.body() if context is not None and method == "POST" else b""
            result = controller.handle(
                operation_id, context, path=dict(request.path_params),
                query=dict(request.query_params), headers=request.headers, raw_body=raw_body,
            )
            return JSONResponse(result.body, status_code=result.status, headers=result.headers)

        endpoint.__name__ = operation_id
        endpoint.__annotations__ = {"request": Request, "return": JSONResponse}
        return endpoint

    for method, path, operation_id in ROUTES:
        router.add_api_route(path, endpoint_for(operation_id, method), methods=[method], operation_id=operation_id)
    return router
