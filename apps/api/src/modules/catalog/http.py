from __future__ import annotations

import inspect
import json
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from time import perf_counter
from typing import Any, Callable

from modules.pantheon_intake.domain import ActorContext, DomainError, ValidationError, new_id

from .service import PortfolioCatalogService, ServiceResponse

_Query = dict[str, str] | list[tuple[str, str]]
_PREVIEW = "preview_service_impact"
_READINESS = "check_resume_readiness"
_RESUME = "resume_portfolio_catalog"
_CONFIRM_RISK = "confirm_resume_risk"
_REVISE = "revise_portfolio_catalog_description"
_SYNC = "check_portfolio_catalog_sync"
# Newer commands read their own bytes, so a broken body is refused instead of read as empty.
_STRICT_BODY = frozenset({_RESUME, _CONFIRM_RISK, _REVISE, _SYNC})
_KEY_PATTERN = re.compile(r"[A-Za-z0-9._:-]{8,128}")


def _unique_fields(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise ValueError("duplicate JSON member")
    return fields


def _refuse_constant(name: str) -> None:
    raise ValueError(f"{name} is not JSON")


def _json_object(raw: bytes) -> dict[str, Any]:
    try:
        value = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_fields, parse_constant=_refuse_constant)
        # A lone surrogate parses but cannot be hashed or stored as UTF-8.
        json.dumps(value, ensure_ascii=False).encode("utf-8")
    except (ValueError, RecursionError) as exc:
        raise ValidationError("body must be UTF-8 JSON without repeated fields", field_name="body") from exc
    if not isinstance(value, dict):
        raise ValidationError("body must be a JSON object", field_name="body")
    return value


@dataclass(frozen=True)
class ApiResponse:
    status: int
    body: dict[str, Any]
    headers: dict[str, str] = field(default_factory=dict)


class CatalogController:
    def __init__(self, service: PortfolioCatalogService) -> None:
        self.service = service

    def handle(
        self, operation_id: str, context: ActorContext, *, body: dict[str, Any] | bytes | None = None,
        path: dict[str, str] | None = None, headers: Mapping[str, str] | None = None,
        query: _Query | None = None,
    ) -> ApiResponse:
        body, path = body if isinstance(body, bytes) else body or {}, path or {}
        # Starlette Headers.items() preserves each field line, including repeated names.
        values: dict[str, list[str]] = {}
        for name, value in (headers or {}).items():
            values.setdefault(name.lower(), []).append(value)
        correlation_id = values.get("x-correlation-id", [""])[0] or new_id()
        response_headers = {"X-Correlation-Id": correlation_id}
        if operation_id in {_PREVIEW, _READINESS} | _STRICT_BODY:
            response_headers["Cache-Control"] = "no-store"
        started = perf_counter()
        try:
            response = self._dispatch(operation_id, context, body, path, values, correlation_id, query or {})
            if response.etag:
                response_headers["ETag"] = response.etag
            if operation_id in {"ingest_portfolio_catalog_snapshot", "review_portfolio_catalog"} | _STRICT_BODY:
                response_headers["Idempotency-Replayed"] = str(response.idempotency_replayed).lower()
            return ApiResponse(response.status, response.data, response_headers)
        except DomainError as exc:
            field_errors = [] if not exc.field_name else [{"field": exc.field_name, "code": exc.code, "message": exc.detail}]
            return ApiResponse(exc.status, {
                "type": f"https://problems.example.invalid/catalog/{exc.code}", "title": exc.code.replace("_", " ").title(),
                "status": exc.status, "detail": exc.detail, "instance": f"urn:longhao:correlation:{correlation_id}",
                "code": exc.code, "correlation_id": correlation_id, "retryable": exc.retryable,
                "field_errors": field_errors, "current_version": exc.current_version,
            }, {**response_headers, "Content-Type": "application/problem+json"})
        finally:
            _ = started  # controller deliberately keeps no high-cardinality catalogue metric labels.

    def _dispatch(
        self, operation_id: str, context: ActorContext, body: dict[str, Any] | bytes, path: dict[str, str],
        headers: dict[str, list[str]], correlation_id: str, query: _Query,
    ) -> ServiceResponse:
        key = headers.get("idempotency-key", [""])[0]
        if operation_id == "ingest_portfolio_catalog_snapshot":
            return self.service.ingest_snapshot(context, body, idempotency_key=key, correlation_id=correlation_id)
        if operation_id == "list_portfolio_catalog":
            return self.service.list_staff(context)
        if operation_id == "get_portfolio_catalog":
            return self.service.get_staff(context, path["portfolio_id"])
        if operation_id == "get_portfolio_catalog_history":
            return self.service.history(context, path["portfolio_id"])
        if operation_id == _PREVIEW:
            params = self._bound_query(query, optional={"expected_preview_sha256"})
            if "expected_preview_sha256" in params:
                self._sha256(params, "expected_preview_sha256")
            return self.service.preview_service_impact(
                context, path["portfolio_id"], expected_version=int(params["expected_version"]),
                expected_portfolio_ref=params["expected_portfolio_ref"],
                expected_source_snapshot_sha256=params["expected_source_snapshot_sha256"],
                expected_preview_sha256=params.get("expected_preview_sha256"),
            )
        if operation_id == _READINESS:
            params = self._bound_query(query)
            return self.service.check_resume_readiness(
                context, path["portfolio_id"], expected_version=int(params["expected_version"]),
                expected_portfolio_ref=params["expected_portfolio_ref"],
                expected_source_snapshot_sha256=params["expected_source_snapshot_sha256"],
            )
        if operation_id in _STRICT_BODY:
            command = _json_object(body) if isinstance(body, bytes) else dict(body)
            binding: dict[str, str] = {}
            if operation_id in {_RESUME, _CONFIRM_RISK}:
                model, source_sha256 = self._source_binding(command)
                del command["expected_portfolio_ref"], command["expected_source_snapshot_sha256"]
                binding = {"expected_portfolio_ref": model, "expected_source_snapshot_sha256": source_sha256}
            elif operation_id == _SYNC and command:
                raise ValidationError("a sync check takes no fields", field_name="body")
            method = {
                _RESUME: self.service.resume, _CONFIRM_RISK: self.service.confirm_resume_risk,
                _REVISE: self.service.revise_description, _SYNC: self.service.check_external_sync,
            }[operation_id]
            return method(
                context, path["portfolio_id"], *([] if operation_id == _SYNC else [command]),
                expected_version=self._if_match(headers.get("if-match", [])),
                idempotency_key=self._single_key(headers.get("idempotency-key", [])), correlation_id=correlation_id,
                **binding,
            )
        if operation_id == "review_portfolio_catalog":
            return self.service.review(
                context, path["portfolio_id"], body, expected_version=self._if_match(headers.get("if-match", [])),
                idempotency_key=key, correlation_id=correlation_id,
            )
        if operation_id == "list_member_portfolio_catalog":
            return self.service.list_public(context)
        raise ValidationError("unknown catalogue operation", code="operation_not_found")

    @classmethod
    def _bound_query(cls, query: _Query, *, optional: set[str] = frozenset()) -> dict[str, str]:
        params = dict(query)
        allowed = {"expected_version", "expected_portfolio_ref", "expected_source_snapshot_sha256"} | optional
        if len(params) != len(query) or params.keys() - allowed:
            raise ValidationError("unexpected or repeated service impact parameter")
        version = params.get("expected_version")
        if not isinstance(version, str) or not re.fullmatch(r"[1-9][0-9]{0,9}", version) or int(version) > 2147483647:
            raise ValidationError("positive integer expected", field_name="expected_version")
        cls._source_binding(params)
        return params

    @classmethod
    def _source_binding(cls, values: Mapping[str, Any]) -> tuple[str, str]:
        model = values.get("expected_portfolio_ref")
        if not isinstance(model, str) or not model.strip() or len(model) > 256:
            raise ValidationError("model reference required", field_name="expected_portfolio_ref")
        return model, cls._sha256(values, "expected_source_snapshot_sha256")

    @staticmethod
    def _sha256(values: Mapping[str, Any], name: str) -> str:
        digest = values.get(name)
        if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest):
            raise ValidationError("lowercase SHA-256 expected", field_name=name)
        return digest

    @staticmethod
    def _single_key(values: list[str]) -> str:
        if len(values) != 1 or not _KEY_PATTERN.fullmatch(values[0]):
            raise ValidationError("exactly one valid Idempotency-Key is required", field_name="Idempotency-Key")
        return values[0]

    @staticmethod
    def _if_match(values: list[str]) -> int | None:
        if not values:
            return None
        if len(values) != 1 or not re.fullmatch(r'"[1-9][0-9]*"', values[0]):
            raise ValidationError("If-Match must be a strong integer ETag", field_name="If-Match")
        try:
            return int(values[0][1:-1])
        except ValueError as exc:
            raise ValidationError("If-Match exceeds the integer conversion limit", field_name="If-Match") from exc


ROUTES: tuple[tuple[str, str, str], ...] = (
    ("POST", "/catalog/intake", "ingest_portfolio_catalog_snapshot"),
    ("GET", "/catalog/portfolios", "list_portfolio_catalog"),
    ("GET", "/catalog/portfolios/{portfolio_id}/history", "get_portfolio_catalog_history"),
    ("GET", "/catalog/portfolios/{portfolio_id}/service-impact", _PREVIEW),
    ("GET", "/catalog/portfolios/{portfolio_id}/resume-readiness", _READINESS),
    ("POST", "/catalog/portfolios/{portfolio_id}/resume-risk-confirmations", _CONFIRM_RISK),
    ("POST", "/catalog/portfolios/{portfolio_id}/resumes", _RESUME),
    ("POST", "/catalog/portfolios/{portfolio_id}/description-revisions", _REVISE),
    ("POST", "/catalog/portfolios/{portfolio_id}/sync-checks", _SYNC),
    ("POST", "/catalog/portfolios/{portfolio_id}/reviews", "review_portfolio_catalog"),
    ("GET", "/catalog/portfolios/{portfolio_id}", "get_portfolio_catalog"),
    ("GET", "/member/catalog/portfolios", "list_member_portfolio_catalog"),
)


def create_fastapi_router(service: PortfolioCatalogService, context_resolver: Callable[[Any], ActorContext]) -> Any:
    try:
        from fastapi import APIRouter, Request
        from fastapi.responses import JSONResponse
    except ImportError as exc:  # pragma: no cover
        raise RuntimeError("FastAPI must be supplied by the shared application build") from exc

    controller = CatalogController(service)
    router = APIRouter(tags=["M05", "catalog"])

    interactive = context_resolver

    def bind_runtime(runtime):
        nonlocal interactive
        from .composition import bind_catalog, platform_context

        controller.service = bind_catalog(runtime, service)
        interactive = platform_context(runtime)

    router.bind_runtime = bind_runtime

    def endpoint_for(operation_id: str, method: str) -> Callable[..., Any]:
        async def endpoint(request: Request) -> JSONResponse:
            # Signed intake stays on the original M05 webhook verifier.
            resolve = context_resolver if operation_id == "ingest_portfolio_catalog_snapshot" else interactive
            context = resolve(request)
            if inspect.isawaitable(context):
                context = await context
            request_body: dict[str, Any] | bytes = {}
            if operation_id in _STRICT_BODY:
                request_body = await request.body()
            elif method not in {"GET", "HEAD"}:
                try:
                    request_body = await request.json()
                except Exception:
                    request_body = {}
            result = controller.handle(
                operation_id, context, body=request_body, path=dict(request.path_params), headers=request.headers,
                query=request.query_params.multi_items() if operation_id in {_PREVIEW, _READINESS} else None,
            )
            return JSONResponse(result.body, status_code=result.status, headers=result.headers)
        endpoint.__name__ = operation_id
        endpoint.__annotations__ = {"request": Request, "return": JSONResponse}
        return endpoint

    for method, path, operation_id in ROUTES:
        router.add_api_route(path, endpoint_for(operation_id, method), methods=[method], operation_id=operation_id)
    return router
