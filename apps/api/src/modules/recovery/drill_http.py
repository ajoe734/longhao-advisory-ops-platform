"""UC-21-G HTTP boundary. Batches, targets and results always come from the server."""
from __future__ import annotations

import json
import re
from uuid import UUID, uuid4

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from longhao_platform.app import Authenticator
from longhao_platform.store import IDEMPOTENCY_PATTERN
from longhao_platform.types import Command, PlatformError, Principal, Request as PlatformRequest

from .drill import AGGREGATE, COMMAND, RecoveryDrills


DRILL_PATH = "/operations/recovery-drills"
MAX_BODY = 1024


def _id(value: str) -> UUID:
    try:
        uid = UUID(value)
    except ValueError as exc:
        raise PlatformError(422, "DRILL_ID_INVALID", "識別碼須為 UUID。") from exc
    if str(uid) != value:
        raise PlatformError(422, "DRILL_ID_INVALID", "識別碼須為 UUID。")
    return uid


def _headers(request: Request) -> tuple[int, str]:
    versions, keys = request.headers.getlist("if-match"), request.headers.getlist("idempotency-key")
    if not versions or not keys:
        raise PlatformError(428, "DRILL_PRECONDITION_REQUIRED", "操作需提供 If-Match 與 Idempotency-Key。")
    if (len(versions) != 1 or len(keys) != 1 or not re.fullmatch(r'"(0|[1-9][0-9]{0,17})"', versions[0])
            or not IDEMPOTENCY_PATTERN.fullmatch(keys[0])):
        raise PlatformError(422, "DRILL_PRECONDITION_INVALID", "操作版號或冪等鍵格式不正確。")
    return int(versions[0][1:-1]), keys[0]


def _unique_fields(pairs: list[tuple[str, object]]) -> dict:
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise ValueError("Duplicate field")
    return fields


async def _payload(request: Request) -> dict:
    types = request.headers.getlist("content-type")
    if len(types) != 1 or types[0].partition(";")[0].strip().lower() != "application/json":
        raise PlatformError(422, "DRILL_INPUT_INVALID", "操作內容須使用 UTF-8 JSON。")
    raw = bytearray()
    async for chunk in request.stream():
        if len(raw) + len(chunk) > MAX_BODY:
            raise PlatformError(422, "DRILL_INPUT_INVALID", "操作內容超出允許容量。")
        raw.extend(chunk)
    try:
        fields = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_fields)
    except (ValueError, RecursionError) as exc:
        raise PlatformError(422, "DRILL_INPUT_INVALID", "操作欄位不符合契約。") from exc
    if not isinstance(fields, dict):
        raise PlatformError(422, "DRILL_INPUT_INVALID", "操作欄位不符合契約。")
    # RecoveryDrills checks the exact field set for the action before reading any source.
    return fields


def _response(value: dict, *, replayed: bool | None = None) -> JSONResponse:
    headers = {"Cache-Control": "no-store"}
    if "version" in value:
        headers["ETag"] = f'"{value["version"]}"'
    if replayed is not None:
        headers["Idempotency-Replayed"] = str(replayed).lower()
    return JSONResponse(value, headers=headers)


def create_drill_router(authenticator: Authenticator, drills: RecoveryDrills) -> APIRouter:
    router = APIRouter(prefix=DRILL_PATH, tags=["M14"])

    def caller(request: Request) -> Principal:
        credentials = request.headers.getlist("authorization")
        if len(credentials) != 1 or "," in credentials[0]:
            raise PlatformError(401, "AUTHENTICATION_REQUIRED")
        if "x-tenant-id" in request.headers:
            raise PlatformError(400, "UNTRUSTED_TENANT_HEADER")
        actor = authenticator.authenticate(PlatformRequest(request.method, request.url.path, dict(request.headers)))
        if request.scope.get("query_string"):
            raise PlatformError(422, "DRILL_INPUT_INVALID", "此路徑不接受查詢參數。")
        return actor

    @router.get("", operation_id="list_recovery_drills")
    def listing(request: Request):
        return _response(drills.list(caller(request), uuid4()))

    @router.get("/{drill_id}", operation_id="get_recovery_drill")
    def view(request: Request, drill_id: str):
        actor = caller(request)
        return _response(drills.view(actor, _id(drill_id)))

    @router.post("/{drill_id}/actions", operation_id="act_on_recovery_drill")
    async def act(request: Request, drill_id: str):
        actor = caller(request)
        uid = _id(drill_id)
        version, key = _headers(request)
        fields = await _payload(request)
        correlation = getattr(request.state, "correlation_id", None)
        command = Command(COMMAND, AGGREGATE, uid, version, key, fields,
                          correlation_id=UUID(str(correlation)) if correlation else uuid4())
        result = drills.execute(command, actor)
        return _response({"drill_id": str(uid), "version": result.version, **result.response},
                         replayed=result.replayed)

    return router
