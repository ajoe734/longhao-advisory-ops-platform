"""UC-21-D HTTP proposal. Only the isolated test app mounts this router."""
from __future__ import annotations

import json
import re
from uuid import UUID, uuid4

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from longhao_platform.app import Authenticator
from longhao_platform.store import IDEMPOTENCY_PATTERN
from longhao_platform.types import Command, PlatformError, Principal, Request as PlatformRequest

from .security_incident import AGGREGATE, COMMAND, SecurityIncidents


INCIDENT_PATH = "/operations/security-incidents"
MAX_BODY = 1024
JSON_TYPE = re.compile(r'application/json(?:[ \t]*;[ \t]*charset[ \t]*=[ \t]*(?:utf-8|"utf-8"))?', re.I | re.ASCII)


def _id(value: str) -> UUID:
    try:
        return UUID(value)
    except ValueError as exc:
        raise PlatformError(422, "INCIDENT_ID_INVALID", "識別碼須為 UUID。") from exc


def _headers(request: Request) -> tuple[int, str]:
    versions = request.headers.getlist("if-match")
    keys = request.headers.getlist("idempotency-key")
    if not versions or not keys:
        raise PlatformError(428, "INCIDENT_PRECONDITION_REQUIRED", "操作需提供 If-Match 與 Idempotency-Key。")
    if (len(versions) != 1 or len(keys) != 1
            or not re.fullmatch(r'"(0|[1-9][0-9]{0,17})"', versions[0])
            or not IDEMPOTENCY_PATTERN.fullmatch(keys[0])):
        raise PlatformError(422, "INCIDENT_PRECONDITION_INVALID", "操作版號或冪等鍵格式不正確。")
    types = request.headers.getlist("content-type")
    if len(types) != 1 or not JSON_TYPE.fullmatch(types[0].strip(" \t")):
        raise PlatformError(422, "INCIDENT_INPUT_INVALID", "操作內容須使用 UTF-8 JSON。")
    return int(versions[0][1:-1]), keys[0]


def _unique_fields(pairs: list[tuple[str, object]]) -> dict:
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise ValueError("Duplicate field")
    return fields


async def _payload(request: Request) -> dict:
    raw = bytearray()
    async for chunk in request.stream():
        if len(raw) + len(chunk) > MAX_BODY:
            raise PlatformError(422, "INCIDENT_INPUT_INVALID", "操作內容超出允許容量。")
        raw.extend(chunk)
    try:
        fields = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_fields)
        # Match the entire wire shape. Never drop nulls, coerce values or replace an original ID.
        match fields:
            case {"action": "assess" | "approve", "digest": str(digest)} if len(fields) == 2:
                if re.fullmatch("[0-9a-f]{64}", digest):
                    return fields
            case {"action": "lookup", "operation_id": str(operation)} if len(fields) == 2:
                if str(UUID(operation)) == operation:
                    return fields
            case {"action": "contain" | "preserve" | "verify"} if len(fields) == 1:
                return fields
    except ValueError:
        pass
    raise PlatformError(422, "INCIDENT_INPUT_INVALID", "操作欄位不符合契約。")


def _response(value: dict, *, replayed: bool | None = None) -> JSONResponse:
    headers = {"Cache-Control": "no-store"}
    if "version" in value:
        headers["ETag"] = f'"{value["version"]}"'
    if replayed is not None:
        headers["Idempotency-Replayed"] = str(replayed).lower()
    return JSONResponse(value, headers=headers)


def create_security_incident_router(authenticator: Authenticator, incidents: SecurityIncidents) -> APIRouter:
    router = APIRouter(prefix=INCIDENT_PATH, tags=["M14"])

    def caller(request: Request) -> Principal:
        if len(request.headers.getlist("authorization")) > 1:
            raise PlatformError(401, "AUTHENTICATION_REQUIRED")
        actor = authenticator.authenticate(PlatformRequest(request.method, request.url.path, dict(request.headers)))
        # No query grammar on these routes, even for fragments discarded by a query parser.
        if request.scope.get("query_string"):
            raise PlatformError(422, "INCIDENT_INPUT_INVALID", "此路徑不接受查詢參數。")
        return actor

    def context(request: Request, incident_id: str) -> tuple[Principal, UUID]:
        return caller(request), _id(incident_id)

    @router.get("", operation_id="list_security_incidents")
    def listing(request: Request):
        return _response(incidents.list(caller(request)))

    @router.get("/{incident_id}", operation_id="get_security_incident")
    def view(request: Request, incident_id: str):
        actor, uid = context(request, incident_id)
        return _response(incidents.view(actor, uid))

    @router.get("/{incident_id}/investigation", operation_id="get_security_incident_investigation")
    def investigation(request: Request, incident_id: str):
        actor, uid = context(request, incident_id)
        return _response(incidents.investigation(actor, uid))

    @router.get("/{incident_id}/notices/{operation_id}", operation_id="get_security_incident_approved_notice")
    def approved_notice(request: Request, incident_id: str, operation_id: str):
        actor, uid = context(request, incident_id)
        return _response(incidents.approved_notice(actor, uid, _id(operation_id)))

    @router.post("/{incident_id}/actions", operation_id="act_on_security_incident")
    async def act(request: Request, incident_id: str):
        actor, uid = context(request, incident_id)
        version, key = _headers(request)
        fields = await _payload(request)
        correlation = getattr(request.state, "correlation_id", None)
        command = Command(COMMAND, AGGREGATE, uid, version, key, fields,
                          correlation_id=UUID(str(correlation)) if correlation else uuid4())
        result = incidents.execute(command, actor)
        return _response({"incident_id": str(uid), "version": result.version, "action": result.response["action"]},
                         replayed=result.replayed)

    return router
