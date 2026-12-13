"""Frame 21 is read-only. Tenant and roles always come from PlatformRuntime."""
from __future__ import annotations

from collections.abc import Callable

from fastapi import APIRouter, Depends, Query

from longhao_platform.types import Principal

from .service import AnalyticsService


def analytics_router(service: AnalyticsService, authenticate: Callable[..., Principal]) -> APIRouter:
    router = APIRouter(prefix="/analytics", tags=["M14"])

    @router.get("/metrics", operation_id="list_analytics_metrics")
    def metrics(period_start: str | None = None, period_end: str | None = None, mode: str = "module_data", as_of: str | None = None,
                principal: Principal = Depends(authenticate)):
        return service.view(principal, period_start, period_end, mode, as_of)

    @router.get("/metrics/{metric_id}/records", operation_id="list_analytics_metric_records")
    def records(
        metric_id: str, period_start: str | None = None, period_end: str | None = None, mode: str = "module_data", as_of: str | None = None,
        group: str | None = Query(None, max_length=200), offset: int = Query(0, ge=0), limit: int = Query(20, ge=1, le=100),
        principal: Principal = Depends(authenticate),
    ):
        return service.records(principal, metric_id, period_start, period_end, mode, as_of, group, offset, limit)

    @router.get("/service-economics", operation_id="get_analytics_service_economics")
    def economics(period_start: str | None = None, period_end: str | None = None, mode: str = "module_data", as_of: str | None = None,
                  principal: Principal = Depends(authenticate)):
        return service.economics(principal, period_start, period_end, mode, as_of)

    return router
