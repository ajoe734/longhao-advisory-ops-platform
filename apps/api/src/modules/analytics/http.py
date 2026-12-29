"""Frame 21 analytics reads and delegated improvement handoff."""
from __future__ import annotations

from collections.abc import Callable

from fastapi import APIRouter, Depends, Query, Request

from longhao_platform.store import IDEMPOTENCY_PATTERN
from longhao_platform.types import PlatformError, Principal

from .improvement_handoff import (
    CommandPort, ComparisonResult, DataGapCommandPort, DataGapHandoff,
    ImprovementHandoff, ImprovementWorkPort, Result, Snapshot,
)
from .service import AnalyticsService


def improvement_ports() -> dict[str, CommandPort]:
    """Only server wiring may supply authorized target adapters."""
    return {}


def data_gap_ports() -> dict[str, DataGapCommandPort]:
    """Only server wiring may supply authorized data-gap remediation adapters."""
    return {}


def improvement_work_port() -> ImprovementWorkPort | None:
    """Only server wiring may supply an authorized improvement work reader."""
    return None


def analytics_router(service: AnalyticsService, authenticate: Callable[..., Principal]) -> APIRouter:
    router = APIRouter(prefix="/analytics", tags=["M14"])

    @router.get("/metrics", operation_id="list_analytics_metrics")
    def metrics(
        period_start: str | None = None,
        period_end: str | None = None,
        mode: str = "module_data",
        as_of: str | None = None,
        source: str | None = Query(None, max_length=160),
        service_filter: str | None = Query(None, alias="service", max_length=160),
        rule_version: str | None = Query(None, max_length=160),
        principal: Principal = Depends(authenticate),
    ):
        return service.view(
            principal, period_start, period_end, mode, as_of,
            source=source, service=service_filter, rule_version=rule_version,
        )

    @router.get("/metrics/{metric_id}/records", operation_id="list_analytics_metric_records")
    def records(
        metric_id: str,
        period_start: str | None = None,
        period_end: str | None = None,
        mode: str = "module_data",
        as_of: str | None = None,
        group: str | None = Query(None, max_length=200),
        source: str | None = Query(None, max_length=160),
        service_filter: str | None = Query(None, alias="service", max_length=160),
        rule_version: str | None = Query(None, max_length=160),
        offset: int = Query(0, ge=0),
        limit: int = Query(20, ge=1, le=100),
        principal: Principal = Depends(authenticate),
    ):
        return service.records(
            principal, metric_id, period_start, period_end, mode, as_of, group, offset, limit,
            source=source, service=service_filter, rule_version=rule_version,
        )

    @router.get("/service-economics", operation_id="get_analytics_service_economics")
    def economics(period_start: str | None = None, period_end: str | None = None, mode: str = "module_data", as_of: str | None = None,
                  principal: Principal = Depends(authenticate)):
        return service.economics(principal, period_start, period_end, mode, as_of)

    def improvement_principal(request: Request, principal: Principal = Depends(authenticate)) -> Principal:
        if request.query_params:
            raise PlatformError(422, "IMPROVEMENT_INVALID", "改善請求只接受 JSON 本文。")
        return principal

    def resolve_idempotency_key(request: Request, *, required: bool, error_code: str) -> str | None:
        keys = request.headers.getlist("idempotency-key")
        if len(keys) > 1:
            raise PlatformError(422, error_code, "Idempotency-Key 標頭不得重複。")
        key = keys[0] if keys else None
        if key is None:
            if required:
                raise PlatformError(422, error_code, "此操作需要有效的 Idempotency-Key 標頭。")
            return None
        if not IDEMPOTENCY_PATTERN.fullmatch(key):
            raise PlatformError(422, error_code, "Idempotency-Key 標頭格式無效。")
        return key

    def merge_idempotency_key(request: Request, payload: dict, *, required: bool, error_code: str) -> dict:
        key = resolve_idempotency_key(request, required=required, error_code=error_code)
        if key is None:
            return payload
        if not isinstance(payload, dict):
            return payload
        if "idempotency_key" in payload:
            if payload["idempotency_key"] != key:
                raise PlatformError(422, error_code, "Idempotency-Key 標頭與本文 idempotency_key 不一致。")
            return payload
        return {**payload, "idempotency_key": key}

    def lookup_only(request: Request) -> bool:
        values = request.headers.getlist("Analytics-Lookup-Only")
        if values and values != ["true"]:
            raise PlatformError(422, "IMPROVEMENT_INVALID", "查回標頭只接受單一 true。")
        return bool(values)

    strict_headers = service.policy.contract_profile == "ux5_extended"

    @router.post("/improvements/preview", operation_id="preview_analytics_improvement")
    def preview(
        selection: dict,
        request: Request,
        principal: Principal = Depends(improvement_principal),
    ) -> Snapshot:
        resolve_idempotency_key(request, required=strict_headers, error_code="IMPROVEMENT_INVALID")
        return ImprovementHandoff(service).preview(principal, selection)

    @router.post("/improvements/submit", operation_id="submit_analytics_improvement")
    def submit(
        payload: dict,
        request: Request,
        principal: Principal = Depends(improvement_principal),
        ports: dict[str, CommandPort] = Depends(improvement_ports),
    ) -> Result:
        merged = merge_idempotency_key(request, payload, required=strict_headers, error_code="IMPROVEMENT_INVALID")
        return ImprovementHandoff(service, ports).submit(principal, merged, lookup_only=lookup_only(request))

    @router.post("/improvements/compare", operation_id="compare_analytics_improvement")
    def compare(
        payload: dict,
        request: Request,
        principal: Principal = Depends(improvement_principal),
        work_port: ImprovementWorkPort | None = Depends(improvement_work_port),
    ) -> ComparisonResult:
        resolve_idempotency_key(request, required=strict_headers, error_code="IMPROVEMENT_INVALID")
        return ImprovementHandoff(service, work_port=work_port).compare(principal, payload)

    @router.post("/data-gaps/dispatch", operation_id="dispatch_analytics_data_gap")
    def dispatch_data_gap(
        payload: dict,
        request: Request,
        principal: Principal = Depends(improvement_principal),
        ports: dict[str, DataGapCommandPort] = Depends(data_gap_ports),
    ) -> Result:
        merged = merge_idempotency_key(request, payload, required=strict_headers, error_code="DATA_GAP_INVALID")
        return DataGapHandoff(service, ports).dispatch(principal, merged, lookup_only=lookup_only(request))

    return router
