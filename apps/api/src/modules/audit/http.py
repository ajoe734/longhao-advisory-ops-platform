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
from .access_request import APPROVER, DECIDE_ACCESS, REQUEST_ACCESS
from .repository import AuditConfig, SyntheticPlans
from .evidence import AUDITOR, OWNER, M14AuditEvidence, directory
from .finding_extension import DECIDE_EXTENSION, REQUEST_EXTENSION
from .service import (
    APPROVE, CREATE, DELIVERY, FINDING, PLAN, PLAN_DETAILS, RECORD_GAP, REMEDIATE, REPORT, REVIEW, REVISE, SAMPLE, SEAL, WORKPAPER,
    AuditService,
)
from .service_referral import ACCEPT, CHANGED, RECEIVE, REJECT
from .workpaper_response import RESPOND_WORKPAPER

_NAMESPACE = UUID("efd46e1a-84a8-4b73-9bc2-233ee67dad81")
_ETAG = re.compile(rb'^"([1-9][0-9]{0,17})"$')
_OWNER_COMMANDS = {REMEDIATE, REQUEST_EXTENSION, RESPOND_WORKPAPER}
_AUDITED_REFUSAL_COMMANDS = {
    REQUEST_EXTENSION, DECIDE_EXTENSION, RESPOND_WORKPAPER, REQUEST_ACCESS, DECIDE_ACCESS,
}


@lru_cache(maxsize=1)
def _components() -> dict:
    return yaml.safe_load((ROOT / "api/openapi.yaml").read_text(encoding="utf-8"))["components"]


@lru_cache(maxsize=32)
def _validator(name: str) -> Draft202012Validator:
    schema = {"$ref": f"#/components/schemas/{name}", "components": _components()}
    return Draft202012Validator(schema, format_checker=FormatChecker())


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
    for key in ("reviewer_id", "source_event_id", "owner_id", "workpaper_id", "supersedes_plan_id", "related_plan_id", "related_finding_id",
                "report_id", "asset_id", "requested_owner_id"):
        if key in cleaned:
            cleaned[key] = str(UUID(cleaned[key]))
    if "sample_ids" in cleaned:
        cleaned["sample_ids"] = [str(UUID(item)) for item in cleaned["sample_ids"]]
        if len(cleaned["sample_ids"]) != len(set(cleaned["sample_ids"])):
            raise PlatformError(422, "AUDIT_DUPLICATE_REFERENCE")
    for list_key in ("evidence_asset_ids", "recheck_sample_ids"):
        if list_key in cleaned:
            cleaned[list_key] = [str(UUID(item)) for item in cleaned[list_key]]
    for str_list_key in ("corrective_actions", "unmet_conditions"):
        if str_list_key in cleaned:
            cleaned[str_list_key] = [item.strip() for item in cleaned[str_list_key]]
            if any(item == "" for item in cleaned[str_list_key]):
                raise PlatformError(422, "AUDIT_REQUIRED_TEXT")
    if "missing_evidence" in cleaned:
        normalized_missing = []
        for item in cleaned["missing_evidence"]:
            entry = {k: v.strip() if isinstance(v, str) else v for k, v in item.items()}
            if not entry["kind"] or ("note" in entry and not entry["note"]):
                raise PlatformError(422, "AUDIT_REQUIRED_TEXT")
            normalized_missing.append(entry)
        cleaned["missing_evidence"] = normalized_missing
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
        from longhao_platform.synthetic_projections import SyntheticM14AuditSource
        from longhao_platform.synthetic_world import existing_world

        world = existing_world(runtime)
        if world is not None:
            audit = AuditService(
                runtime, M14AuditEvidence(source=SyntheticM14AuditSource(world)),
                repository=SyntheticPlans(runtime), staff_directory=directory,
            )

    cases = getattr(runtime, "service_case_service", None)
    referrals = None
    if audit is not None and cases is not None and runtime.catalog.get(CHANGED) is not None:
        referrals = audit.connect_service_cases(cases)

    def authenticate(request: Request):
        # Preserve first-value auth semantics without collapsing command keys or
        # looking up mixed-case ASGI names through Starlette's lowercase index.
        headers = {}
        for name, value in request.headers.items():
            name = name.lower()
            if name != "idempotency-key":
                headers.setdefault(name, value)
        return runtime.authenticator.authenticate(PlatformRequest(
            request.method, request.url.path, headers,
        ))

    def admit(principal, allowed) -> None:
        runtime.require_roles(principal, allowed)
        if principal.actor_type != "human":
            raise PlatformError(403, "AUDIT_STAFF_REQUIRED")
        if audit is None:
            raise PlatformError(503, "AUDIT_PROVIDER_UNAVAILABLE")

    def actor(request: Request, allowed=AUDITOR):
        principal = authenticate(request)
        admit(principal, allowed)
        return principal

    def response(plan: dict, status=200, replayed: bool | None = None):
        version = next(
            (plan[key] for key in ("finding", "extension", "workpaper_responses") if key in plan),
            plan,
        )["version"]
        headers = {"ETag": f'"{version}"'}
        if replayed is not None:
            headers["Idempotency-Replayed"] = str(replayed).lower()
        return JSONResponse(plan, status_code=status, headers=headers)

    async def mutate(request, name, schema, *, plan_id=None, finding_id=None, workpaper_id=None,
                     extension_id=None, request_id=None, status=200):
        owner = name in _OWNER_COMMANDS
        approver = name == DECIDE_ACCESS
        allowed_roles = APPROVER if approver else (OWNER if owner else AUDITOR)
        principal = authenticate(request)
        correlation = UUID(request.state.correlation_id)
        try:
            admit(principal, allowed_roles)
            if name != CREATE:
                await run_in_threadpool(
                    audit.check_access, principal, plan_id, finding_id,
                    workpaper_id=workpaper_id, owner=owner, approver=approver,
                )
        except PlatformError as error:
            # These refusals precede the bus. Extensions, workpaper responses and
            # access requests must still leave a denial entry naming only the plan.
            if name in _AUDITED_REFUSAL_COMMANDS and audit is not None and error.status in {403, 404}:
                refused = Command(f"m14.{name}", PLAN, plan_id, 0, "", {}, correlation)
                await run_in_threadpool(audit.bus.store.record_denial, refused, principal, error.code)
            raise
        version = 0 if name == CREATE else _expected_version(request)
        key = _idempotency_key(request)
        if name == CREATE:
            plan_id = uuid5(_NAMESPACE, f"{principal.tenant_id}:{principal.actor_id}:{key}")
        body = await _request_body(request, schema)
        if finding_id is not None:
            if "related_finding_id" in body and body["related_finding_id"] != str(finding_id):
                raise PlatformError(422, "AUDIT_INVALID_REQUEST")
            if name == FINDING:
                body["related_finding_id"] = str(finding_id)
            else:
                body["finding_id"] = str(finding_id)
        if workpaper_id is not None:
            body["workpaper_id"] = str(workpaper_id)
        if extension_id is not None:
            body["extension_id"] = str(extension_id)
        if request_id is not None:
            body["request_id"] = str(request_id)
        command = Command(f"m14.{name}", PLAN, plan_id, version, key, body, correlation)
        try:
            result = await run_in_threadpool(audit.bus.execute, command, principal)
        except PlatformError as error:
            if error.status == 403:
                await run_in_threadpool(audit.bus.store.record_denial, command, principal, error.code)
            raise
        return response(dict(result.response), status, result.replayed)

    @router.get("/workspace", operation_id="get_audit_workspace")
    def workspace(request: Request, cursor: UUID | None = None, limit: int = Query(50, ge=1, le=200)):
        principal = actor(request, AUDITOR | OWNER | APPROVER)
        result = audit.workspace(principal, cursor, limit)
        if referrals is not None and AUDITOR <= principal.roles:
            result["service_referral_tenant_id"] = str(principal.tenant_id)
        return result

    @router.post("/plans", status_code=201, operation_id=CREATE)
    async def create(request: Request):
        return await mutate(request, CREATE, "AuditPlanRequest", status=201)

    @router.get("/plans/{plan_id}", operation_id="get_audit_plan")
    def plan(request: Request, plan_id: UUID):
        principal = actor(request)
        return response(audit.read_plan(principal, plan_id))

    @router.patch("/plans/{plan_id}", operation_id=REVISE)
    async def revise(request: Request, plan_id: UUID):
        return await mutate(request, REVISE, "AuditPlanRequest", plan_id=plan_id)

    @router.post("/plans/{plan_id}/approval", operation_id=APPROVE)
    async def approve(request: Request, plan_id: UUID):
        return await mutate(request, APPROVE, "AuditPlanApprovalRequest", plan_id=plan_id)

    @router.post("/plans/{plan_id}/amendments", status_code=201, operation_id="amend_audit_plan")
    async def amend(request: Request, plan_id: UUID):
        principal = actor(request)
        correlation = UUID(request.state.correlation_id)
        prior = await run_in_threadpool(audit.read_plan, principal, plan_id)
        if str(principal.actor_id) != prior["lead_id"]:
            refused = Command(f"m14.{CREATE}", PLAN, plan_id, 0, "", {}, correlation)
            await run_in_threadpool(audit.bus.store.record_denial, refused, principal, "AUDIT_LEAD_REQUIRED")
            raise PlatformError(403, "AUDIT_LEAD_REQUIRED")
        prior_version = _expected_version(request)
        key = _idempotency_key(request)
        patch = await _request_body(request, "AuditPlanAmendmentRequest")
        merged = {
            **{k: prior[k] for k in ("kind", "title", "objective", "period_start", "period_end", "scopes", "reviewer_id")},
            **{k: prior[k] for k in PLAN_DETAILS if k in prior},
            **patch,
            "supersedes_plan_id": str(plan_id), "_prior_version": prior_version,
        }
        new_plan_id = uuid5(_NAMESPACE, f"{principal.tenant_id}:{principal.actor_id}:amend:{plan_id}:{key}")
        command = Command(f"m14.{CREATE}", PLAN, new_plan_id, 0, key, merged, correlation)
        try:
            result = await run_in_threadpool(audit.bus.execute, command, principal)
        except PlatformError as error:
            if error.status == 403:
                await run_in_threadpool(audit.bus.store.record_denial, command, principal, error.code)
            raise
        return response(dict(result.response), 201, result.replayed)

    @router.get("/plans/{plan_id}/population", operation_id="get_audit_plan_population")
    def population(request: Request, plan_id: UUID):
        principal = actor(request)
        return response(audit.read_population(principal, plan_id))

    @router.post("/plans/{plan_id}/population-gaps", status_code=201, operation_id=RECORD_GAP)
    async def population_gap(request: Request, plan_id: UUID):
        return await mutate(request, RECORD_GAP, "AuditPopulationGapRequest", plan_id=plan_id, status=201)

    @router.post("/plans/{plan_id}/access-requests", status_code=201, operation_id=REQUEST_ACCESS)
    async def request_access(request: Request, plan_id: UUID):
        return await mutate(request, REQUEST_ACCESS, "AuditAccessRequestCreate", plan_id=plan_id, status=201)

    @router.get("/plans/{plan_id}/access-requests", operation_id="list_audit_access_requests")
    def access_requests(request: Request, plan_id: UUID):
        principal = actor(request, AUDITOR | APPROVER)
        return response(audit.read_access_requests(principal, plan_id))

    @router.post("/plans/{plan_id}/access-requests/{request_id}/decision", operation_id=DECIDE_ACCESS)
    async def decide_access(request: Request, plan_id: UUID, request_id: UUID):
        return await mutate(
            request, DECIDE_ACCESS, "AuditAccessRequestDecision",
            plan_id=plan_id, request_id=request_id,
        )

    @router.get("/plans/{plan_id}/source-events", operation_id="list_audit_plan_source_events")
    def sources(request: Request, plan_id: UUID, cursor: UUID | None = None, limit: int = Query(50, ge=1, le=200),
                recheck_finding_id: UUID | None = None):
        principal = actor(request)
        return audit.list_sources(principal, plan_id, str(cursor) if cursor is not None else None,
                                  limit, request.state.correlation_id, recheck_finding_id)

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

    @router.get("/plans/{plan_id}/workpapers/{workpaper_id}/responses", operation_id="list_audit_workpaper_responses")
    def workpaper_responses(request: Request, plan_id: UUID, workpaper_id: UUID):
        principal = actor(request, AUDITOR | OWNER)
        return response(audit.read_workpaper_responses(principal, plan_id, workpaper_id))

    @router.post("/plans/{plan_id}/workpapers/{workpaper_id}/responses", status_code=201, operation_id=RESPOND_WORKPAPER)
    async def respond_workpaper(request: Request, plan_id: UUID, workpaper_id: UUID):
        return await mutate(request, RESPOND_WORKPAPER, "AuditWorkpaperResponseRequest",
                            plan_id=plan_id, workpaper_id=workpaper_id, status=201)

    @router.post("/plans/{plan_id}/findings", status_code=201, operation_id=FINDING)
    async def finding(request: Request, plan_id: UUID):
        return await mutate(request, FINDING, "AuditFindingRequest", plan_id=plan_id, status=201)

    @router.post("/plans/{plan_id}/findings/{finding_id}/recurrence", status_code=201,
                 operation_id="create_audit_recurrence_finding")
    async def recurrence_finding(request: Request, plan_id: UUID, finding_id: UUID):
        return await mutate(request, FINDING, "AuditFindingRequest", plan_id=plan_id, finding_id=finding_id, status=201)

    @router.post("/plans/{plan_id}/findings/{finding_id}/remediation", operation_id=REMEDIATE)
    async def remediate(request: Request, plan_id: UUID, finding_id: UUID):
        return await mutate(request, REMEDIATE, "AuditRemediationRequest", plan_id=plan_id, finding_id=finding_id)

    @router.post("/plans/{plan_id}/findings/{finding_id}/review", operation_id=REVIEW)
    async def review(request: Request, plan_id: UUID, finding_id: UUID):
        return await mutate(request, REVIEW, "AuditFindingReview", plan_id=plan_id, finding_id=finding_id)

    @router.get("/plans/{plan_id}/findings/{finding_id}/extensions", operation_id="list_audit_finding_extensions")
    def extensions(request: Request, plan_id: UUID, finding_id: UUID):
        principal = actor(request, AUDITOR | OWNER)
        return response(audit.read_finding_extensions(principal, plan_id, finding_id))

    @router.post("/plans/{plan_id}/findings/{finding_id}/extensions", status_code=201, operation_id=REQUEST_EXTENSION)
    async def request_extension(request: Request, plan_id: UUID, finding_id: UUID):
        return await mutate(request, REQUEST_EXTENSION, "AuditFindingExtensionRequest",
                            plan_id=plan_id, finding_id=finding_id, status=201)

    @router.post("/plans/{plan_id}/findings/{finding_id}/extensions/{extension_id}/decision",
                 operation_id=DECIDE_EXTENSION)
    async def decide_extension(request: Request, plan_id: UUID, finding_id: UUID, extension_id: UUID):
        return await mutate(request, DECIDE_EXTENSION, "AuditFindingExtensionDecision",
                            plan_id=plan_id, finding_id=finding_id, extension_id=extension_id)

    @router.post("/plans/{plan_id}/reports", status_code=201, operation_id=REPORT)
    async def report(request: Request, plan_id: UUID):
        return await mutate(request, REPORT, "AuditReportRequest", plan_id=plan_id, status=201)

    @router.post("/plans/{plan_id}/report-deliveries", status_code=201, operation_id=DELIVERY)
    async def delivery(request: Request, plan_id: UUID):
        return await mutate(request, DELIVERY, "AuditReportDeliveryRequest", plan_id=plan_id, status=201)

    # Keep discovery aligned with the steward's contracts during staged deployment.
    if runtime.catalog.get(CHANGED) is None:
        runtime.include_router(router)
        return

    def auditor(request):
        principal = actor(request)
        if referrals is None:
            raise PlatformError(503, "AUDIT_SERVICE_SOURCE_UNAVAILABLE", retryable=True)
        return principal, referrals

    @router.get("/service-cases/{case_id}/referrals", operation_id="inspect_audit_service_case_referrals")
    def inspect_case(request: Request, case_id: UUID):
        principal, service = auditor(request)
        return service.inspect_case_referrals(principal, case_id, correlation_id=UUID(request.state.correlation_id))

    @router.get("/service-referrals", operation_id="list_audit_service_referrals")
    def referral_list(request: Request, state: str | None = None, case_id: UUID | None = None):
        principal, service = auditor(request)
        return service.list_referrals(principal, state=state, case_id=case_id)

    @router.get("/service-referrals/{referral_id}", operation_id="get_audit_service_referral")
    def referral_detail(request: Request, referral_id: UUID):
        principal, service = auditor(request)
        return response(service.read_referral(principal, referral_id))

    @router.get("/plans/{plan_id}/findings/{finding_id}/service-referrals",
                operation_id="list_audit_finding_service_referrals")
    def finding_referrals(request: Request, plan_id: UUID, finding_id: UUID):
        principal, service = auditor(request)
        return service.list_referrals_for_finding(principal, plan_id, finding_id)

    async def decide(request, name, referral_id=None):
        principal, service = auditor(request)
        method, schema = {
            RECEIVE: (service.receive_referral, "AuditServiceReferralReceiveRequest"),
            ACCEPT: (service.accept_referral, "AuditServiceReferralAcceptRequest"),
            REJECT: (service.reject_referral, "AuditServiceReferralRejectRequest"),
        }[name]
        args = {} if name == RECEIVE else {"referral_id": referral_id, "expected_version": _expected_version(request)}
        body = await _request_body(request, schema)
        result = await run_in_threadpool(
            method, principal, **args, **body, idempotency_key=_idempotency_key(request),
            correlation_id=UUID(request.state.correlation_id),
        )
        status = 201 if name == RECEIVE and not result.replayed else 200
        return response(result.response["referral"], status, result.replayed)

    @router.post("/service-referrals", operation_id=RECEIVE, status_code=201)
    async def receive(request: Request):
        return await decide(request, RECEIVE)

    @router.post("/service-referrals/{referral_id}/accept", operation_id=ACCEPT)
    async def accept(request: Request, referral_id: UUID):
        return await decide(request, ACCEPT, referral_id)

    @router.post("/service-referrals/{referral_id}/reject", operation_id=REJECT)
    async def reject(request: Request, referral_id: UUID):
        return await decide(request, REJECT, referral_id)

    runtime.include_router(router)
