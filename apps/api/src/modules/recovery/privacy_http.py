"""Thin HTTP adapter over the existing UC-21-E PrivacyRequests core.

Not mounted by any shared app. A composer must call create_privacy_router() with an
authenticator and a PrivacyRequests instance whose ports are server-side. The adapter
holds no state machine, receipt or provider: it only maps the request onto the core's
execute/view/case_view and never accepts verification, policy, receipt or capability
fields from the caller.
"""
from __future__ import annotations

import json
import re
from typing import Literal, Protocol
from uuid import UUID

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from longhao_platform.store import IDEMPOTENCY_PATTERN
from longhao_platform.types import Command, PlatformError, Principal, Request as PlatformRequest

from .privacy import AGGREGATE, COMMAND, PrivacyRequests


PRIVACY_PATH = "/operations/privacy-requests"
MAX_BODY = 1024
JSON_TYPE = re.compile(r'application/json(?:[ \t]*;[ \t]*charset[ \t]*=[ \t]*(?:utf-8|"utf-8"))?', re.I | re.ASCII)


class Authenticator(Protocol):
    def authenticate(self, request: PlatformRequest) -> Principal: ...


class ActionInput(BaseModel):
    """Only the core's action vocabulary, approval target and original operation ID.

    Anything else (verified, role, tenant, capability, receipt, status) is a 422.
    """

    model_config = ConfigDict(extra="forbid", strict=True)

    action: Literal["receive", "refresh", "assess", "approve", "process", "reply", "lookup"]
    revision: int | None = Field(default=None, gt=0, lt=10**18)
    digest: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    operation_id: str | None = None


def _id(value: str) -> UUID:
    try:
        return UUID(value)
    except ValueError as exc:
        raise PlatformError(422, "PRIVACY_ID_INVALID", "請求識別碼須為 UUID。") from exc


def _headers(request: Request) -> tuple[int, str]:
    versions = request.headers.getlist("if-match")
    keys = request.headers.getlist("idempotency-key")
    if not versions or not keys:
        raise PlatformError(428, "PRIVACY_PRECONDITION_REQUIRED", "操作需提供 If-Match 與 Idempotency-Key。")
    # Version 0 is the not-yet-received aggregate, so receive may be sent with "0".
    if (len(versions) != 1 or len(keys) != 1
            or not re.fullmatch(r'"(0|[1-9][0-9]{0,17})"', versions[0])
            or not IDEMPOTENCY_PATTERN.fullmatch(keys[0])):
        raise PlatformError(422, "PRIVACY_PRECONDITION_INVALID", "操作版號或冪等鍵格式不正確。")
    types = request.headers.getlist("content-type")
    if len(types) != 1 or not JSON_TYPE.fullmatch(types[0].strip(" \t")):
        raise PlatformError(422, "PRIVACY_INPUT_INVALID", "操作內容須使用 UTF-8 JSON。")
    return int(versions[0][1:-1]), keys[0]


def _unique_fields(pairs: list[tuple[str, object]]) -> dict:
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise ValueError("Duplicate JSON field")
    return fields


async def _payload(request: Request) -> dict:
    raw = bytearray()
    async for chunk in request.stream():
        if len(raw) + len(chunk) > MAX_BODY:
            raise PlatformError(422, "PRIVACY_INPUT_INVALID", "操作內容超出允許容量。")
        raw.extend(chunk)
    try:
        fields = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_fields)
        body = ActionInput.model_validate(fields)
        if body.operation_id is not None and str(UUID(body.operation_id)) != body.operation_id:
            raise ValueError("Non-canonical operation ID")
    except (ValueError, RecursionError) as exc:
        raise PlatformError(422, "PRIVACY_INPUT_INVALID", "操作欄位不符合契約。") from exc
    expected = {"approve": ("revision", "digest"), "lookup": ("operation_id",)}.get(body.action, ())
    # Preserve explicit nulls until validation so they cannot become a different command.
    payload = body.model_dump(exclude_unset=True)
    if payload.keys() != {"action", *expected} or None in payload.values():
        raise PlatformError(422, "PRIVACY_INPUT_INVALID", "操作欄位不符合契約。")
    return payload


def _response(value: dict, *, replayed: bool | None = None) -> JSONResponse:
    headers = {"Cache-Control": "no-store"}
    if "version" in value:
        headers["ETag"] = f'"{value["version"]}"'
    if replayed is not None:
        headers["Idempotency-Replayed"] = str(replayed).lower()
    return JSONResponse(value, headers=headers)


def create_privacy_router(authenticator: Authenticator, privacy: PrivacyRequests) -> APIRouter:
    router = APIRouter(prefix=PRIVACY_PATH, tags=["M14"])

    def caller(request: Request) -> Principal:
        credentials = request.headers.getlist("authorization")
        if len(credentials) != 1 or "," in credentials[0]:
            raise PlatformError(401, "AUTHENTICATION_REQUIRED")
        if "x-tenant-id" in request.headers:
            raise PlatformError(400, "UNTRUSTED_TENANT_HEADER")
        actor = authenticator.authenticate(PlatformRequest(request.method, request.url.path, dict(request.headers)))
        if request.query_params:
            raise PlatformError(422, "PRIVACY_INPUT_INVALID", "此路徑不接受查詢參數。")
        return actor

    def context(request: Request, request_id: str) -> tuple[Principal, UUID]:
        return caller(request), _id(request_id)

    @router.get("", operation_id="list_privacy_requests")
    def list_privacy_requests(request: Request):
        return _response(privacy.list(caller(request)))

    @router.get("/{request_id}", operation_id="get_privacy_request")
    def get_privacy_request(request: Request, request_id: str):
        actor, uid = context(request, request_id)
        return _response(privacy.view(actor, uid))

    @router.get("/{request_id}/case", operation_id="get_privacy_request_case_view")
    def get_privacy_request_case_view(request: Request, request_id: str):
        actor, uid = context(request, request_id)
        return _response(privacy.case_view(actor, uid))

    @router.post("/{request_id}/actions", operation_id="act_on_privacy_request")
    async def act_on_privacy_request(request: Request, request_id: str):
        actor, uid = context(request, request_id)
        version, key = _headers(request)
        payload = await _payload(request)
        correlation = getattr(request.state, "correlation_id", None)
        extra = {"correlation_id": UUID(correlation)} if correlation else {}
        command = Command(COMMAND, AGGREGATE, uid, version, key, payload, **extra)
        result = privacy.execute(command, actor)
        return _response(
            {"request_id": str(uid), "version": result.version, **result.response},
            replayed=result.replayed,
        )

    return router
