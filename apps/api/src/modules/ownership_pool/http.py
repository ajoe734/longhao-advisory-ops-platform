from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
import inspect
import json
import re
from time import perf_counter
from typing import Any, Callable

from .domain import ActorContext, DomainError, PreconditionRequiredError, UnauthorizedError, ValidationError, new_id, require_uuid
from .service import OwnershipPoolService, ServiceResponse
from .telemetry import M11Telemetry


@dataclass(frozen=True)
class ApiResponse:
    status: int
    body: dict[str, Any]
    headers: dict[str, str] = field(default_factory=dict)


_IDEMPOTENT_WRITE_OPS = {
    "create_company_pool_policy",
    "approve_company_pool_policy",
    "assign_maintenance_owner",
    "claim_pool_customer",
    "release_maintenance_owner",
    "record_employee_departure",
    "evaluate_company_pool",
}


CLAIM_BODY_MAX_BYTES = 16 * 1024
_STRONG_ETAG = re.compile(r'"[1-9][0-9]*"', re.ASCII)
_ORIGINAL_KEY = re.compile(r"[A-Za-z0-9._:-]{8,128}", re.ASCII)
_SHA256_HEX = re.compile(r"[0-9a-f]{64}", re.ASCII)
_JSON_MEDIA = re.compile(r'application/json(?:\s*;\s*charset=(?:utf-8|"utf-8"))?', re.IGNORECASE | re.ASCII)
_CLAIM_OPS = frozenset({"claim_pool_customer", "lookup_claim_receipt"})
LOOKUP_CLAIM_RECEIPT = "lookup_claim_receipt"


class PayloadTooLargeError(DomainError):
    status = 413
    code = "payload_too_large"


class UnsupportedMediaTypeError(DomainError):
    status = 415
    code = "unsupported_media_type"


def _reject_constant(name: str) -> Any:
    raise ValueError(f"non-JSON constant {name}")


def _finite_float(text: str) -> float:
    value = float(text)
    if value != value or value in (float("inf"), float("-inf")):
        raise ValueError("non-finite number")
    return value


_MAX_JSON_DEPTH = 32


def _valid_text(value: Any) -> bool:
    """False for lone surrogates or nesting beyond the supported depth (iterative, no recursion)."""
    stack: list[tuple[Any, int]] = [(value, 0)]
    while stack:
        item, depth = stack.pop()
        if isinstance(item, str):
            if any("\ud800" <= ch <= "\udfff" for ch in item):
                return False
        elif isinstance(item, (dict, list)):
            if depth >= _MAX_JSON_DEPTH:
                return False
            if isinstance(item, dict):
                for k, v in item.items():
                    stack.append((k, depth + 1))
                    stack.append((v, depth + 1))
            else:
                stack.extend((v, depth + 1) for v in item)
    return True


def parse_claim_json(raw: bytes) -> dict[str, Any] | None:
    """The single parse of received bytes; None for anything not canonically hashable."""

    def unique_fields(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        result = dict(pairs)
        if len(result) != len(pairs):
            raise ValueError("duplicate field")
        return result

    try:
        value = json.loads(
            raw.decode("utf-8"), object_pairs_hook=unique_fields,
            parse_constant=_reject_constant, parse_float=_finite_float,
        )
    except (ValueError, RecursionError):
        return None
    if not isinstance(value, dict) or not _valid_text(value):
        return None
    return value


def join_header_values(values: list[str]) -> str:
    """Duplicate headers must stay visible; a joined value fails every strict check."""
    return ", ".join(values)


class M11Controller:
    """Framework-neutral HTTP adapter for the published M11 operationIds."""

    def __init__(self, service: OwnershipPoolService, telemetry: M11Telemetry | None = None) -> None:
        self.service = service
        self.telemetry = telemetry or M11Telemetry()

    def handle(
        self,
        operation_id: str,
        context: ActorContext | None,
        *,
        body: dict[str, Any] | None = None,
        path: dict[str, str] | None = None,
        query: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
        raw_body: bytes | None = None,
        receive_error: DomainError | None = None,
    ) -> ApiResponse:
        body = body or {}
        path = path or {}
        query = query or {}
        merged: dict[str, str] = {}
        for key, value in (headers or {}).items():
            name = key.lower()
            # Claim operations keep case-variant duplicates visible so strict checks fail.
            merged[name] = join_header_values([merged[name], value]) if name in merged and operation_id in _CLAIM_OPS else value
        headers = merged
        correlation_id = headers.get("x-correlation-id") or new_id()
        started = perf_counter()
        try:
            if context is None:
                raise UnauthorizedError("an authenticated actor context is required")
            if receive_error is not None:
                raise receive_error  # rejected at the receive boundary, before any service call
            response = self._dispatch(operation_id, context, body, path, query, headers, correlation_id, raw_body)
            response_headers = {"X-Correlation-Id": correlation_id}
            if response.etag:
                response_headers["ETag"] = response.etag
            if operation_id == LOOKUP_CLAIM_RECEIPT:
                response_headers["Cache-Control"] = "no-store"
            if operation_id in _IDEMPOTENT_WRITE_OPS:
                response_headers["Idempotency-Replayed"] = str(response.idempotency_replayed).lower()
            self.telemetry.observe_request(operation_id, "success", perf_counter() - started)
            return ApiResponse(response.status, response.data, response_headers)
        except DomainError as exc:
            field_errors = []
            if exc.field_name:
                field_errors.append({"field": exc.field_name, "code": exc.code, "message": exc.detail})
            problem = {
                "type": f"https://problems.example.invalid/m11/{exc.code}",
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
            self.telemetry.observe_request(operation_id, exc.code, perf_counter() - started)
            if exc.status == 503:
                self.telemetry.dependency_failure("ownership_dependency")
            problem_headers = {"X-Correlation-Id": correlation_id, "Content-Type": "application/problem+json"}
            if operation_id == LOOKUP_CLAIM_RECEIPT:
                problem_headers["Cache-Control"] = "no-store"
            return ApiResponse(exc.status, problem, problem_headers)

    def _dispatch(
        self,
        operation_id: str,
        context: ActorContext,
        body: dict[str, Any],
        path: dict[str, str],
        query: dict[str, Any],
        headers: dict[str, str],
        correlation_id: str,
        raw_body: bytes | None = None,
    ) -> ServiceResponse:
        key = headers.get("idempotency-key", "")
        if operation_id == LOOKUP_CLAIM_RECEIPT:
            return self._lookup_claim_receipt(context, path, headers)
        if operation_id == "claim_pool_customer":
            if not _ORIGINAL_KEY.fullmatch(key):
                raise ValidationError("Idempotency-Key is required and must be valid", field_name="Idempotency-Key")
            version = self._strong_etag(headers.get("if-match"), "If-Match")
            if version is None:
                raise PreconditionRequiredError("If-Match is required", field_name="If-Match")
            if raw_body is not None:
                body = self._claim_body(headers, raw_body)
        else:
            version = self._if_match(headers.get("if-match"))
        if operation_id == "create_company_pool_policy":
            return self.service.create_company_pool_policy(context, body, idempotency_key=key, correlation_id=correlation_id)
        if operation_id == "approve_company_pool_policy":
            return self.service.approve_company_pool_policy(
                context,
                path["policy_id"],
                body,
                expected_version=version,
                idempotency_key=key,
                correlation_id=correlation_id,
            )
        if operation_id == "get_current_company_pool_policy":
            return self.service.get_current_company_pool_policy(context, correlation_id=correlation_id)
        if operation_id == "list_company_pool":
            return self.service.list_company_pool(
                context,
                state_filter=query.get("state"),
                cursor=query.get("cursor"),
                limit=self._limit(query.get("limit")),
                as_of=self._as_of(query.get("as_of")),
                correlation_id=correlation_id,
            )
        if operation_id == "assign_maintenance_owner":
            return self.service.assign_maintenance_owner(
                context, path["customer_id"], body, expected_version=version, idempotency_key=key, correlation_id=correlation_id
            )
        if operation_id == "claim_pool_customer":
            return self.service.claim_pool_customer(
                context, path["pool_entry_id"], body, expected_version=version, idempotency_key=key,
                correlation_id=correlation_id, raw_body=raw_body,
            )
        if operation_id == "release_maintenance_owner":
            return self.service.release_maintenance_owner(
                context, path["assignment_id"], body, expected_version=version, idempotency_key=key, correlation_id=correlation_id
            )
        if operation_id == "record_employee_departure":
            return self.service.record_employee_departure(context, body, idempotency_key=key, correlation_id=correlation_id)
        if operation_id == "evaluate_company_pool":
            return self.service.evaluate_company_pool(context, body, idempotency_key=key, correlation_id=correlation_id)
        if operation_id == "get_ownership_history":
            return self.service.get_ownership_history(
                context,
                path["customer_id"],
                state_filter=query.get("state"),
                cursor=query.get("cursor"),
                limit=self._limit(query.get("limit")),
                as_of=self._as_of(query.get("as_of")),
                correlation_id=correlation_id,
            )
        raise ValidationError("unknown operation_id", code="operation_not_found")

    def _lookup_claim_receipt(self, context: ActorContext, path: dict[str, str], headers: dict[str, str]) -> ServiceResponse:
        """Thin read-only adapter: comparison values only, no command dispatch."""
        pool_entry_id = require_uuid(path.get("pool_entry_id"), "pool_entry_id")
        customer = headers.get("x-original-customer-id")
        key = headers.get("x-original-idempotency-key")
        digest = headers.get("x-original-body-sha256")
        if customer is None:
            raise ValidationError("X-Original-Customer-Id is required", field_name="X-Original-Customer-Id")
        if key is None or not _ORIGINAL_KEY.fullmatch(key):
            raise ValidationError("X-Original-Idempotency-Key is invalid", field_name="X-Original-Idempotency-Key")
        if digest is None or not _SHA256_HEX.fullmatch(digest):
            raise ValidationError("X-Original-Body-SHA256 must be 64 lowercase hex", field_name="X-Original-Body-SHA256")
        version = self._strong_etag(headers.get("x-original-if-match"), "X-Original-If-Match")
        if version is None:
            raise ValidationError("X-Original-If-Match is required", field_name="X-Original-If-Match")
        return self.service.lookup_claim_receipt(
            context, pool_entry_id,
            customer_id=require_uuid(customer, "X-Original-Customer-Id"),
            idempotency_key=key, expected_version=version, raw_body_sha256=digest,
        )

    @staticmethod
    def _claim_body(headers: dict[str, str], raw: bytes) -> dict[str, Any]:
        """Validate received bytes once; the same bytes are retained as evidence."""
        if not isinstance(raw, bytes):
            raise ValidationError("request body must be bytes")
        if not _JSON_MEDIA.fullmatch(headers.get("content-type", "")):
            raise UnsupportedMediaTypeError("claim body must be application/json in UTF-8")
        if headers.get("content-encoding", "identity").strip().lower() != "identity":
            raise UnsupportedMediaTypeError("compressed claim bodies are not accepted")
        if len(raw) > CLAIM_BODY_MAX_BYTES:
            raise PayloadTooLargeError("claim body is too large")
        parsed = parse_claim_json(raw)
        if parsed is None:
            raise ValidationError("claim body must be a UTF-8 JSON object with unique fields")
        return parsed

    @staticmethod
    def _strong_etag(value: str | None, field_name: str) -> int | None:
        if value is None:
            return None
        if not _STRONG_ETAG.fullmatch(value):
            raise ValidationError(f"{field_name} must be a canonical strong integer ETag", field_name=field_name)
        try:
            return int(value[1:-1])
        except ValueError:
            raise ValidationError(f"{field_name} must be a canonical strong integer ETag", field_name=field_name) from None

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
    ("POST", "/ownership/company-pool-policies", "create_company_pool_policy"),
    ("POST", "/ownership/company-pool-policies/{policy_id}/approval", "approve_company_pool_policy"),
    ("GET", "/ownership/company-pool-policies/current", "get_current_company_pool_policy"),
    ("GET", "/ownership/company-pool", "list_company_pool"),
    ("POST", "/customers/{customer_id}/maintenance-assignments", "assign_maintenance_owner"),
    ("POST", "/ownership/pool-entries/{pool_entry_id}/claim", "claim_pool_customer"),
    ("POST", "/ownership/assignments/{assignment_id}/release", "release_maintenance_owner"),
    ("POST", "/ownership/departures", "record_employee_departure"),
    ("POST", "/ownership/pool-evaluations", "evaluate_company_pool"),
    ("GET", "/customers/{customer_id}/ownership-history", "get_ownership_history"),
)


PROPOSED_LOOKUP_ROUTE = ("GET", "/ownership/pool-entries/{pool_entry_id}/claim-receipt")


def _request_headers(request: Any) -> dict[str, str]:
    names = {name.lower() for name in request.headers.keys()}
    return {name: join_header_values(request.headers.getlist(name)) for name in names}


def _plain_headers(request: Any) -> dict[str, str]:
    return dict(request.headers)


async def _reject_get_input(request: Any) -> DomainError | None:
    """The lookup carries only the four X-Original-* headers: no body, no URL data."""
    if request.url.query or request.query_params:
        return ValidationError("claim-receipt lookup accepts no query parameters", field_name="query")
    async for chunk in request.stream():
        if chunk:
            return ValidationError("claim-receipt lookup accepts no body", field_name="body")
    return None


async def _read_limited(request: Any, limit: int) -> bytes:
    declared = request.headers.getlist("content-length")
    if len(declared) == 1 and declared[0].isascii() and declared[0].isdigit():
        digits = declared[0].lstrip("0") or "0"
        if len(digits) > 12 or int(digits) > limit:
            raise PayloadTooLargeError("claim body is too large")
    chunks: list[bytes] = []
    size = 0
    async for chunk in request.stream():
        size += len(chunk)
        if size > limit:
            raise PayloadTooLargeError("claim body is too large")
        chunks.append(chunk)
    return b"".join(chunks)


def _fastapi() -> tuple[Any, Any, Any]:
    try:
        from fastapi import APIRouter, Request
        from fastapi.responses import JSONResponse
    except ImportError as exc:  # pragma: no cover - exercised by integration composition
        raise RuntimeError("FastAPI must be supplied by the shared application build") from exc
    return APIRouter, Request, JSONResponse


def create_proposed_claim_receipt_router(service: OwnershipPoolService, context_resolver: Callable[[Any], ActorContext]) -> Any:
    """Isolated, unpublished router for the proposed claim-receipt GET.

    Not part of ROUTES or create_fastapi_router until the contract steward
    publishes the operation; the shared app cannot reach it.
    """

    APIRouter, Request, JSONResponse = _fastapi()
    controller = M11Controller(service)
    router = APIRouter(tags=["M11-proposed"])

    async def endpoint(request: Request) -> JSONResponse:
        context = context_resolver(request)
        if inspect.isawaitable(context):
            context = await context
        receive_error = await _reject_get_input(request) if context is not None else None
        result = controller.handle(
            LOOKUP_CLAIM_RECEIPT, context, path=dict(request.path_params),
            headers=_request_headers(request), receive_error=receive_error,
        )
        return JSONResponse(result.body, status_code=result.status, headers=result.headers)

    endpoint.__name__ = LOOKUP_CLAIM_RECEIPT
    endpoint.__annotations__ = {"request": Request, "return": JSONResponse}
    router.add_api_route(
        PROPOSED_LOOKUP_ROUTE[1], endpoint, methods=[PROPOSED_LOOKUP_ROUTE[0]], operation_id=LOOKUP_CLAIM_RECEIPT,
    )
    return router


def create_fastapi_router(service: OwnershipPoolService, context_resolver: Callable[[Any], ActorContext]) -> Any:
    """Build the integration router without forcing FastAPI into this module's lockfile.

    The build steward owns shared dependencies. Importing this module and running
    domain tests therefore remains possible before FastAPI is installed, matching
    modules/customer_identity_application/http.py's precedent.
    """

    APIRouter, Request, JSONResponse = _fastapi()
    controller = M11Controller(service)
    router = APIRouter(tags=["M11"])

    def endpoint_for(operation_id: str, method: str) -> Callable[..., Any]:
        async def endpoint(request: Request) -> JSONResponse:
            context = context_resolver(request)
            if inspect.isawaitable(context):
                context = await context
            headers = _request_headers(request) if operation_id in _CLAIM_OPS else _plain_headers(request)
            request_body: dict[str, Any] = {}
            raw: bytes | None = None
            receive_error: DomainError | None = None
            if operation_id == "claim_pool_customer":
                # One raw read; the controller validates and parses these bytes
                # and the service stores the same bytes as original evidence.
                if context is not None:
                    try:
                        raw = await _read_limited(request, CLAIM_BODY_MAX_BYTES)
                    except DomainError as exc:
                        receive_error = exc
            elif method not in {"GET", "HEAD"}:
                try:
                    request_body = await request.json()
                except Exception:  # FastAPI/Starlette raises different decode errors by version.
                    request_body = {}
            result = controller.handle(
                operation_id,
                context,
                body=request_body,
                path=dict(request.path_params),
                query=dict(request.query_params),
                headers=headers,
                raw_body=raw,
                receive_error=receive_error,
            )
            return JSONResponse(result.body, status_code=result.status, headers=result.headers)

        endpoint.__name__ = operation_id
        endpoint.__annotations__ = {"request": Request, "return": JSONResponse}
        return endpoint

    for method, path, operation_id in ROUTES:
        router.add_api_route(path, endpoint_for(operation_id, method), methods=[method], operation_id=operation_id)
    return router
