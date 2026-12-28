"""Proposed S15.3 routes. The platform owns identity resolution and problem responses."""
from __future__ import annotations

import json
import re
from uuid import UUID, uuid4

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from longhao_platform.app import Authenticator
from longhao_platform.store import IDEMPOTENCY_PATTERN
from longhao_platform.types import PlatformError, Principal, Request as PlatformRequest

from .domain import APPROVE, CREATE, SUBMIT, VERIFY
from .service import Payables


def _unique(pairs: list[tuple[str, object]]) -> dict:
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise ValueError("duplicate field")
    return fields


async def body(request: Request, limit: int = 4096) -> dict:
    types = request.headers.getlist("content-type")
    if len(types) != 1 or types[0].partition(";")[0].strip().lower() != "application/json":
        raise PlatformError(422, "PAYABLE_INPUT_INVALID")
    data = bytearray()
    async for chunk in request.stream():
        if len(data) + len(chunk) > limit:
            raise PlatformError(422, "PAYABLE_INPUT_INVALID")
        data.extend(chunk)
    try:
        payload = json.loads(data.decode("utf-8"), object_pairs_hook=_unique)
    except (ValueError, RecursionError):
        raise PlatformError(422, "PAYABLE_INPUT_INVALID") from None
    if not isinstance(payload, dict):
        raise PlatformError(422, "PAYABLE_INPUT_INVALID")
    return payload


def authenticate(authenticator: Authenticator, request: Request) -> Principal:
    auth = request.headers.getlist("authorization")
    if len(auth) != 1 or "," in auth[0]:
        raise PlatformError(401, "AUTHENTICATION_REQUIRED")
    if "x-tenant-id" in request.headers:
        raise PlatformError(400, "UNTRUSTED_TENANT_HEADER")
    return authenticator.authenticate(PlatformRequest(request.method, request.url.path, dict(request.headers)))


def preconditions(request: Request) -> tuple[int, str]:
    """The expected version and the replay key of one command."""
    versions = request.headers.getlist("if-match")
    keys = request.headers.getlist("idempotency-key")
    if not versions or not keys:
        raise PlatformError(428, "PAYABLE_PRECONDITION_REQUIRED")
    if (len(versions) != 1 or len(keys) != 1 or not IDEMPOTENCY_PATTERN.fullmatch(keys[0])
            or not re.fullmatch(r'"(0|[1-9][0-9]{0,17})"', versions[0])):
        raise PlatformError(422, "PAYABLE_PRECONDITION_INVALID")
    return int(versions[0][1:-1]), keys[0]


def correlation(request: Request) -> UUID:
    return UUID(request.state.correlation_id) if hasattr(request.state, "correlation_id") else uuid4()


def create_router(service: Payables, authenticator: Authenticator) -> APIRouter:
    router = APIRouter(prefix="/finance/payables", tags=["M14"])

    def principal(request: Request) -> Principal:
        actor = authenticate(authenticator, request)
        if request.query_params:
            raise PlatformError(422, "PAYABLE_INPUT_INVALID")
        return actor

    async def write(request: Request, name: str, uid: UUID | None = None) -> JSONResponse:
        actor = principal(request)
        version, key = preconditions(request)
        result = service.execute(actor, name, await body(request), uid=uid, expected_version=version, key=key,
                                 correlation_id=correlation(request))
        return JSONResponse(result.response, status_code=201 if name == CREATE else 200, headers={
            "ETag": f'"{result.version}"', "Idempotency-Replayed": str(result.replayed).lower(),
            "Cache-Control": "no-store",
        })

    @router.post("", operation_id="create_payable", status_code=201)
    async def create(request: Request):
        return await write(request, CREATE)

    @router.post("/{payable_id}/verification", operation_id="verify_payable")
    async def verify(request: Request, payable_id: UUID):
        return await write(request, VERIFY, payable_id)

    @router.post("/{payable_id}/submission", operation_id="submit_payable")
    async def submit(request: Request, payable_id: UUID):
        return await write(request, SUBMIT, payable_id)

    @router.post("/{payable_id}/approval", operation_id="approve_payable")
    async def approve(request: Request, payable_id: UUID):
        return await write(request, APPROVE, payable_id)

    @router.get("/{payable_id}", operation_id="get_payable")
    def read(request: Request, payable_id: UUID):
        data = service.read(principal(request), payable_id)
        return JSONResponse(data, headers={"ETag": f'"{data["version"]}"', "Cache-Control": "no-store"})

    return router
