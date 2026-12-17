"""Thin HTTP adapter over the existing UC-21-E PrivacyRequests core.

Not mounted by any shared app. A composer must call create_privacy_router() with an
authenticator and a PrivacyRequests instance whose ports are server-side. The adapter
holds no state machine, receipt or provider: it only maps the request onto the core's
execute/view/case_view and never accepts verification, policy, receipt or capability
fields from the caller.
"""
from __future__ import annotations

import re
from typing import Literal, Protocol
from uuid import UUID

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, ValidationError

from longhao_platform.types import Command, PlatformError, Principal, Request as PlatformRequest

from .privacy import AGGREGATE, COMMAND, PrivacyRequests


PRIVACY_PATH = "/operations/privacy-requests"
MAX_BODY = 1024


class Authenticator(Protocol):
    def authenticate(self, request: PlatformRequest) -> Principal: ...


class ActionInput(BaseModel):
    """Only the core's own action vocabulary and the two fields it already accepts.

    Anything else (verified, role, tenant, capability, receipt, status) is a 422.
    """

    model_config = ConfigDict(extra="forbid", strict=True)

    action: Literal["receive", "refresh", "assess", "approve", "process", "reply", "lookup"]
    revision: int | None = None
    digest: str | None = None
    operation_id: str | None = None


def _id(value: str) -> UUID:
    try:
        return UUID(value)
    except ValueError as exc:
        raise PlatformError(422, "PRIVACY_ID_INVALID", "請求識別碼須為 UUID。") from exc


def _headers(request: Request) -> tuple[int, str]:
    match, key = request.headers.get("if-match"), request.headers.get("idempotency-key")
    if match is None or key is None:
        raise PlatformError(428, "PRIVACY_PRECONDITION_REQUIRED", "操作需提供 If-Match 與 Idempotency-Key。")
    # Version 0 is the not-yet-received aggregate, so receive may be sent with "0".
    if not re.fullmatch(r'"(0|[1-9][0-9]{0,17})"', match) or not re.fullmatch(r"[A-Za-z0-9._:-]{8,128}", key):
        raise PlatformError(422, "PRIVACY_PRECONDITION_INVALID", "操作版號或冪等鍵格式不正確。")
    return int(match[1:-1]), key


def _payload(body: ActionInput) -> dict:
    expected = {"approve": ("revision", "digest"), "lookup": ("operation_id",)}.get(body.action, ())
    given = {k: v for k, v in body.model_dump().items() if k != "action" and v is not None}
    # Required fields must be present; the core re-validates types and values.
    if set(given) != set(expected):
        raise PlatformError(422, "PRIVACY_INPUT_INVALID", "操作欄位不符合契約。")
    return {"action": body.action, **given}


def create_privacy_router(authenticator: Authenticator, privacy: PrivacyRequests) -> APIRouter:
    router = APIRouter(prefix=PRIVACY_PATH, tags=["M14"])

    def principal(request: Request) -> Principal:
        return authenticator.authenticate(PlatformRequest(request.method, request.url.path, dict(request.headers)))

    @router.get("/{request_id}", operation_id="get_privacy_request")
    def get_privacy_request(request: Request, request_id: str):
        actor = principal(request)
        value = privacy.view(actor, _id(request_id))
        return JSONResponse(value, headers={"ETag": f'"{value["version"]}"'})

    @router.get("/{request_id}/case", operation_id="get_privacy_request_case_view")
    def get_privacy_request_case_view(request: Request, request_id: str):
        actor = principal(request)
        return JSONResponse(privacy.case_view(actor, _id(request_id)))

    @router.post("/{request_id}/actions", operation_id="act_on_privacy_request")
    async def act_on_privacy_request(request: Request, request_id: str):
        actor = principal(request)
        uid = _id(request_id)
        version, key = _headers(request)
        raw = await request.body()
        if len(raw) > MAX_BODY:
            raise PlatformError(422, "PRIVACY_INPUT_INVALID", "操作內容超出允許容量。")
        try:
            body = ActionInput.model_validate_json(raw)
        except ValidationError as exc:
            raise PlatformError(422, "PRIVACY_INPUT_INVALID", "操作欄位不符合契約。") from exc
        correlation = getattr(request.state, "correlation_id", None)
        extra = {"correlation_id": UUID(correlation)} if correlation else {}
        command = Command(COMMAND, AGGREGATE, uid, version, key, _payload(body), **extra)
        result = privacy.execute(command, actor)
        return JSONResponse(
            {"request_id": str(uid), "version": result.version, **result.response},
            headers={"ETag": f'"{result.version}"', "Idempotency-Replayed": str(result.replayed).lower()},
        )

    return router
