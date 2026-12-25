"""FastAPI boundary for the synthetic Decision Inbox."""
from __future__ import annotations

from itertools import chain
import json
import re
from typing import Any, Callable, Iterable
from uuid import UUID

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from jsonschema import Draft202012Validator, FormatChecker, ValidationError
import yaml

from longhao_platform.app import PlatformRuntime
from longhao_platform.contracts import ROOT
from longhao_platform.types import PlatformError, Principal, Request as PlatformRequest
from modules.pantheon_intake.adapter import resolve_pantheon_adapter_context
from modules.pantheon_intake.domain import DomainError
from modules.pantheon_intake.ports import WebhookSignaturePort

from .intake import DecisionIntake
from .service import DecisionInbox

# More than every value an event of the largest allowed size can lack.
_ABSENT_VALUE_LIMIT = 2_000


def _key(request: Request) -> str:
    value = request.headers.get("idempotency-key")
    if value is None:
        raise PlatformError(428, "DECISION_IDEMPOTENCY_REQUIRED", "需要 Idempotency-Key。")
    if not re.fullmatch(r"[A-Za-z0-9._:-]{8,128}", value):
        raise PlatformError(422, "DECISION_IDEMPOTENCY_INVALID", "Idempotency-Key 格式不正確。")
    return value


def _expected_version(request: Request) -> int:
    value = request.headers.get("if-match")
    if value is None:
        raise PlatformError(428, "DECISION_VERSION_REQUIRED", "需要 If-Match。")
    if not re.fullmatch(r'"[1-9][0-9]{0,17}"', value):
        raise PlatformError(422, "DECISION_VERSION_INVALID", "If-Match 必須是整數強版號。")
    return int(value[1:-1])


def _uuid(value: str) -> str:
    try:
        return str(UUID(value))
    except ValueError as exc:
        raise PlatformError(422, "DECISION_IDENTIFIER_INVALID", "識別碼須為 UUID。") from exc


def _versioned(body: dict[str, Any], replayed: bool | None = None) -> JSONResponse:
    headers = {"ETag": f'"{body["version"]}"'}
    if replayed is not None:
        headers["Idempotency-Replayed"] = str(replayed).lower()
    return JSONResponse(body, headers=headers)


def _absent_fields(event: Any, problems: Iterable[ValidationError]) -> list[str]:
    """The fields to send again, or none when more than absence is wrong or the event cannot be identified."""
    fields: set[str] = set()
    for count, problem in enumerate(problems):
        path = list(problem.absolute_path)
        if count >= _ABSENT_VALUE_LIMIT or not isinstance(event, dict):
            return []
        if problem.validator == "required":
            fields.update(path[:1] or (name for name in problem.validator_value if name not in event))
        elif path and isinstance(path[-1], str) and problem.instance in (None, "", []):
            fields.add(path[0])
        else:
            return []
    # Whatever is present is valid now. Only presence, spelling and the digest are left to check.
    portfolio = event.get("portfolio")
    if not (event.get("event_id") and event.get("event_version") and portfolio and portfolio.get("kind")
            and event.get("payload_sha256") and str(UUID(event["event_id"])) == event["event_id"]):
        return []
    try:
        DecisionIntake.verify_payload_hash(event)
    except (PlatformError, UnicodeEncodeError):
        return []
    return sorted(fields)


def create_router(
    runtime: PlatformRuntime, inbox: DecisionInbox, verifier: WebhookSignaturePort, tenant_id: str,
) -> APIRouter:
    router = APIRouter(tags=["M05"])
    with (ROOT / "api/openapi.yaml").open(encoding="utf-8") as file:
        schemas = yaml.safe_load(file)["components"]["schemas"]
    validators = {
        name: Draft202012Validator(
            {"$ref": f"#/components/schemas/{name}", "components": {"schemas": schemas}},
            format_checker=FormatChecker(),
        )
        for name in ("DecisionEventInput", "DecisionInboxAction")
    }

    def staff(request: Request) -> Principal:
        return runtime.authenticator.authenticate(
            PlatformRequest(request.method, request.url.path, dict(request.headers)),
        )

    def payload(
        raw: bytes, schema: str, keep: Callable[[Any, Iterable[ValidationError], PlatformError], None] | None = None,
    ) -> dict[str, Any]:
        if len(raw) > 250_000:
            raise PlatformError(422, "DECISION_PAYLOAD_TOO_LARGE", "事件或操作超出允許容量。")
        try:
            body = json.loads(raw)
        except (ValueError, RecursionError) as exc:
            raise PlatformError(400, "DECISION_JSON_INVALID", "請提供有效 JSON。") from exc
        problems = validators[schema].iter_errors(body)
        problem = next(problems, None)
        if problem is not None:
            field = ".".join(str(part) for part in problem.absolute_path)
            refusal = PlatformError(422, "DECISION_SCHEMA_INVALID", f"請核對必填欄位與格式。{field}")
            if keep is not None:
                keep(body, chain([problem], problems), refusal)
            raise refusal
        return body

    @router.post("/decision-events", operation_id="ingest_decision_event")
    async def ingest_decision_event(request: Request):
        if request.headers.get("x-tenant-id"):
            raise PlatformError(400, "UNTRUSTED_TENANT_HEADER", "Tenant 由驗證過的整合身分取得。")
        raw = await request.body()
        try:
            context = resolve_pantheon_adapter_context(
                verifier, tenant_id=tenant_id, method=request.method, path=request.url.path,
                headers=dict(request.headers), raw_body=raw,
            )
        except DomainError as exc:
            raise PlatformError(401, "INTEGRATION_SIGNATURE_INVALID", "未接受 webhook 簽章。") from exc

        def keep(event: Any, problems: Iterable[ValidationError], refusal: PlatformError) -> None:
            if fields := _absent_fields(event, problems):
                inbox.keep_incomplete(
                    context.tenant_id, context.actor_id, event, fields, refusal, request.state.correlation_id,
                )

        event = payload(raw, "DecisionEventInput", keep)
        if _uuid(event["event_id"]) != event["event_id"]:
            raise PlatformError(422, "DECISION_IDENTIFIER_INVALID", "事件 UUID 須使用標準小寫格式。")
        value, duplicate = inbox.ingest(context.tenant_id, context.actor_id, event, _key(request), request.state.correlation_id)
        return JSONResponse(value, status_code=202, headers={"Idempotency-Replayed": str(duplicate).lower()})

    @router.get("/decision-cases", operation_id="list_decision_cases")
    async def list_decision_cases(request: Request):
        principal = staff(request)
        query = request.query_params
        kind, search = query.get("portfolio_kind"), query.get("q", "").strip()
        review_id, after_id = query.get("review_case_id"), query.get("after_id")
        limit = query.get("limit", "50")
        if kind not in {None, "model", "member"} or len(search) > 100 or not re.fullmatch(r"[1-9][0-9]{0,2}", limit) or int(limit) > 200:
            raise PlatformError(422, "DECISION_FILTER_INVALID", "請核對事件類型、搜尋字串與筆數。")
        return inbox.list_cases(
            principal, kind, search, _uuid(review_id) if review_id else None,
            _uuid(after_id) if after_id else None, int(limit),
        )

    @router.get("/decision-cases/{decision_case_id}", operation_id="get_decision_case")
    async def get_decision_case(request: Request, decision_case_id: str):
        return _versioned(inbox.get_case(staff(request), _uuid(decision_case_id)))

    @router.get("/decision-cases/{decision_case_id}/source-status", operation_id="get_decision_source_status")
    async def get_decision_source_status(request: Request, decision_case_id: str):
        return inbox.source_status(staff(request), _uuid(decision_case_id))

    @router.post("/decision-cases/{decision_case_id}/actions", operation_id="act_on_decision_case")
    async def act_on_decision_case(request: Request, decision_case_id: str):
        principal = staff(request)
        body = payload(await request.body(), "DecisionInboxAction")
        value, replayed = inbox.act(
            principal, _uuid(decision_case_id), body, _expected_version(request), _key(request),
            request.state.correlation_id,
        )
        return _versioned(value, replayed)

    return router
