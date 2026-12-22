"""Authenticated UC-20 routes alongside the existing /audit APIs."""
from __future__ import annotations

import json
import re
from functools import lru_cache
from uuid import UUID, uuid5

import yaml
from fastapi import APIRouter, Query, Request
from fastapi.responses import JSONResponse
from jsonschema import Draft202012Validator, FormatChecker

from starlette.concurrency import run_in_threadpool

from longhao_platform.contracts import ROOT
from longhao_platform.types import Command, PlatformError, Request as PlatformRequest
from .repository import AuditConfig, SyntheticPlans
from .evidence import AUDITOR, OWNER, M14AuditEvidence, directory
from .service import APPROVE, CREATE, FINDING, PLAN, REMEDIATE, REPORT, REVIEW, SAMPLE, SEAL, WORKPAPER, AuditService

_NAMESPACE = UUID("efd46e1a-84a8-4b73-9bc2-233ee67dad81")
_ETAG = re.compile(rb'^"([1-9][0-9]{0,17})"$')


@lru_cache(maxsize=1)
def _components() -> dict:
    return yaml.safe_load((ROOT / "api/openapi.yaml").read_text(encoding="utf-8"))["components"]


@lru_cache(maxsize=16)
def _validator(name: str) -> Draft202012Validator:
    return Draft202012Validator(
        {"$ref": f"#/components/schemas/{name}", "components": _components()},
        format_checker=FormatChecker(),
    )


def _unique_fields(pairs: list[tuple[str, object]]) -> dict:
    fields = {}
    for key, value in pairs:
        if key in fields:
            raise ValueError("duplicate JSON member")
        fields[key] = value
    return fields


async def _request_body(request: Request, name: str) -> dict:
    try:
        value = json.loads(await request.body(), object_pairs_hook=_unique_fields)
    except (ValueError, UnicodeError) as error:
        raise PlatformError(400, "AUDIT_INVALID_JSON") from error
    issue = next(_validator(name).iter_errors(value), None)
    if issue:
        field = ".".join(map(str, issue.absolute_path)) or "$"
        raise PlatformError(422, "AUDIT_INVALID_REQUEST", f"欄位 {field} 未符合契約。")
    cleaned = {key: item.strip() if isinstance(item, str) else item for key, item in value.items()}
    if any(item == "" for item in cleaned.values()):
        raise PlatformError(422, "AUDIT_REQUIRED_TEXT")
    # UUID values are identifiers, including when the client writes them in uppercase.
    for key in ("reviewer_id", "source_event_id", "owner_id", "workpaper_id"):
        if key in cleaned:
            cleaned[key] = str(UUID(cleaned[key]))
    if "sample_ids" in cleaned:
        cleaned["sample_ids"] = [str(UUID(item)) for item in cleaned["sample_ids"]]
        if len(cleaned["sample_ids"]) != len(set(cleaned["sample_ids"])):
            raise PlatformError(422, "AUDIT_DUPLICATE_REFERENCE")
    if "scopes" in cleaned:
        cleaned["scopes"] = [{**row, "aggregate_id": str(UUID(row["aggregate_id"]))} for row in cleaned["scopes"]]
        if len(cleaned["scopes"]) != len({(row["aggregate_type"], row["aggregate_id"]) for row in cleaned["scopes"]}):
            raise PlatformError(422, "AUDIT_DUPLICATE_REFERENCE")
    return cleaned


def _expected_version(request: Request) -> int:
    values = [value for name, value in request.headers.raw if name.lower() == b"if-match"]
    if not values:
        raise PlatformError(428, "AUDIT_IF_MATCH_REQUIRED")
    match = _ETAG.fullmatch(values[0]) if len(values) == 1 else None
    if match is None:
        raise PlatformError(422, "AUDIT_ETAG_INVALID")
    return int(match[1])


def _idempotency_key(request: Request) -> str:
    values = [value for name, value in request.headers.raw if name.lower() == b"idempotency-key"]
    if len(values) > 1:
        raise PlatformError(428, "IDEMPOTENCY_KEY_REQUIRED")
    # The command store still validates missing and malformed single keys.
    return values[0].decode("latin-1") if values else ""


def register(runtime) -> None:
    router = APIRouter(prefix="/audit", tags=["M14"])
    audit = None
    if isinstance(runtime.config, AuditConfig):
        providers = runtime.config.audit_providers
        from .postgres_repository import PostgresRepository

        audit = AuditService(
            runtime, M14AuditEvidence(source=providers.source),
            repository=PostgresRepository(runtime.catalog, providers),
            staff_directory=providers.directory, sampling_policy=providers.sampling_policy,
        )
    elif runtime.config.synthetic_providers:
        from longhao_platform.synthetic_world import existing_world

        world = existing_world(runtime)
        if world is not None:
            audit = AuditService(runtime, M14AuditEvidence(world), repository=SyntheticPlans(runtime),
                                 staff_directory=directory)

    def actor(request: Request, allowed=AUDITOR):
        # Preserve first-value auth semantics without collapsing command keys or
        # looking up mixed-case ASGI names through Starlette's lowercase index.
        headers = {}
        for name, value in request.headers.items():
            name = name.lower()
            if name != "idempotency-key":
                headers.setdefault(name, value)
        principal = runtime.authenticator.authenticate(PlatformRequest(
            request.method, request.url.path, headers,
        ))
        runtime.require_roles(principal, allowed)
        if principal.actor_type != "human":
            raise PlatformError(403, "AUDIT_STAFF_REQUIRED")
        if audit is None:
            raise PlatformError(503, "AUDIT_PROVIDER_UNAVAILABLE")
        return principal

    def response(plan: dict, status=200, replayed: bool | None = None):
        version = plan["finding"]["version"] if "finding" in plan else plan["version"]
        headers = {"ETag": f'"{version}"'}
        if replayed is not None:
            headers["Idempotency-Replayed"] = str(replayed).lower()
        return JSONResponse(plan, status_code=status, headers=headers)

    async def mutate(request, name, schema, *, plan_id=None, finding_id=None, status=200):
        owner = name == REMEDIATE
        principal = actor(request, OWNER if owner else AUDITOR)
        version = 0
        if name != CREATE:
            await run_in_threadpool(audit.check_access, principal, plan_id, finding_id, owner=owner)
            version = _expected_version(request)
        key = _idempotency_key(request)
        if name == CREATE:
            plan_id = uuid5(_NAMESPACE, f"{principal.tenant_id}:{principal.actor_id}:{key}")
        body = await _request_body(request, schema)
        if finding_id is not None:
            body["finding_id"] = str(finding_id)
        command = Command(f"m14.{name}", PLAN, plan_id, version, key, body, UUID(request.state.correlation_id))
        try:
            result = await run_in_threadpool(audit.bus.execute, command, principal)
        except PlatformError as error:
            if error.status == 403:
                await run_in_threadpool(audit.bus.store.record_denial, command, principal, error.code)
            raise
        return response(dict(result.response), status, result.replayed)

    @router.get("/workspace", operation_id="get_audit_workspace")
    def workspace(request: Request, cursor: UUID | None = None, limit: int = Query(50, ge=1, le=200)):
        principal = actor(request, AUDITOR | OWNER)
        return audit.workspace(principal, cursor, limit)

    @router.post("/plans", status_code=201, operation_id=CREATE)
    async def create(request: Request):
        return await mutate(request, CREATE, "AuditPlanRequest", status=201)

    @router.get("/plans/{plan_id}", operation_id="get_audit_plan")
    def plan(request: Request, plan_id: UUID):
        principal = actor(request)
        return response(audit.read_plan(principal, plan_id))

    @router.post("/plans/{plan_id}/approval", operation_id=APPROVE)
    async def approve(request: Request, plan_id: UUID):
        return await mutate(request, APPROVE, "AuditReason", plan_id=plan_id)

    @router.get("/plans/{plan_id}/source-events", operation_id="list_audit_plan_source_events")
    def sources(request: Request, plan_id: UUID, cursor: UUID | None = None, limit: int = Query(50, ge=1, le=200)):
        principal = actor(request)
        return audit.list_sources(principal, plan_id, str(cursor) if cursor is not None else None,
                                  limit, request.state.correlation_id)

    @router.post("/plans/{plan_id}/samples", status_code=201, operation_id=SAMPLE)
    async def sample(request: Request, plan_id: UUID):
        return await mutate(request, SAMPLE, "AuditSamplingRequest", plan_id=plan_id, status=201)

    @router.get("/plans/{plan_id}/samples/{sample_id}/evidence", operation_id="read_audit_sample_evidence")
    def source_snapshot(request: Request, plan_id: UUID, sample_id: UUID):
        principal = actor(request)
        return audit.read_evidence(principal, plan_id, sample_id, request.state.correlation_id)

    @router.post("/plans/{plan_id}/evidence-pack", operation_id=SEAL)
    async def seal(request: Request, plan_id: UUID):
        return await mutate(request, SEAL, "AuditReason", plan_id=plan_id)

    @router.post("/plans/{plan_id}/workpapers", status_code=201, operation_id=WORKPAPER)
    async def workpaper(request: Request, plan_id: UUID):
        return await mutate(request, WORKPAPER, "AuditWorkpaperRequest", plan_id=plan_id, status=201)

    @router.post("/plans/{plan_id}/findings", status_code=201, operation_id=FINDING)
    async def finding(request: Request, plan_id: UUID):
        return await mutate(request, FINDING, "AuditFindingRequest", plan_id=plan_id, status=201)

    @router.post("/plans/{plan_id}/findings/{finding_id}/remediation", operation_id=REMEDIATE)
    async def remediate(request: Request, plan_id: UUID, finding_id: UUID):
        return await mutate(request, REMEDIATE, "AuditRemediationRequest", plan_id=plan_id, finding_id=finding_id)

    @router.post("/plans/{plan_id}/findings/{finding_id}/review", operation_id=REVIEW)
    async def review(request: Request, plan_id: UUID, finding_id: UUID):
        return await mutate(request, REVIEW, "AuditFindingReview", plan_id=plan_id, finding_id=finding_id)

    @router.post("/plans/{plan_id}/reports", status_code=201, operation_id=REPORT)
    async def report(request: Request, plan_id: UUID):
        return await mutate(request, REPORT, "AuditReason", plan_id=plan_id, status=201)

    runtime.include_router(router)
