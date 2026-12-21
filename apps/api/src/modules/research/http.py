"""Synthetic research file and review routes, mounted on the existing review case."""
from __future__ import annotations

import re
from copy import deepcopy
from datetime import datetime
from typing import Annotated, Literal
from urllib.parse import quote
from uuid import UUID

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, ConfigDict, StrictBool, StringConstraints, ValidationError

from longhao_platform.synthetic_world import SyntheticWorld
from longhao_platform.types import PlatformError, Request as PlatformRequest, utc_now

from .artifacts import metadata
from .service import ResearchWorkbench

ShortText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
InstrumentText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=40)]


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Instrument(StrictModel):
    market: InstrumentText
    instrument_code: InstrumentText
    instrument_type: Literal["equity", "etf", "fund", "bond", "other_approved"]


class Upload(StrictModel):
    filename: Annotated[str, StringConstraints(min_length=1, max_length=120)]
    content: Annotated[str, StringConstraints(min_length=1, max_length=65_536)]
    change_summary: ShortText
    signal_text: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=12_000)]
    base_version_id: UUID | None = None
    title: ShortText | None = None
    instrument: Instrument | None = None


class AdoptSource(StrictModel):
    source_digest: Annotated[str, StringConstraints(pattern=r"^[a-f0-9]{64}$")]
    title: ShortText
    instrument: Instrument
    signal_text: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=12_000)]
    risks: ShortText
    audience: ShortText
    source_confirmed: StrictBool
    recommendation_confirmed: StrictBool
    risks_confirmed: StrictBool
    audience_confirmed: StrictBool


class Checklist(StrictModel):
    source_confirmed: StrictBool
    figures_confirmed: StrictBool
    risks_confirmed: StrictBool


class Review(StrictModel):
    review_type: Literal["professional", "compliance"]
    disposition: Literal["approve", "request_evidence", "return", "reject"]
    checklist: Checklist
    note: ShortText


class PublicationAudience(StrictModel):
    policy_id: UUID
    policy_version: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]
    service_codes: list[Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]]
    restriction_policy_version: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]


class PublicationScope(StrictModel):
    action: Literal["entry", "update", "exit", "hold", "correction"]
    rationale: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=12_000)]
    signal_text: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=12_000)]
    template_version: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]
    audience_policy: PublicationAudience
    valid_from: datetime
    valid_until: datetime
    supersedes_recommendation_version_id: UUID | None = None


class SyntheticDecisionReadPort:
    """Narrow M05 read adapter for the local Decision Inbox composition.

    This adapter exposes only the immutable decision context needed to bind an
    already-created M06 review case.  It is installed only when ``SyntheticWorld``
    is active; normal provider wiring continues to supply the same named M05
    port.  The workbench still verifies the M06/M05 candidate tuple before it
    displays any content.
    """

    def __init__(self, inbox) -> None:
        self._inbox = inbox

    def get_case_for_review(self, tenant_id: str, review_case_id: str, *, member_access=None) -> dict | None:
        def read(store):
            case = next((row for row in store.cases.values()
                         if row.source.tenant_id == tenant_id
                         and row.review_case_id == review_case_id
                         and row.state == "handed_off"
                         and row.candidate_id is not None), None)
            if case is None:
                return None
            if case.source.kind == "member":
                if not member_access:
                    raise PlatformError(404, "RESEARCH_SOURCE_NOT_FOUND", "會員研究需要專屬授權。")
                if case.conflict_pending:
                    return None
                actor, assignee = member_access
                if not assignee or case.assigned_analyst_id != assignee:
                    return None
                self._inbox.intake.authorize_research(case.source, case.event, utc_now(), actor, assignee)
            elif member_access:
                return None
            return {
                "id": case.id,
                "tenant_id": case.source.tenant_id,
                "review_case_id": case.review_case_id,
                "candidate_id": case.candidate_id,
                "state": case.state,
                "conflict_pending": case.conflict_pending,
                "linked_research": case.linked_research,
                "event": case.event,
            }

        return deepcopy(self._inbox.repository.read(read))


def _uuid(value: str | None) -> str | None:
    if value is None:
        return None
    try:
        return str(UUID(value))
    except ValueError as exc:
        raise PlatformError(422, "RESEARCH_ID_INVALID", "研究案件、文件與版本須使用有效識別碼。") from exc


def _preconditions(request: Request) -> tuple[int, str]:
    match, key = request.headers.get("if-match"), request.headers.get("idempotency-key")
    if match is None or key is None:
        raise PlatformError(428, "RESEARCH_PRECONDITION_REQUIRED", "操作需要 If-Match 及 Idempotency-Key。")
    if not re.fullmatch(r'"[1-9][0-9]{0,17}"', match) or not re.fullmatch(r"[A-Za-z0-9._:-]{8,128}", key):
        raise PlatformError(422, "RESEARCH_PRECONDITION_INVALID", "版次或冪等鍵格式不正確。")
    return int(match[1:-1]), key


async def _payload(request: Request, model: type[StrictModel]) -> dict:
    raw = await request.body()
    if len(raw) > 435_000:
        raise PlatformError(422, "RESEARCH_INPUT_TOO_LARGE", "文件內容或表單超出合成環境容量。")
    try:
        return model.model_validate_json(raw).model_dump(mode="json", exclude_none=True)
    except ValidationError as exc:
        raise PlatformError(422, "RESEARCH_INPUT_INVALID", "請檢查必要欄位或文件格式。") from exc


def _versioned(value: dict, version: int, replay: bool | None = None, status: int = 200) -> JSONResponse:
    headers = {"ETag": f'"{version}"'}
    if replay is not None:
        headers["Idempotency-Replayed"] = str(replay).lower()
    return JSONResponse(value, status_code=status, headers=headers)


def create_router(runtime, world: SyntheticWorld) -> APIRouter:
    router = APIRouter(prefix="/review-cases/{review_case_id}", tags=["M07"])
    # The M05 Decision Inbox is attached during synthetic M05 composition.  A
    # provider-backed deployment supplies this named port directly instead.
    binding = world.modules.get("M05")
    inbox = getattr(runtime, "decision_inbox", None)
    if binding is not None and inbox is not None:
        binding.services.setdefault("decision_research_read", SyntheticDecisionReadPort(inbox))
    service = ResearchWorkbench(world)
    runtime.research_workbench = service

    def principal(request: Request):
        return runtime.authenticator.authenticate(PlatformRequest(request.method, request.url.path, dict(request.headers)))

    @router.get("/research-workbench", operation_id="get_research_case_workbench")
    def get_research_case_workbench(request: Request, review_case_id: str):
        actor = principal(request)
        value, etag = service.get(actor, _uuid(review_case_id), _uuid(request.query_params.get("version_id")),
                                  _uuid(request.query_params.get("compare_from_asset_id")))
        return _versioned(value, etag)

    @router.get("/research-artifacts/{asset_id}", operation_id="download_research_artifact")
    def download_research_artifact(request: Request, review_case_id: str, asset_id: str):
        asset, filename = service.download(principal(request), _uuid(review_case_id), _uuid(asset_id))
        file = metadata(asset, filename)
        return Response(asset.content.encode("utf-8"), media_type=file["media_type"], headers={
            "Content-Disposition": f"attachment; filename=research.txt; filename*=UTF-8''{quote(filename,safe='')}",
            "X-Content-Type-Options": "nosniff",
        })

    @router.post("/research-versions", operation_id="upload_research_version")
    async def upload_research_version(request: Request, review_case_id: str):
        actor = principal(request)
        version, key = _preconditions(request)
        value, etag, replayed = service.upload(
            actor, _uuid(review_case_id), await _payload(request, Upload), version, key, request.state.correlation_id,
        )
        return _versioned(value, etag, replayed, 201)

    @router.post("/research-versions/adopt-source", operation_id="adopt_research_source")
    async def adopt_research_source(request: Request, review_case_id: str):
        actor = principal(request)
        version, key = _preconditions(request)
        value, etag, replayed = service.upload(
            actor, _uuid(review_case_id), await _payload(request, AdoptSource), version, key,
            request.state.correlation_id, adopt=True,
        )
        return _versioned(value, etag, replayed, 201)

    @router.post("/research-versions/{report_version_id}/review", operation_id="review_research_workbench_version")
    async def review_research_workbench_version(request: Request, review_case_id: str, report_version_id: str):
        actor = principal(request)
        version, key = _preconditions(request)
        value, etag, replayed = service.review(
            actor, _uuid(review_case_id), _uuid(report_version_id), await _payload(request, Review),
            version, key, request.state.correlation_id,
        )
        return _versioned(value, etag, replayed, 201)

    @router.post("/research-versions/{report_version_id}/publication-scope", operation_id="set_research_publication_scope")
    async def set_research_publication_scope(request: Request, review_case_id: str, report_version_id: str):
        actor = principal(request)
        version, key = _preconditions(request)
        value, etag, replayed = service.set_publication_scope(
            actor, _uuid(review_case_id), _uuid(report_version_id), await _payload(request, PublicationScope),
            version, key, request.state.correlation_id,
        )
        return _versioned(value, etag, replayed, 201)

    return router
