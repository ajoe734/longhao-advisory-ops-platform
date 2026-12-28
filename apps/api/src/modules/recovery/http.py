"""Recovery endpoints operate on server-resolved originals."""
from __future__ import annotations

import re
from dataclasses import dataclass, replace
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, ValidationError

from longhao_platform.app import Authenticator
from longhao_platform.synthetic_world import SyntheticWorld
from longhao_platform.types import PlatformError, Principal, Request as PlatformRequest

from .composition import compose_recovery
from .drill_http import create_drill_router
from .privacy_http import create_privacy_router
from .security_incident_http import create_security_incident_router
from .service import RecoveryWorkbench
from .sources import READ_ROLES
from .vendor_http import create_vendor_router


# The platform middleware excludes this entire namespace from synthetic worker
# ticks. All five workbenches must be safe even on a denied or replayed POST.
RECOVERY_PATH = "/operations"
PROVIDER_RECOVERY_PATH = f"{RECOVERY_PATH}/recovery"
STATUSES = frozenset({"waiting", "unknown", "failed", "succeeded", "closed"})


class ActionInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    action: Literal["query_original", "handoff", "propose_plan", "approve_plan", "close"]
    reason: Literal["callback_evidence_required", "provider_confirmation_required", "domain_follow_up"] | None = None
    plan: Literal["attach_receipt", "replay_event", "repair_data", "manual_resolution"] | None = None
    root_cause: Literal["provider_timeout", "callback_lost", "data_mismatch", "operator_error", "undetermined"] | None = None
    follow_up: Literal["none", "provider_improvement", "control_fix", "data_repair", "investigation"] | None = None


def _kind(value: str | None, *, required: bool = True) -> str | None:
    if value not in READ_ROLES and (required or value is not None):
        raise PlatformError(422, "RECOVERY_KIND_INVALID", "請選擇簽章、發布、LegendFlow 同步、投遞、付款或退款。")
    return value


def _id(value: str) -> str:
    try:
        return str(UUID(value))
    except ValueError as exc:
        raise PlatformError(422, "RECOVERY_ID_INVALID", "原物件識別碼須為 UUID。") from exc


def _action_headers(request: Request) -> tuple[int, str]:
    match, key = request.headers.get("if-match"), request.headers.get("idempotency-key")
    if match is None or key is None:
        raise PlatformError(428, "RECOVERY_PRECONDITION_REQUIRED", "操作需提供 If-Match 與 Idempotency-Key。")
    if not re.fullmatch(r'"[1-9][0-9]{0,17}"', match) or not re.fullmatch(r"[A-Za-z0-9._:-]{8,128}", key):
        raise PlatformError(422, "RECOVERY_PRECONDITION_INVALID", "操作版號或冪等鍵格式不正確。")
    return int(match[1:-1]), key


@dataclass(frozen=True, slots=True)
class _GovernanceIssuer:
    issuer: Authenticator

    def authenticate(self, request: PlatformRequest) -> Principal:
        if "x-tenant-id" in request.headers:
            raise PlatformError(400, "UNTRUSTED_TENANT_HEADER")
        credential = request.headers.get("authorization")
        if not credential or "," in credential:
            raise PlatformError(401, "AUTHENTICATION_REQUIRED")
        try:
            actor = self.issuer.authenticate(replace(request, headers={"authorization": credential}))
        except Exception:
            raise PlatformError(401, "AUTHENTICATION_REQUIRED") from None
        if type(actor) is not Principal:
            raise PlatformError(401, "AUTHENTICATION_REQUIRED")
        return actor


def create_router(runtime, world: SyntheticWorld | None) -> APIRouter:
    services = compose_recovery(runtime, world)
    # Each child already owns its absolute /operations/... prefix.
    router = APIRouter()
    if services.workbench is not None:
        router.include_router(_provider_router(runtime, services.workbench))
    issuer = runtime.authenticator if world is not None else _GovernanceIssuer(runtime.authenticator)
    router.include_router(create_security_incident_router(issuer, services.incidents))
    router.include_router(create_privacy_router(issuer, services.privacy))
    router.include_router(create_vendor_router(issuer, services.vendors))
    router.include_router(create_drill_router(issuer, services.drills))
    return router


def _provider_router(runtime, workbench: RecoveryWorkbench) -> APIRouter:
    router = APIRouter(prefix=PROVIDER_RECOVERY_PATH, tags=["M14"])

    def principal(request: Request):
        return runtime.authenticator.authenticate(PlatformRequest(request.method, request.url.path, dict(request.headers)))

    @router.get("", operation_id="list_provider_recovery_cases")
    def list_provider_recovery_cases(request: Request):
        actor = principal(request)
        query = request.query_params
        kind = _kind(query.get("kind"), required=False)
        state, q, after, limit = query.get("state"), query.get("q", "").strip(), query.get("after"), query.get("limit", "50")
        if ((state is not None and state not in STATUSES) or len(q) > 160 or
                (after is not None and len(after) > 70) or not re.fullmatch(r"[1-9][0-9]{0,2}", limit) or int(limit) > 200):
            raise PlatformError(422, "RECOVERY_FILTER_INVALID", "請核對篩選條件。")
        return workbench.list(actor, kind, state, q.casefold(), after, int(limit))

    @router.get("/{original_id}", operation_id="get_provider_recovery_case")
    def get_provider_recovery_case(request: Request, original_id: str):
        actor = principal(request)
        value = workbench.get(actor, _kind(request.query_params.get("kind")), _id(original_id))
        return JSONResponse(value, headers={"ETag": f'"{value["version"]}"'})

    @router.post("/{original_id}/actions", operation_id="act_on_provider_recovery_case")
    async def act_on_provider_recovery_case(request: Request, original_id: str):
        actor = principal(request)
        kind = _kind(request.query_params.get("kind"))
        version, key = _action_headers(request)
        raw = await request.body()
        if len(raw) > 4096:
            raise PlatformError(422, "RECOVERY_ACTION_INVALID", "操作內容超出允許容量。")
        try:
            body = ActionInput.model_validate_json(raw)
        except ValidationError as exc:
            raise PlatformError(422, "RECOVERY_ACTION_INVALID", "操作或原因不符合契約。") from exc
        if (body.action == "handoff") != (body.reason is not None):
            raise PlatformError(422, "RECOVERY_REASON_INVALID", "交接操作需選擇原因。")
        value, replayed = workbench.act(
            actor, kind, _id(original_id), body.action, body.reason, version, key, request.state.correlation_id,
            plan=body.plan, root_cause=body.root_cause, follow_up=body.follow_up,
        )
        return JSONResponse(value, headers={
            "ETag": f'"{value["version"]}"', "Idempotency-Replayed": str(replayed).lower(),
        })

    return router
