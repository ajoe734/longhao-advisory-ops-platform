"""Purpose-bound M03 staff routes and member self-service routes."""
import json
import re
from dataclasses import replace
from uuid import UUID

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from longhao_platform.types import PlatformError

from .service import HANDLINGS, JUDGEMENTS
from .work_items import PATH as WORK_ITEMS_PATH


def _staff(context):
    if context.principal_type != "staff" or "suitability_reviewer" not in context.roles:
        raise PlatformError(403, "matching_staff_required", "需要適合度審查人員權限。")


def _sales(context):
    if context.principal_type != "staff" or "sales" not in context.roles:
        raise PlatformError(403, "matching_sales_required", "需要業務人員權限。")


def _member(context):
    if context.principal_type != "customer" or "member" not in context.roles or not context.customer_id:
        raise PlatformError(403, "matching_member_required", "需要本人會員身分。")


def _customer_id(value):
    try:
        normalized = str(UUID(value))
    except ValueError as exc:
        raise PlatformError(422, "matching_invalid_customer", "客戶 ID 格式錯誤。") from exc
    if normalized != value.lower():
        raise PlatformError(422, "matching_invalid_customer", "客戶 ID 格式錯誤。")
    return normalized


def _positive(value):
    if not re.fullmatch(r"[1-9][0-9]{0,17}", value):
        raise PlatformError(422, "matching_invalid_version", "評估版本格式錯誤。")
    return int(value)


def _unique_fields(pairs: list[tuple[str, object]]) -> dict[str, object]:
    fields = {}
    for name, value in pairs:
        if name in fields:
            raise ValueError("duplicate JSON member")
        fields[name] = value
    return fields


async def _command(request):
    keys = [value for name, value in request.headers.raw if name.lower() == b"idempotency-key"]
    if len(keys) != 1 or not re.fullmatch(rb"[A-Za-z0-9._:-]{8,128}", keys[0]):
        raise PlatformError(422, "matching_invalid_idempotency_key", "重試鍵格式錯誤。")
    key = keys[0].decode("ascii")
    etags = request.headers.getlist("If-Match")
    if not etags or etags == [""]:
        raise PlatformError(428, "matching_version_required", "請提供畫面載入時的版本。")
    if len(etags) != 1 or not re.fullmatch(r'"[1-9][0-9]{0,17}"', etags[0]):
        raise PlatformError(422, "matching_invalid_version", "版本格式錯誤。")
    expected = int(etags[0][1:-1])
    try:
        payload = json.loads(await request.body(), object_pairs_hook=_unique_fields)
    except ValueError as exc:
        raise PlatformError(422, "matching_invalid_payload", "請提供 JSON 物件。") from exc
    if not isinstance(payload, dict):
        raise PlatformError(422, "matching_invalid_payload", "請提供 JSON 物件。")
    return key, expected, payload


def _response(result, replayed=None):
    headers = {"ETag": f'"{result["version"]}"'}
    if replayed is not None:
        headers["Idempotency-Replayed"] = str(replayed).lower()
    return JSONResponse(result, headers=headers)


def router_for(service, resolve_context):
    router = APIRouter(tags=["M03"])
    staff_path = "/customers/{customer_id}/portfolio-matching"
    member_path = "/member/portfolio-matching"

    @router.get(staff_path, operation_id="get_portfolio_matching")
    def staff_view(request: Request, customer_id: str):
        context = resolve_context(request)
        _staff(context)
        version = request.query_params.get("evaluation_version")
        result = service.get((context.tenant_id, _customer_id(customer_id)), run_version=None if version is None else _positive(version))
        return _response(result)

    @router.get(staff_path + "/clarification", operation_id="get_portfolio_matching_clarification")
    def clarification(request: Request, customer_id: str):
        context = resolve_context(request)
        _staff(context)
        version = request.query_params.get("evaluation_version")
        return _response(service.clarification((context.tenant_id, _customer_id(customer_id)),
                                               run_version=None if version is None else _positive(version)))

    @router.post(staff_path + "/clarification", operation_id="record_portfolio_matching_judgement")
    async def record_judgement(request: Request, customer_id: str):
        context = resolve_context(request)
        _staff(context)
        key, expected, payload = await _command(request)
        action = payload.get("action")
        if action not in tuple(JUDGEMENTS):
            raise PlatformError(422, "matching_invalid_action", "請選擇有效的判斷結論。")
        fields = {"action", "reason"} | ({"contract_id", "handling"} if action == "propose_service_handling" else set())
        reason = payload.get("reason")
        if set(payload) != fields or not isinstance(reason, str) or not reason.strip() or len(reason) > 1000:
            raise PlatformError(422, "matching_invalid_judgement", "請填寫 1 至 1000 字的理由，且不要附加其他欄位。")
        contract_id, handling = payload.get("contract_id"), payload.get("handling")
        if action == "propose_service_handling":
            if handling not in tuple(HANDLINGS):
                raise PlatformError(422, "matching_invalid_judgement", "請選擇續行、限縮新建議或契約調整。")
            try:
                contract_id = str(UUID(contract_id))
            except (AttributeError, TypeError, ValueError) as exc:
                raise PlatformError(422, "matching_invalid_judgement", "契約 ID 格式錯誤。") from exc
        # The contract source reauthorizes this purpose. It is fixed here, never taken from the request.
        result, replayed = service.record_judgement(
            replace(context, purpose="suitability_review"), _customer_id(customer_id), key, expected, action, reason.strip(),
            contract_id=contract_id, handling=handling, correlation_id=request.state.correlation_id,
        )
        return _response(result, replayed)

    @router.get("/customers/{customer_id}/available-services", operation_id="get_customer_available_services")
    def available_services(request: Request, customer_id: str):
        context = resolve_context(request)
        _sales(context)
        return service.available_services((context.tenant_id, _customer_id(customer_id)))

    @router.get(staff_path + "/contract-impact", operation_id="get_portfolio_matching_contract_impact")
    def contract_impact(request: Request, customer_id: str):
        context = resolve_context(request)
        _staff(context)
        query = request.query_params
        if sorted(name for name, _ in query.multi_items()) != ["current_version", "previous_version"]:
            raise PlatformError(422, "matching_invalid_query", "請各提供一次新舊評估版本，且不要附加其他參數。")
        # The contract source reauthorizes this purpose. It is fixed here, never taken from the request.
        return service.contract_impact(
            replace(context, purpose="suitability_review"), _customer_id(customer_id),
            previous_version=_positive(query["previous_version"]), current_version=_positive(query["current_version"]),
        )

    @router.post(staff_path + "/evaluations", operation_id="evaluate_portfolio_matching")
    async def evaluate_matching(request: Request, customer_id: str):
        context = resolve_context(request)
        _staff(context)
        key, expected, payload = await _command(request)
        action = payload.get("action")
        if set(payload) != {"action"} or action not in ("evaluate", "request_clarification"):
            raise PlatformError(422, "matching_invalid_action", "請選擇評估或請求釐清。")
        result, replayed = service.staff_command(
            (context.tenant_id, _customer_id(customer_id)), context.actor_id, key, expected, action,
            correlation_id=request.state.correlation_id,
        )
        return _response(result, replayed)

    @router.get(member_path, operation_id="get_member_portfolio_matching")
    def member_view(request: Request):
        context = resolve_context(request)
        _member(context)
        return _response(service.get((context.tenant_id, context.customer_id), member=True))

    @router.post(member_path + "/selection", operation_id="choose_member_portfolio_matching")
    async def member_choice(request: Request):
        context = resolve_context(request)
        _member(context)
        key, expected, payload = await _command(request)
        action = payload.get("action")
        refs = payload.get("portfolio_refs")
        if action not in ("select", "decline", "resume") or set(payload) != {"action", "portfolio_refs"}:
            raise PlatformError(422, "matching_invalid_action", "請選擇組合、放棄或重新開啟。")
        if not isinstance(refs, list) or len(refs) > 10 or any(not isinstance(ref, str) or not 1 <= len(ref) <= 256 for ref in refs):
            raise PlatformError(422, "matching_invalid_selection", "組合引用格式錯誤。")
        if len(set(refs)) != len(refs) or bool(refs) != (action == "select"):
            raise PlatformError(422, "matching_invalid_selection", "組合引用必須唯一，且只有選擇時可提供。")
        result, replayed = service.member_command(
            (context.tenant_id, context.customer_id), context.actor_id, key, expected, action, refs,
            correlation_id=request.state.correlation_id,
        )
        return _response(result, replayed)

    # Read by the shared workbench only, like the M01 source. Not a published operation.
    @router.get(WORK_ITEMS_PATH, include_in_schema=False)
    def work_items(request: Request):
        context = resolve_context(request)
        if context.principal_type != "staff" or context.roles.isdisjoint(
                {"cms_operator", "contract_operator", "suitability_reviewer"}):
            raise PlatformError(403, "matching_work_items_denied", "此身分沒有適合度交接工作。")
        if request.query_params:
            raise PlatformError(422, "UNSUPPORTED_WORK_ITEM_QUERY")
        return service.work_items(context)

    @router.get(staff_path + "/overdue-notices", operation_id="list_portfolio_matching_overdue_notices")
    def staff_overdue_notices(request: Request, customer_id: str):
        context = resolve_context(request)
        _staff(context)
        return service.overdue_notices((context.tenant_id, _customer_id(customer_id)), member=False)

    @router.get(member_path + "/overdue-notices", operation_id="list_member_portfolio_matching_overdue_notices")
    def member_overdue_notices(request: Request):
        context = resolve_context(request)
        _member(context)
        return service.overdue_notices((context.tenant_id, context.customer_id), member=True)

    @router.get("/portfolio-matching/metrics", operation_id="get_portfolio_matching_metrics")
    def metrics(request: Request):
        context = resolve_context(request)
        _staff(context)
        cohort = request.query_params.get("cohort")
        if cohort is not None and not re.fullmatch(r"[0-9]{4}-(?:0[1-9]|1[0-2])/[a-z0-9-]{1,80}", cohort):
            raise PlatformError(422, "matching_invalid_cohort", "請提供期間與規則版本。")
        return service.metrics(context.tenant_id, cohort)

    return router
