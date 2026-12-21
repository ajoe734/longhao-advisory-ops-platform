"""Published People adjunct operations for the shared staff workbench."""
from __future__ import annotations

from collections.abc import Callable
import re

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse

from longhao_platform.types import PlatformError, Principal

from .inputs import invalid, work_query
from .service import PeopleService, Result

ETAG = re.compile(rb'"([1-9][0-9]{0,8})"')


def people_router(service: PeopleService | None, auth: Callable[..., Principal]) -> APIRouter:
    router = APIRouter(prefix="/people", tags=["M11"])

    def configured() -> PeopleService:
        if service is None:
            raise PlatformError(503, "PEOPLE_POLICY_NOT_CONFIGURED", "正式人員授權制度待公司核定。")
        return service

    def response(result: Result, status=200, command=False):
        headers = {"ETag": f'"{result.revision}"'} if result.revision is not None else {}
        if command:
            headers["Idempotency-Replayed"] = str(result.replayed).lower()
        return JSONResponse(result.body, status_code=status, headers=headers)

    async def inputs(request: Request):
        # A receipt replay skips CAS, so require one strong version before dispatch.
        headers = request.headers.raw
        versions = [value for name, value in headers if name.lower() == b"if-match"]
        if not versions:
            raise PlatformError(428, "PEOPLE_VERSION_REQUIRED", "此操作需要 If-Match。")
        match = ETAG.fullmatch(versions[0]) if len(versions) == 1 else None
        if match is None:
            raise invalid("If-Match 須提供唯一的整數版本 ETag")
        keys = [value for name, value in headers if name.lower() == b"idempotency-key"]
        if len(keys) > 1:
            raise invalid("Idempotency-Key 格式不符")
        # Keep missing and single keys on the existing service validation path.
        key = keys[0].decode("latin-1") if keys else ""
        try:
            body = await request.json()
        except ValueError as exc:
            raise invalid("請提供 JSON 命令") from exc
        return body, int(match[1]), key

    @router.get("/staff", operation_id="list_people_staff")
    def list_staff(principal: Principal = Depends(auth)):
        return response(configured().list_staff(principal))

    @router.get("/staff/{staff_id}", operation_id="get_people_staff")
    def get_staff(staff_id: str, principal: Principal = Depends(auth)):
        return response(configured().get_staff(principal, staff_id))

    @router.post("/staff/{staff_id}/changes", operation_id="request_people_change")
    async def request_change(staff_id: str, request: Request, principal: Principal = Depends(auth)):
        return response(configured().request_change(principal, staff_id, *await inputs(request)), 201, command=True)

    @router.post("/changes/{change_id}/decision", operation_id="decide_people_change")
    async def decide_change(change_id: str, request: Request, principal: Principal = Depends(auth)):
        return response(configured().decide_change(principal, change_id, *await inputs(request)), command=True)

    @router.get("/work-items", operation_id="list_people_work_items")
    def list_work(request: Request, principal: Principal = Depends(auth)):
        return response(configured().list_work(
            principal, report_version_id=work_query(request.query_params.multi_items()),
        ))

    @router.post("/work-items/{report_version_id}/actions", operation_id="change_people_work_item")
    async def change_work(report_version_id: str, request: Request, principal: Principal = Depends(auth)):
        return response(configured().change_work(principal, report_version_id, *await inputs(request)), command=True)

    return router
