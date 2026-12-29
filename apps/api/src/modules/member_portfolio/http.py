"""Authenticated HTTP commands and queries for UC-09 and UC-10."""
from __future__ import annotations

import re
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from longhao_platform.types import Command, PlatformError, Request as PlatformRequest

from .service import (
    AGGREGATE,
    ANALYSIS,
    BIND_SOURCE,
    RECONCILE_REFERENCE,
    REPORT_ADOPTION,
    REPORT_DISCREPANCY,
    REQUEST_DATA_UPDATE,
    REQUEST_PRIVACY_DELETION,
    REQUEST_REFERENCE,
    RESOLVE_DATA_UPDATE,
    RESOLVE_DISCREPANCY,
    RESOLVE_REVIEW,
    SET_AUTHORIZATION,
    SUPPLEMENT_DATA_UPDATE,
    MemberPortfolioService,
)

VERSION_TAG = re.compile(rb'"([1-9][0-9]{0,14})"')
PURPOSES = Literal["member_portfolio_analysis", "member_execution_reporting", "internal_business_analysis"]


class CommandBody(BaseModel):
    model_config = ConfigDict(extra="forbid")


class AuthorizationRequest(CommandBody):
    scopes: Annotated[list[PURPOSES], Field(max_length=3)]
    policy_version: Annotated[str, Field(min_length=1, max_length=80)]
    policy_sha256: Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]


class SourceRequest(CommandBody):
    source_snapshot_id: UUID
    advisor_id: UUID
    conflict_resolution_reason: Annotated[str, Field(min_length=1, max_length=500)] | None = None


class ReferenceRequestBody(CommandBody):
    advisor_id: UUID


class ReferenceReconcileBody(CommandBody):
    request_id: UUID | None = None


class DataUpdateRequestBody(CommandBody):
    reason: Annotated[str, Field(min_length=1, max_length=500)]
    source_snapshot_id: UUID | None = None


class DataUpdateSupplementBody(CommandBody):
    note: Annotated[str, Field(min_length=1, max_length=500)]
    source_snapshot_id: UUID | None = None


class DataUpdateResolveBody(CommandBody):
    resolution_note: Annotated[str, Field(min_length=1, max_length=500)]
    resolved_source_snapshot_id: UUID | None = None


class DiscrepancyRequestBody(CommandBody):
    reason: Annotated[str, Field(min_length=1, max_length=500)]
    evidence_ref: Annotated[str, Field(max_length=256)] | None = None
    evidence_version: Annotated[int, Field(ge=1)] | None = None


class DiscrepancyResolveBody(CommandBody):
    resolution: Literal["resolved_corrected", "resolved_no_change"]
    resolution_note: Annotated[str, Field(min_length=1, max_length=500)]
    corrected_evidence_version: Annotated[int, Field(ge=2)] | None = None


class ReviewResolutionBody(CommandBody):
    review_id: Annotated[str, Field(min_length=1, max_length=200)]
    resolution_note: Annotated[str, Field(min_length=1, max_length=500)]


class PrivacyDeletionRequestBody(CommandBody):
    kind: Literal["delete"]
    reason: Annotated[str, Field(min_length=1, max_length=500)]


class AdoptionRequest(CommandBody):
    adoption: Literal["adopted", "not_adopted"]
    executed_at: Annotated[str, Field(max_length=36)] | None = None


def require_uuid(value: str, field: str) -> UUID:
    try:
        return UUID(value)
    except ValueError as exc:
        raise PlatformError(422, "MEMBER_UUID_INVALID", f"{field} 需為 UUID。") from exc


def create_router(runtime, service: MemberPortfolioService) -> APIRouter:
    router = APIRouter(prefix="/member-portfolio-workspaces", tags=["M02"])

    def principal_for(request: Request):
        return runtime.authenticator.authenticate(PlatformRequest(request.method, request.url.path, dict(request.headers)))

    async def command_for(request: Request, operation: str, contract_id: str, schema: type[CommandBody], **context):
        principal = principal_for(request)
        contract = require_uuid(contract_id, "contract_id")
        tags = [value for name, value in request.headers.raw if name.lower() == b"if-match"]
        if not tags:
            raise PlatformError(428, "PRECONDITION_REQUIRED")
        match = VERSION_TAG.fullmatch(tags[0]) if len(tags) == 1 else None
        if match is None:
            raise PlatformError(422, "ETAG_INVALID")
        try:
            body = schema.model_validate_json(await request.body()).model_dump(mode="json")
        except ValidationError as exc:
            raise PlatformError(422, "MEMBER_REQUEST_INVALID", "欄位格式不符，請核對輸入。") from exc
        if operation == SET_AUTHORIZATION:
            scopes = body["scopes"]
            if len(scopes) != len(set(scopes)) or (scopes and ANALYSIS not in scopes):
                raise PlatformError(422, "MEMBER_SCOPES_INVALID", "執行回報與商業分析用途需先授權專屬投組分析。")
            body["scopes"] = sorted(scopes)
        if operation == RECONCILE_REFERENCE and body.get("request_id") is None and context.get("request_id") is None:
            raise PlatformError(422, "MEMBER_REQUEST_INVALID", "需提供原建立請求識別碼。")
        merged = {**body, **{k: v for k, v in context.items() if v is not None}}
        correlation_id = UUID(request.state.correlation_id)
        result = service.execute(principal, Command(
            # The contract already exposes an unconfigured workspace as wire version 1.
            operation, AGGREGATE, contract, int(match[1]) - 1, request.headers.get("Idempotency-Key", ""),
            merged, correlation_id,
        ))
        return JSONResponse(
            result.response, headers={"ETag": f'"{result.response["version"]}"', "Idempotency-Replayed": str(result.replayed).lower()},
        )

    def page_args(cursor: str | None, limit: str):
        if not limit.isascii() or not limit.isdigit() or len(limit) > 3 or not 1 <= int(limit) <= 200:
            raise PlatformError(422, "MEMBER_LIMIT_INVALID")
        return require_uuid(cursor, "cursor") if cursor is not None else None, int(limit)

    @router.get("", operation_id="list_member_portfolio_workspaces")
    def list_workspaces(request: Request, cursor: str | None = None, limit: str = "25"):
        return service.list_workspaces(principal_for(request), *page_args(cursor, limit))

    @router.get("/withdrawable-authorizations", operation_id="list_member_portfolio_withdrawable_authorizations")
    def list_withdrawable_authorizations(request: Request, cursor: str | None = None, limit: str = "25"):
        return service.withdrawable_authorizations(principal_for(request), *page_args(cursor, limit))

    @router.get("/{contract_id}", operation_id="get_member_portfolio_workspace")
    def get_workspace(request: Request, contract_id: str):
        principal = principal_for(request)
        detail = service.detail(principal, require_uuid(contract_id, "contract_id"))
        return JSONResponse(detail, headers={"ETag": f'"{detail["version"]}"'})

    @router.post("/{contract_id}/authorization", operation_id=SET_AUTHORIZATION)
    async def set_authorization(request: Request, contract_id: str):
        return await command_for(request, SET_AUTHORIZATION, contract_id, AuthorizationRequest)

    @router.post("/{contract_id}/remaining-review-resolutions", operation_id=RESOLVE_REVIEW)
    async def resolve_review(request: Request, contract_id: str):
        return await command_for(request, RESOLVE_REVIEW, contract_id, ReviewResolutionBody)

    @router.post("/{contract_id}/privacy-requests", operation_id=REQUEST_PRIVACY_DELETION)
    async def request_privacy_deletion(request: Request, contract_id: str):
        return await command_for(request, REQUEST_PRIVACY_DELETION, contract_id, PrivacyDeletionRequestBody)

    @router.post("/{contract_id}/portfolio", operation_id=BIND_SOURCE)
    async def bind_source(request: Request, contract_id: str):
        return await command_for(request, BIND_SOURCE, contract_id, SourceRequest)

    @router.get("/{contract_id}/reference-requests", operation_id="list_member_external_reference_requests")
    def list_reference_requests(request: Request, contract_id: str):
        return service.list_reference_requests(principal_for(request), require_uuid(contract_id, "contract_id"))

    @router.post("/{contract_id}/reference-requests", operation_id=REQUEST_REFERENCE)
    async def request_reference(request: Request, contract_id: str):
        return await command_for(request, REQUEST_REFERENCE, contract_id, ReferenceRequestBody)

    @router.post("/{contract_id}/reference-requests/{request_id}/reconcile", operation_id=RECONCILE_REFERENCE)
    async def reconcile_reference(request: Request, contract_id: str, request_id: str):
        return await command_for(
            request, RECONCILE_REFERENCE, contract_id, ReferenceReconcileBody,
            request_id=str(require_uuid(request_id, "request_id")),
        )

    @router.get("/{contract_id}/data-requests", operation_id="list_member_data_requests")
    def list_data_requests(request: Request, contract_id: str):
        return service.list_data_requests(principal_for(request), require_uuid(contract_id, "contract_id"))

    @router.post("/{contract_id}/data-requests", operation_id=REQUEST_DATA_UPDATE)
    async def request_data_update(request: Request, contract_id: str):
        return await command_for(request, REQUEST_DATA_UPDATE, contract_id, DataUpdateRequestBody)

    @router.post("/{contract_id}/data-requests/{request_id}/supplement", operation_id=SUPPLEMENT_DATA_UPDATE)
    async def supplement_data_update(request: Request, contract_id: str, request_id: str):
        return await command_for(
            request, SUPPLEMENT_DATA_UPDATE, contract_id, DataUpdateSupplementBody,
            request_id=str(require_uuid(request_id, "request_id")),
        )

    @router.post("/{contract_id}/data-requests/{request_id}/resolve", operation_id=RESOLVE_DATA_UPDATE)
    async def resolve_data_update(request: Request, contract_id: str, request_id: str):
        return await command_for(
            request, RESOLVE_DATA_UPDATE, contract_id, DataUpdateResolveBody,
            request_id=str(require_uuid(request_id, "request_id")),
        )

    @router.get("/{contract_id}/discrepancies", operation_id="list_member_execution_discrepancies")
    def list_discrepancies(request: Request, contract_id: str):
        return service.list_discrepancies(principal_for(request), require_uuid(contract_id, "contract_id"))

    @router.post("/{contract_id}/decisions/{decision_id}/discrepancies", operation_id=REPORT_DISCREPANCY)
    async def report_discrepancy(request: Request, contract_id: str, decision_id: str):
        return await command_for(
            request, REPORT_DISCREPANCY, contract_id, DiscrepancyRequestBody,
            decision_id=str(require_uuid(decision_id, "decision_id")),
        )

    @router.post("/{contract_id}/discrepancies/{discrepancy_id}/resolve", operation_id=RESOLVE_DISCREPANCY)
    async def resolve_discrepancy(request: Request, contract_id: str, discrepancy_id: str):
        return await command_for(
            request, RESOLVE_DISCREPANCY, contract_id, DiscrepancyResolveBody,
            discrepancy_id=str(require_uuid(discrepancy_id, "discrepancy_id")),
        )

    @router.post("/{contract_id}/decisions/{decision_id}/adoption-reports", operation_id=REPORT_ADOPTION)
    async def report_adoption(request: Request, contract_id: str, decision_id: str):
        return await command_for(
            request, REPORT_ADOPTION, contract_id, AdoptionRequest, decision_id=str(require_uuid(decision_id, "decision_id")),
        )

    @router.get("/{contract_id}/decisions/{decision_id}/execution-outcome", operation_id="get_member_portfolio_execution_outcome")
    def get_execution_outcome(request: Request, contract_id: str, decision_id: str, purpose: str = "service"):
        principal = principal_for(request)
        return service.execution_outcome_view(
            principal, require_uuid(contract_id, "contract_id"), require_uuid(decision_id, "decision_id"),
            purpose=purpose,  # type: ignore[arg-type]
        )

    return router
