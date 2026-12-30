"""Frame 21 analytics reads and delegated improvement handoff."""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
import re

from pydantic import Field

from fastapi import APIRouter, Depends, Query, Request

from longhao_platform.store import IDEMPOTENCY_PATTERN
from longhao_platform.types import PlatformError, Principal

from .improvement_handoff import (
    CommandPort, ComparisonResult, DataGapCommandPort, DataGapHandoff,
    ImprovementHandoff, ImprovementWorkPort, Model, Result, Snapshot,
    can_access_improvements, read_authorized_work,
)
from .service import AnalyticsService
from .cost_statement_port import CostStatementPort
from .domain import ALL_BY_ID, AnnualReviewReceiptPort, CustomerResultPort, ForecastPort


class HandoffAccess(Model):
    """Owner-authorized versions and candidate work IDs for this identity only."""

    tenant_id: str
    actor_id: str
    improvement_version: int | None = Field(default=None, ge=0)
    data_gap_version: int | None = Field(default=None, ge=0)
    work_ids: tuple[str, ...] = Field(default=(), max_length=100)


@dataclass(frozen=True)
class AnalyticsBindings:
    """Host injection only. Missing providers grant no actions or synthetic data."""

    improvements: dict[str, CommandPort] = field(default_factory=dict)
    data_gaps: dict[str, DataGapCommandPort] = field(default_factory=dict)
    work: ImprovementWorkPort | None = None
    access: Callable[[Principal], HandoffAccess | None] | None = None
    costs: CostStatementPort | None = None
    customer_results: CustomerResultPort | None = None
    forecast: ForecastPort | None = None
    annual_receipts: AnnualReviewReceiptPort | None = None

    def context(self, principal: Principal) -> dict | None:
        if not self.access:
            return None
        access = self.access(principal)
        if access is None:
            return None
        if (not isinstance(access, HandoffAccess) or access.tenant_id != str(principal.tenant_id)
                or access.actor_id != str(principal.actor_id)):
            raise PlatformError(403, "IMPROVEMENT_SOURCE_DENIED")
        works = []
        if self.work:
            for work_id in dict.fromkeys(access.work_ids):
                try:
                    record = read_authorized_work(self.work, principal, work_id)
                except PlatformError as exc:
                    if exc.status not in (403, 404):
                        raise
                    continue
                works.append(dict(work_id=record.work_id, metric=record.selection.metric,
                                  observe_from=record.observe_from, observe_until=record.observe_until))
        can_dispatch = self.data_gaps and any(principal.roles & d.detail_roles for d in ALL_BY_ID.values())
        return dict(
            improvement_version=access.improvement_version if can_access_improvements(principal, self.improvements) else None,
            data_gap_version=access.data_gap_version if can_dispatch else None,
            works=works,
        )


def _bindings(request: Request) -> AnalyticsBindings:
    return getattr(request.app.state, "analytics_bindings", None) or AnalyticsBindings()


def improvement_ports(request: Request) -> dict[str, CommandPort]:
    return _bindings(request).improvements


def data_gap_ports(request: Request) -> dict[str, DataGapCommandPort]:
    return _bindings(request).data_gaps


def improvement_work_port(request: Request) -> ImprovementWorkPort | None:
    return _bindings(request).work


def analytics_router(service: AnalyticsService, authenticate: Callable[..., Principal]) -> APIRouter:
    router = APIRouter(prefix="/analytics", tags=["M14"])

    @router.get("/metrics", operation_id="list_analytics_metrics")
    def metrics(
        request: Request,
        period_start: str | None = None,
        period_end: str | None = None,
        mode: str = "module_data",
        as_of: str | None = None,
        source: str | None = Query(None, max_length=160),
        service_filter: str | None = Query(None, alias="service", max_length=160),
        rule_version: str | None = Query(None, max_length=160),
        principal: Principal = Depends(authenticate),
    ):
        overview = service.view(
            principal, period_start, period_end, mode, as_of,
            source=source, service=service_filter, rule_version=rule_version,
        )

        if mode == "module_data" and service.policy.contract_profile == "ux5_extended":
            try:
                context = _bindings(request).context(principal)
            except (ConnectionError, TimeoutError):
                context = None
            if context is not None:
                overview["handoff"] = context
        return overview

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

    _IF_MATCH_PATTERN = re.compile(r'^"(0|[1-9][0-9]{0,17})"$')

    def resolve_if_match(request: Request, *, required: bool, error_code: str) -> int | None:
        values = request.headers.getlist("if-match")
        if len(values) > 1:
            raise PlatformError(422, error_code, "If-Match 標頭不得重複。")
        if not values:
            if required:
                raise PlatformError(428, error_code, "此操作需要強 ETag If-Match 標頭。")
            return None
        match = _IF_MATCH_PATTERN.fullmatch(values[0])
        if match is None:
            raise PlatformError(422, error_code, "If-Match 標頭須為非負整數強 ETag。")
        return int(match.group(1))

    def merge_if_match(request: Request, payload: dict, *, required: bool, error_code: str) -> dict:
        version = resolve_if_match(request, required=required, error_code=error_code)
        if version is None or not isinstance(payload, dict):
            return payload
        if "expected_version" in payload:
            if type(payload["expected_version"]) is not int or payload["expected_version"] != version:
                raise PlatformError(422, error_code, "If-Match 標頭與本文 expected_version 不一致。")
            return payload
        return {**payload, "expected_version": version}

    def lookup_only(request: Request, code: str) -> bool:
        values = request.headers.getlist("Analytics-Lookup-Only")
        if values and values != ["true"]:
            raise PlatformError(422, code, "查回標頭只接受單一 true。")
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
        merged = merge_if_match(request, merged, required=strict_headers, error_code="IMPROVEMENT_INVALID")
        return ImprovementHandoff(service, ports).submit(principal, merged, lookup_only=lookup_only(request, "IMPROVEMENT_INVALID"))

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
        merged = merge_if_match(request, merged, required=strict_headers, error_code="DATA_GAP_INVALID")
        return DataGapHandoff(service, ports).dispatch(principal, merged, lookup_only=lookup_only(request, "DATA_GAP_INVALID"))

    return router
