"""UC-13 fixed quotes. The isolated composer supplies both identity and authorized commands."""
from __future__ import annotations

import json
import re
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse

from longhao_platform.app import Authenticator
from longhao_platform.store import IDEMPOTENCY_PATTERN
from longhao_platform.types import Command, PlatformError, Principal, Request as PlatformRequest

from .commands import QuoteCommands


MAX_BODY = 1024
REFERENCE = re.compile(r"[A-Za-z0-9._:-]{1,128}")


def _quote_id(value: str) -> UUID:
    try:
        uid = UUID(value)
    except ValueError as exc:
        raise PlatformError(422, "INVALID_QUOTE_REFERENCE") from exc
    if str(uid) != value:
        raise PlatformError(422, "INVALID_QUOTE_REFERENCE")
    return uid


def _required(request: Request, header: str) -> str:
    values = request.headers.getlist(header)
    if not values:
        raise PlatformError(428, "QUOTE_PRECONDITION_REQUIRED")
    if len(values) != 1:
        raise PlatformError(422, "INVALID_QUOTE_PRECONDITION")
    return values[0]


def _version(value: str) -> int:
    if not re.fullmatch(r"[1-9][0-9]{0,9}", value) or int(value) >= 2**31:
        raise PlatformError(422, "INVALID_QUOTE_VERSION")
    return int(value)


def _expected(request: Request, *, create: bool = False) -> int:
    tag = _required(request, "if-match")
    if create:
        if tag != '"0"':
            raise PlatformError(422, "INVALID_QUOTE_VERSION")
        return 0
    if not re.fullmatch(r'"[0-9]{1,10}"', tag):
        raise PlatformError(422, "INVALID_QUOTE_VERSION")
    return _version(tag[1:-1])


def _unique_fields(pairs: list[tuple[str, object]]) -> dict:
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise ValueError("duplicate JSON member")
    return fields


async def _references(request: Request, fields: set[str]) -> dict[str, str]:
    media = request.headers.getlist("content-type")
    if len(media) != 1 or media[0].partition(";")[0].strip().lower() != "application/json":
        raise PlatformError(415, "QUOTE_JSON_REQUIRED")
    raw = bytearray()
    async for chunk in request.stream():
        if len(raw) + len(chunk) > MAX_BODY:
            raise PlatformError(422, "INVALID_QUOTE_REFERENCES")
        raw.extend(chunk)
    try:
        body = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_fields)
    except (ValueError, RecursionError) as exc:
        raise PlatformError(422, "INVALID_QUOTE_REFERENCES") from exc
    if (not isinstance(body, dict) or body.keys() != fields
            or any(not isinstance(ref, str) or not REFERENCE.fullmatch(ref) for ref in body.values())):
        raise PlatformError(422, "INVALID_QUOTE_REFERENCES")
    return body


def _response(body: dict, *, status: int = 200, replayed: bool | None = None) -> JSONResponse:
    headers = {"Cache-Control": "no-store"}
    if "version" in body:
        headers["ETag"] = f'"{body["version"]}"'
    if replayed is not None:
        headers["Idempotency-Replayed"] = str(replayed).lower()
    return JSONResponse(body, status_code=status, headers=headers)


def create_quote_router(authenticator: Authenticator, commands: QuoteCommands | None) -> APIRouter:
    """Pass None when server authorities cannot be composed. Never substitute synthetic approvals."""
    router = APIRouter(prefix="/pricing/quotes", tags=["M02"])

    async def authorize(request: Request) -> tuple[QuoteCommands, Principal]:
        if len(request.headers.getlist("authorization")) > 1:
            raise PlatformError(401, "AUTHENTICATION_REQUIRED")
        identity = PlatformRequest(request.method, request.url.path, dict(request.headers))
        actor = await run_in_threadpool(authenticator.authenticate, identity)
        if commands is None:
            raise PlatformError(503, "QUOTE_AUTHORITY_UNAVAILABLE")
        if request.method == "GET":
            async for chunk in request.stream():
                if chunk:
                    raise PlatformError(422, "INVALID_QUOTE_REFERENCE")
        return commands, actor

    def write(suffix: str, operation: str, fields: set[str]) -> None:
        create = operation == "create_quote"
        status = 201 if create else 200

        @router.post("/{quote_id}" + suffix, operation_id=operation, status_code=status)
        async def submit(request: Request, quote_id: str, access=Depends(authorize)):
            service, actor = access
            uid = _quote_id(quote_id)
            version = _expected(request, create=create)
            key = _required(request, "idempotency-key")
            if not IDEMPOTENCY_PATTERN.fullmatch(key):
                raise PlatformError(422, "INVALID_QUOTE_PRECONDITION")
            if request.query_params:
                raise PlatformError(422, "INVALID_QUOTE_REFERENCE")
            payload = await _references(request, fields)
            correlation = getattr(request.state, "correlation_id", None)
            command = Command(operation, "fixed_quote", uid, version, key, payload,
                              correlation_id=UUID(str(correlation)) if correlation else uuid4())
            result = await run_in_threadpool(service.execute, command, actor)
            return _response({"quote_id": str(result.aggregate_id), "version": result.version,
                              **result.response}, status=status, replayed=result.replayed)

    write("", "create_quote", {"opportunity_id", "terms_ref"})
    write("/revisions", "revise_quote", {"terms_ref"})
    write("/decisions", "decide_quote", {"evidence_id"})
    write("/send", "send_quote", {"digest"})
    write("/receipts", "receive_quote_receipt", {"evidence_id"})

    @router.get("/{quote_id}", operation_id="read_quote")
    def read(request: Request, quote_id: str, access=Depends(authorize)):
        service, actor = access
        versions = request.query_params.getlist("version")
        if len(versions) > 1 or request.query_params.keys() - {"version"}:
            raise PlatformError(422, "INVALID_QUOTE_REFERENCE")
        version = _version(versions[0]) if versions else None
        quote = service.get(actor, _quote_id(quote_id), version=version)
        snapshot = quote.snapshot
        body = {
            "quote_id": snapshot.quote_id, "version": quote.version, "number": snapshot.number,
            "digest": snapshot.digest, "review": quote.review.action if quote.review else None,
            "reason": quote.review.reason if quote.review else None,
            "withdrawn": quote.withdrawal is not None,
            **service.details(actor, quote),
            "receipts": [receipt.outcome for receipt in quote.receipts],
        }
        if quote.period_conflict is not None and quote.period_conflict.status != "aligned":
            body["period_conflict"] = quote.period_conflict.to_api()
        return _response(body)

    @router.get("/{quote_id}/preview", operation_id="preview_quote")
    def preview(request: Request, quote_id: str, access=Depends(authorize)):
        service, actor = access
        if request.query_params:
            raise PlatformError(422, "INVALID_QUOTE_REFERENCE")
        # Preview.version is a terms number, never the aggregate ETag.
        return JSONResponse(service.preview(actor, _quote_id(quote_id)), headers={"Cache-Control": "no-store"})

    @router.get("/{quote_id}/acceptance", operation_id="check_accepted_quote")
    def acceptance(request: Request, quote_id: str, access=Depends(authorize)):
        service, actor = access
        if request.query_params:
            raise PlatformError(422, "INVALID_QUOTE_REFERENCE")
        uid, version = _quote_id(quote_id), _expected(request)
        body = {"quote_id": str(uid), "version": version}
        try:
            accepted = service.accepted_for_application(actor, uid, expected_version=version)
        except PlatformError as exc:
            if exc.code != "QUOTE_PLAN_BLOCKED":
                raise
            # The customer did accept this version. Say why it cannot go on, not that consent is missing.
            return _response({**body, "accepted": False, "blocked": exc.detail})
        if accepted:
            body.update(service.application(accepted.snapshot))
        return _response({**body, "accepted": accepted is not None})

    return router
