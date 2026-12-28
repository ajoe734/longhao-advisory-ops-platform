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


def _correlation(request: Request) -> UUID:
    value = getattr(request.state, "correlation_id", None)
    return UUID(str(value)) if value else uuid4()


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
            command = Command(operation, "fixed_quote", uid, version, key, payload,
                              correlation_id=_correlation(request))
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
        quote, details = service.details(actor, _quote_id(quote_id), version)
        snapshot = quote.snapshot
        body = {
            "quote_id": snapshot.quote_id, "version": quote.version, "number": snapshot.number,
            "digest": snapshot.digest, "review": quote.review.action if quote.review else None,
            "reason": quote.review.reason if quote.review else None,
            "withdrawn": quote.withdrawal is not None,
            **({"returned_fields": list(quote.review.fields)} if quote.review and quote.review.fields else {}),
            **details,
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
        return _response({"quote_id": str(uid), "version": version,
                          **service.acceptance(actor, uid, expected_version=version)})

    return router


def create_plan_router(authenticator, repository, authority, clock):
    from dataclasses import asdict

    from fastapi.encoders import jsonable_encoder

    from .plan_repository import PLAN_OPERATIONS, _DECISIONS
    from .plans import Plan, PlanBlocked, VerifiedDecision

    router = APIRouter(prefix="/pricing/plans", tags=["M02"])

    async def identity(request: Request):
        if len(request.headers.getlist("authorization")) != 1:
            raise PlatformError(401, "AUTHENTICATION_REQUIRED")
        actor = await run_in_threadpool(authenticator.authenticate,
                                        PlatformRequest(request.method, request.url.path, dict(request.headers)))
        if not actor.enabled or actor.actor_type != "human" or actor.roles.isdisjoint({"sales", "sales_supervisor"}):
            raise PlatformError(403, "PLAN_ACCESS_DENIED")
        if request.query_params:
            raise PlatformError(422, "INVALID_PLAN_REFERENCE")
        if request.method == "GET":
            async for chunk in request.stream():
                if chunk:
                    raise PlatformError(422, "INVALID_PLAN_REFERENCE")
        return actor

    def authorize(actor, uid, operation, plan):
        if (operation in _DECISIONS and "sales_supervisor" not in actor.roles
                or authority.allowed(actor, uid, operation) is not True):
            raise PlatformError(403, "PLAN_ACCESS_DENIED")
        if plan:
            snapshot = plan.releases[-1].snapshot
            if (snapshot.tenant_id, snapshot.plan_id) != (str(actor.tenant_id), str(uid)):
                raise PlatformError(404, "PLAN_NOT_FOUND")

    @router.get("/{plan_id}")
    def read_plan(plan_id: str, actor=Depends(identity)):
        uid = _quote_id(plan_id)
        with repository.read(actor, uid) as tx:
            plan = tx.load()
            authorize(actor, uid, "read_service_plan", plan)
            if not plan:
                raise PlatformError(404, "PLAN_NOT_FOUND")
            last = plan.releases[-1]
            reading = authority.availability(plan) if last.approved or plan.current(clock()) else None
            # Sample the clock after the reading. A live reading is always taken later than the request.
            now = clock()
            latest, selling = last.snapshot, plan.current(now)

            def capacity(number):
                return {"capacity": {
                    "committed": reading.committed, "overloaded": reading.overloaded,
                    "next_available_on": reading.next_available_on, "observed_at": reading.observed_at,
                    "valid_until": reading.valid_until}} if plan.reads(number, reading, now) else {}

            body = {
                "plan_id": plan_id, "version": plan.version, "number": latest.number, "digest": latest.digest,
                "terms": asdict(latest.terms), "changes": plan.changed_parts(latest.number) if latest.number > 1 else [],
                "status": plan.status(latest.number, now=now, availability=reading),
                "history": [asdict(change) for change in tx.history()], "as_of": now, **capacity(latest.number),
            }
            if last.submitted_at is None:
                body["gaps"] = latest.gaps(now)

            def review(release):
                r = release.review
                return {"review": {"actor_id": r.actor_id, "decided_at": r.decided_at, "reason": r.reason}} if r else {}

            body |= review(last)
            if selling and selling is not last:
                # Units, limits and rules differ between versions. Never lend one version's numbers to the other.
                number = selling.snapshot.number
                body["selling"] = {"number": number, "terms": asdict(selling.snapshot.terms), **review(selling),
                                   "status": plan.status(number, now=now, availability=reading), **capacity(number)}
            return _response(jsonable_encoder(body))

    @router.post("/{plan_id}/{operation}")
    async def change_plan(request: Request, plan_id: str, operation: str, actor=Depends(identity)):
        if operation not in PLAN_OPERATIONS:
            raise PlatformError(404, "COMMAND_NOT_REGISTERED")
        uid = _quote_id(plan_id)
        version = _expected(request, create=operation == "create_service_plan")
        key = _required(request, "idempotency-key")
        if not IDEMPOTENCY_PATTERN.fullmatch(key):
            raise PlatformError(422, "INVALID_PLAN_KEY")
        fields = ({"evidence_id"} if operation in _DECISIONS else
                  set() if operation == "submit_service_plan" else {"terms_ref"})
        payload = await _references(request, fields)
        cmd = Command(operation, "service_plan", uid, version, key, payload, correlation_id=_correlation(request))

        def apply(tx):
            plan = tx.load()
            authorize(actor, uid, operation, plan)
            if not plan and operation != "create_service_plan":
                raise PlatformError(404, "PLAN_NOT_FOUND")
            if replay := tx.replay():
                return replay
            if (plan.version if plan else 0) != version:
                raise PlatformError(412, "STALE_AGGREGATE_VERSION")
            try:
                if operation in _DECISIONS:
                    ref = payload["evidence_id"]
                    evidence = authority.decision(actor, plan, ref)
                    if (type(evidence) is not VerifiedDecision or evidence.actor_id != str(actor.actor_id)
                            or evidence.evidence_id != ref or evidence.action not in _DECISIONS[operation]):
                        raise PlatformError(403, "PLAN_DECISION_UNVERIFIED")
                    updated = plan.decide(evidence, expected_version=version, now=clock())
                elif operation == "submit_service_plan":
                    updated = plan.submit(expected_version=version, actor_id=str(actor.actor_id), now=clock())
                else:
                    try:
                        terms, bases = authority.content(actor, uid, payload["terms_ref"])
                    except PlatformError:
                        raise
                    except Exception as exc:
                        raise PlatformError(503, "PLAN_AUTHORITY_UNAVAILABLE", retryable=True) from exc
                    content = dict(terms=terms, bases=bases, maker_id=str(actor.actor_id), now=clock())
                    if not plan:
                        updated = Plan.draft(tenant_id=str(actor.tenant_id), plan_id=plan_id, **content)
                    else:
                        mutate = plan.edit if operation == "edit_service_plan" else plan.revise
                        updated = mutate(expected_version=version, **content)
                target = updated.releases[-1]
                if operation in ("suspend_service_plan", "resume_service_plan"):
                    target = next(r for r in updated.releases if r.snapshot.digest == evidence.version_digest)
                availability = (authority.availability(updated) if target.approved
                                and operation != "suspend_service_plan" else None)
                status = updated.status(target.snapshot.number, now=clock(), availability=availability)
            except PlanBlocked as exc:
                raise PlatformError(409, "PLAN_CHANGE_INVALID", str(exc)) from exc
            except (ValueError, TypeError) as exc:
                raise PlatformError(409, "PLAN_CHANGE_INVALID") from exc
            return tx.save(updated, status)

        result = await run_in_threadpool(repository.write, actor, cmd, apply)
        return _response({"plan_id": plan_id, "version": result.version, **result.response},
                         status=201 if operation == "create_service_plan" else 200, replayed=result.replayed)

    return router
