"""UC-21-F HTTP proposal. Composition and all vendor authority stay server-side."""
from __future__ import annotations

import json
import re
from uuid import UUID, uuid4

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from longhao_platform.app import Authenticator
from longhao_platform.store import IDEMPOTENCY_PATTERN
from longhao_platform.types import Command, PlatformError, Principal, Request as PlatformRequest

from .vendor import AGGREGATE, COMMAND, VendorGovernance


VENDOR_PATH = "/operations/vendor-engagements"
MAX_BODY = 1024


def _engagement(value: str) -> UUID:
    try:
        uid = UUID(value)
    except ValueError as exc:
        raise PlatformError(422, "VENDOR_ID_INVALID") from exc
    if str(uid) != value:
        raise PlatformError(422, "VENDOR_ID_INVALID")
    return uid


def _preconditions(request: Request) -> tuple[int, str]:
    versions = request.headers.getlist("if-match")
    keys = request.headers.getlist("idempotency-key")
    if not versions or not keys:
        raise PlatformError(428, "VENDOR_PRECONDITION_REQUIRED")
    # Version zero identifies the initial submission on a known engagement.
    if (len(versions) != 1 or len(keys) != 1
            or not re.fullmatch(r'"(0|[1-9][0-9]{0,17})"', versions[0])
            or not IDEMPOTENCY_PATTERN.fullmatch(keys[0])):
        raise PlatformError(422, "VENDOR_PRECONDITION_INVALID")
    return int(versions[0][1:-1]), keys[0]


def _unique_fields(pairs: list[tuple[str, object]]) -> dict:
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise ValueError("Duplicate JSON field")
    return fields


async def _payload(request: Request) -> dict:
    types = request.headers.getlist("content-type")
    if (request.query_params or len(types) != 1
            or types[0].partition(";")[0].strip().lower() != "application/json"):
        raise PlatformError(422, "VENDOR_INPUT_INVALID")
    raw = bytearray()
    async for chunk in request.stream():
        if len(raw) + len(chunk) > MAX_BODY:
            raise PlatformError(422, "VENDOR_INPUT_INVALID")
        raw.extend(chunk)
    try:
        fields = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_fields)
    except (ValueError, RecursionError) as exc:
        raise PlatformError(422, "VENDOR_INPUT_INVALID") from exc
    if not isinstance(fields, dict):
        raise PlatformError(422, "VENDOR_INPUT_INVALID")
    if "revision" in fields and (type(fields["revision"]) is not int or not 0 < fields["revision"] < 10**18):
        raise PlatformError(422, "VENDOR_INPUT_INVALID")
    # Pass the entire object, including explicit nulls. VendorGovernance.execute
    # validates the exact field set, action and digests before any port or receipt.
    return fields


def _response(value: dict, *, replayed: bool | None = None) -> JSONResponse:
    headers = {"Cache-Control": "no-store"}
    if "version" in value:
        headers["ETag"] = f'"{value["version"]}"'
    if replayed is not None:
        headers["Idempotency-Replayed"] = str(replayed).lower()
    return JSONResponse(value, headers=headers)


def create_vendor_router(authenticator: Authenticator, governance: VendorGovernance) -> APIRouter:
    router = APIRouter(prefix=VENDOR_PATH, tags=["M14"])

    def principal(request: Request) -> Principal:
        credentials = request.headers.getlist("authorization")
        if len(credentials) != 1 or "," in credentials[0]:
            raise PlatformError(401, "AUTHENTICATION_REQUIRED")
        if "x-tenant-id" in request.headers:
            raise PlatformError(400, "UNTRUSTED_TENANT_HEADER")
        return authenticator.authenticate(PlatformRequest(request.method, request.url.path, dict(request.headers)))

    @router.get("", operation_id="list_vendor_engagements")
    def listing(request: Request):
        actor = principal(request)
        if request.query_params:
            raise PlatformError(422, "VENDOR_INPUT_INVALID")
        return _response(governance.list(actor))

    @router.get("/{engagement_id}", operation_id="get_vendor_engagement")
    def view(request: Request, engagement_id: str):
        actor = principal(request)
        uid = _engagement(engagement_id)
        if request.query_params:
            raise PlatformError(422, "VENDOR_INPUT_INVALID")
        return _response(governance.view(actor, uid))

    @router.get("/{engagement_id}/eligible", operation_id="get_vendor_eligibility")
    def eligible(request: Request, engagement_id: str):
        actor = principal(request)
        uid = _engagement(engagement_id)
        query = request.query_params
        revision, digest = query.get("revision", ""), query.get("digest", "")
        if (len(query.multi_items()) != 2 or not re.fullmatch("[1-9][0-9]{0,17}", revision)
                or not re.fullmatch("[0-9a-f]{64}", digest)):
            raise PlatformError(422, "VENDOR_INPUT_INVALID")
        allowed = governance.eligible(actor, uid, revision=int(revision), digest=digest)
        return _response({"eligible": allowed})

    @router.post("/{engagement_id}/actions", operation_id="act_on_vendor_engagement")
    async def act(request: Request, engagement_id: str):
        actor = principal(request)
        uid = _engagement(engagement_id)
        version, key = _preconditions(request)
        fields = await _payload(request)
        correlation = getattr(request.state, "correlation_id", None)
        command = Command(COMMAND, AGGREGATE, uid, version, key, fields,
                          correlation_id=UUID(str(correlation)) if correlation else uuid4())
        result = governance.execute(command, actor)
        return _response({"engagement_id": str(uid), "version": result.version, **result.response},
                         replayed=result.replayed)

    return router
