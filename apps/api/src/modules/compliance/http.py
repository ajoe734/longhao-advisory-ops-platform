"""UC-18 HTTP composition on the existing M14 contract namespace."""
from __future__ import annotations

import re
from uuid import UUID, uuid5

from fastapi import APIRouter, Query, Request
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool

from longhao_platform.synthetic_world import existing_world
from longhao_platform.types import Command, PlatformError, Principal, Request as PlatformRequest

from .channel import SyntheticChannel
from .repository import ComplianceConfig
from .service import (
    ACTIVATE, ALL_COMMANDS, COMMAND_ACTORS, CREATE, DECIDE, GATE_READER, MATERIAL, POLICY, POLICY_COMMANDS,
    POLICY_DECIDE, POLICY_READERS, PROPOSE, READERS, REVISE, SUBMIT, SUPPLEMENT, USAGE_COMMANDS, USE,
    ComplianceService, command_payload, response_status,
)
from .usage_review import CHECK, CLOSE, CONFIRM, ESCALATE, FILE, RECHECK, TAKEDOWN, VERIFY

_MATERIAL_NAMESPACE = UUID("3243ebd8-dc8b-4f27-a792-0326e2dafcb3")
_ETAG = re.compile(r'^"([1-9][0-9]{0,17})"$')
_LOOKUP_FIELDS = {"operation", "aggregate_id", "expected_version", "idempotency_key", "payload"}


class SyntheticEvidencePort:
    """Uses only tenant-local, classified synthetic assets. Captures a fixed digest."""

    def __init__(self, world):
        self.world = world

    def get(self, actor, asset_id: str) -> tuple[dict, str]:
        if self.world is None:
            raise PlatformError(503, "COMPLIANCE_EVIDENCE_PROVIDER_UNAVAILABLE")
        key = str(UUID(asset_id))
        asset = self.world.assets.get(key) if self.world.tenant_id == str(actor.tenant_id) else None
        if asset is None or asset.classification != "internal" or asset.customer_id is not None:
            raise PlatformError(422, "COMPLIANCE_EVIDENCE_UNAVAILABLE")
        return {"asset_id": key, "sha256": asset.sha256, "label": asset.label}, asset.content


async def _json(request: Request) -> object:
    try:
        return await request.json()
    except (ValueError, RecursionError) as exc:
        raise PlatformError(400, "COMPLIANCE_INVALID_JSON") from exc


def _expected(request: Request) -> int:
    supplied = request.headers.get("if-match")
    if supplied is None:
        raise PlatformError(428, "COMPLIANCE_IF_MATCH_REQUIRED")
    match = _ETAG.fullmatch(supplied)
    if match is None:
        raise PlatformError(422, "COMPLIANCE_ETAG_INVALID")
    return int(match[1])


def _response(body: dict, status: int = 200, replayed: bool | None = None) -> JSONResponse:
    headers = {"ETag": f'"{body["version"]}"'} if "version" in body else {}
    if replayed is not None:
        headers["Idempotency-Replayed"] = str(replayed).lower()
    return JSONResponse(body, status_code=status, headers=headers)


def _read_response(body: dict, actor: Principal) -> JSONResponse:
    # Bind recovery to the verified reader, who may differ from the material's creator.
    response = _response(body)
    response.headers["X-Actor-Id"] = str(actor.actor_id)
    response.headers["X-Tenant-Id"] = str(actor.tenant_id)
    response.headers["Cache-Control"] = "no-store"
    return response


def register(runtime) -> None:
    router = APIRouter(prefix="/compliance", tags=["M14"])
    service = None
    if runtime.config.synthetic_providers or isinstance(runtime.config, ComplianceConfig):
        world = existing_world(runtime)
        evidence = SyntheticEvidencePort(world) if runtime.config.synthetic_providers else None
        # Only the host's composition supplies this source, never a request. The synthetic
        # channel knows nothing until it is told, so uses stay unverified by default.
        if runtime.config.synthetic_providers and runtime.compliance_usage_source is None and world is not None:
            runtime.compliance_usage_source = SyntheticChannel(UUID(world.tenant_id))
        source = runtime.compliance_usage_source
        # A publishing source has no authority over finance allocations or incident intake.
        # Select the reader once. A missing result or outage must never fall back to test facts.
        handoffs = runtime.compliance_handoffs
        if handoffs is None and runtime.config.synthetic_providers and isinstance(source, SyntheticChannel):
            handoffs = source
        service = ComplianceService(runtime, evidence, usage_source=source, handoffs=handoffs)

    def principal(request: Request, roles=READERS, *, actor_type="human"):
        actor = runtime.authenticator.authenticate(
            PlatformRequest(request.method, request.url.path, dict(request.headers))
        )
        runtime.require_roles(actor, roles)
        if actor.actor_type != actor_type:
            raise PlatformError(403, "COMPLIANCE_PRINCIPAL_TYPE_DENIED")
        if actor_type == "human" and service is None:
            raise PlatformError(503, "COMPLIANCE_EVIDENCE_PROVIDER_UNAVAILABLE")
        return actor

    async def mutate(request, name, *, material_id=None):
        is_policy = name in POLICY_COMMANDS
        actor = principal(request, ALL_COMMANDS[name])
        if not runtime.config.synthetic_providers:
            raise PlatformError(503, "COMPLIANCE_EVIDENCE_PROVIDER_UNAVAILABLE")
        key = request.headers.get("idempotency-key", "")
        if name == CREATE:
            aggregate_id = uuid5(_MATERIAL_NAMESPACE, f"{actor.tenant_id}:{actor.actor_id}:{key}")
            expected = 0
        elif is_policy:
            aggregate_id = actor.tenant_id
            expected = _expected(request) - 1
        else:
            aggregate_id = material_id
            expected = _expected(request)
        body = await _json(request)
        cmd = Command(f"m14.{name}", POLICY if is_policy else MATERIAL, aggregate_id, expected, key,
                      body, UUID(request.state.correlation_id))
        result = await run_in_threadpool(service.execute, cmd, actor)
        # The published material has no field for a review, so each has its own projection.
        material = dict(result.response)
        review = material.pop("usage_review", None)
        return _response(review if name in USAGE_COMMANDS else material, response_status(cmd.name), result.replayed)

    @router.post("/command-receipts:lookup", operation_id="lookup_compliance_command_receipt")
    async def lookup_receipt(request: Request):
        actor = principal(request, COMMAND_ACTORS)
        proof = await _json(request)
        if not isinstance(proof, dict) or proof.keys() != _LOOKUP_FIELDS:
            return {"kind": "unknown"}
        operation = proof["operation"]
        name = operation.removeprefix("m14.") if isinstance(operation, str) else None
        if name not in ALL_COMMANDS:
            return {"kind": "unknown"}
        try:
            payload = command_payload(name, proof["payload"])
        except PlatformError as exc:
            if exc.status != 422:
                raise
            return {"kind": "unknown"}
        found = await run_in_threadpool(
            service.lookup_command_receipt, actor, operation=operation, aggregate_id=proof["aggregate_id"],
            expected_version=proof["expected_version"], idempotency_key=proof["idempotency_key"],
            payload=payload,
        )
        found.get("result", {}).pop("usage_review", None)
        return found

    @router.get("/materials", operation_id="list_compliance_materials")
    def list_materials(request: Request, cursor: UUID | None = None, limit: int = Query(50, ge=1, le=200)):
        actor = principal(request)
        return _read_response(service.queue(actor, cursor, limit), actor)

    @router.post("/materials", status_code=201, operation_id=CREATE)
    async def create_material(request: Request):
        return await mutate(request, CREATE)

    @router.get("/materials/{material_id}", operation_id="get_compliance_material")
    def get_material(request: Request, material_id: UUID):
        actor = principal(request)
        return _read_response(service.material(actor, material_id), actor)

    @router.post("/materials/{material_id}/versions", status_code=201, operation_id=REVISE)
    async def revise_material(request: Request, material_id: UUID):
        return await mutate(request, REVISE, material_id=material_id)

    @router.post("/materials/{material_id}/submissions", operation_id=SUBMIT)
    async def submit_material(request: Request, material_id: UUID):
        return await mutate(request, SUBMIT, material_id=material_id)

    @router.post("/materials/{material_id}/decisions", operation_id=DECIDE)
    async def decide_material(request: Request, material_id: UUID):
        return await mutate(request, DECIDE, material_id=material_id)

    @router.post("/materials/{material_id}/uses", status_code=201, operation_id=USE)
    async def record_use(request: Request, material_id: UUID):
        return await mutate(request, USE, material_id=material_id)

    @router.get("/materials/{material_id}/usage-review", operation_id="get_compliance_usage_review")
    def get_usage_review(request: Request, material_id: UUID):
        actor = principal(request)
        return _read_response(service.material_usage(actor, material_id), actor)

    @router.post("/materials/{material_id}/usage-review/takedowns", operation_id=TAKEDOWN)
    async def request_usage_takedown(request: Request, material_id: UUID):
        return await mutate(request, TAKEDOWN, material_id=material_id)

    @router.post("/materials/{material_id}/usage-review/takedown-checks", operation_id=RECHECK)
    async def recheck_usage_takedown(request: Request, material_id: UUID):
        return await mutate(request, RECHECK, material_id=material_id)

    @router.post("/materials/{material_id}/usage-review/closures", operation_id=CLOSE)
    async def close_usage_deviation(request: Request, material_id: UUID):
        return await mutate(request, CLOSE, material_id=material_id)

    @router.post("/materials/{material_id}/usage-review/takedown-verifications", operation_id=VERIFY)
    async def verify_usage_takedown(request: Request, material_id: UUID):
        return await mutate(request, VERIFY, material_id=material_id)

    @router.post("/materials/{material_id}/usage-review/escalations", operation_id=ESCALATE)
    async def escalate_usage_case(request: Request, material_id: UUID):
        return await mutate(request, ESCALATE, material_id=material_id)

    @router.post("/materials/{material_id}/usage-review/filings", operation_id=FILE)
    async def record_usage_filing(request: Request, material_id: UUID):
        return await mutate(request, FILE, material_id=material_id)

    @router.post("/materials/{material_id}/usage-review/use-checks", operation_id=CHECK)
    async def recheck_material_use(request: Request, material_id: UUID):
        return await mutate(request, CHECK, material_id=material_id)

    @router.post("/materials/{material_id}/usage-review/confirmations", operation_id=CONFIRM)
    async def confirm_material_use(request: Request, material_id: UUID):
        return await mutate(request, CONFIRM, material_id=material_id)

    @router.get("/policies", operation_id="get_compliance_policies")
    def get_policies(request: Request):
        actor = principal(request, POLICY_READERS)
        return _read_response(service.policies(actor), actor)

    @router.post("/policies/versions", status_code=201, operation_id=PROPOSE)
    async def propose_policy(request: Request):
        return await mutate(request, PROPOSE)

    @router.post("/policies/decisions", operation_id=POLICY_DECIDE)
    async def decide_policy(request: Request):
        return await mutate(request, POLICY_DECIDE)

    @router.post("/policies/supplements", operation_id=SUPPLEMENT)
    async def supplement_policy(request: Request):
        return await mutate(request, SUPPLEMENT)

    @router.post("/policies/activations", operation_id=ACTIVATE)
    async def activate_policy(request: Request):
        return await mutate(request, ACTIVATE)

    @router.get("/service-gates", operation_id="get_compliance_service_gates")
    def get_service_gates(request: Request):
        actor = principal(request, GATE_READER, actor_type="service")
        return runtime.service_capabilities.status(actor.tenant_id)

    runtime.include_router(router)
