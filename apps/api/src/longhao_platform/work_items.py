"""Shared, authorized work-item projection for the admin home.

The shell deliberately does not own a shadow task database. It reads each
module's normal list endpoint using the already authenticated request identity,
so the module remains authoritative for its tenant, role, and row-level policy.
Feature modules may add a ``WorkItemSource`` to ``PlatformRuntime`` without
changing the shell response contract.
"""
from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from typing import Any, Protocol
from urllib.parse import urlencode, urlsplit

import httpx

from longhao_platform.types import PlatformError, Principal


STAFF_ROLES = frozenset({
    "platform_admin", "internal_auditor", "cms_operator", "cms_supervisor",
    "contract_operator", "contract_supervisor", "company_acceptor", "kyc_reviewer",
    "suitability_reviewer", "suitability_authorizer", "aml_officer", "aml_supervisor",
    "analyst", "analyst_reviewer", "analyst_signer", "research_supervisor",
    "compliance_reviewer", "compliance_supervisor", "delivery_operator", "delivery_supervisor",
    "sales", "sales_supervisor", "marketing", "hr_operator", "commission_operator",
    "commission_approver", "payroll_operator", "finance_operator", "finance_checker",
    "service_agent", "service_supervisor", "product_operator", "hr_supervisor",
    "control_remediation_owner", "member_portfolio_advisor", "member_portfolio_supervisor",
})


SUMMARY_ROLES = frozenset({"sales_supervisor", "service_supervisor", "finance_operator", "internal_auditor"})


@dataclass(frozen=True, slots=True)
class WorkItem:
    """The minimum common task information required by UX v4 UI-01.

    ``tenant_id`` stays internal. The shell applies it after a module has
    already authorized its own endpoint; this is a defence-in-depth guard
    against a future source returning an incorrectly scoped row.
    """

    tenant_id: str
    work_item_id: str
    workspace: str
    work_type: str
    title: str
    source: str
    subject: str
    reason: str
    assignee: str
    due_at: str | None
    priority: str
    status: str
    next_step: str
    open_path: str
    correlation_reference: str | None = None
    safe_recovery: str | None = None
    sent_at: str | None = None
    last_query_at: str | None = None

    # Only source-owned assignment fields carry actor identities. Role labels do not.
    assigned_actor_id: str | None = None

    pool_customer_id: str | None = None

    def public_view(self, viewer_id: str | None = None) -> dict[str, object]:
        row = asdict(self)
        row.pop("tenant_id")
        if self.pool_customer_id is None:
            row.pop("pool_customer_id")
        assigned = row.pop("assigned_actor_id")
        if assigned and viewer_id:
            row["assigned_to_other"] = assigned != viewer_id
        return row


ProjectRows = Callable[[Mapping[str, object]], Iterable[WorkItem]]


@dataclass(frozen=True, slots=True)
class WorkItemSource:
    """An authorized module list endpoint that can feed the shared shell.

    The source endpoint, rather than a UI role list, makes the authorization
    decision. A source must return only the request principal's permitted rows
    and include each row's tenant in the projected ``WorkItem``.
    """

    name: str
    endpoint: str
    project: ProjectRows


class RuntimeWithWorkItemSources(Protocol):
    work_item_sources: list[WorkItemSource]


def register_work_item_source(runtime: RuntimeWithWorkItemSources, source: WorkItemSource) -> None:
    """Register a module-owned list adapter without changing the shell API."""

    endpoint = urlsplit(source.endpoint)
    if (endpoint.scheme or endpoint.netloc or not endpoint.path.startswith("/api/v1/")
            or endpoint.path.rstrip("/") == "/api/v1/work-items"):
        raise ValueError(f"invalid work-item source endpoint: {source.endpoint}")
    if any(existing.name == source.name for existing in runtime.work_item_sources):
        raise ValueError(f"duplicate work-item source: {source.name}")
    runtime.work_item_sources.append(source)


def _page_items(body: Mapping[str, object]) -> list[Mapping[str, object]]:
    rows = body.get("items")
    if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
        raise ValueError("source response did not contain an item list")
    return rows


def _text(row: Mapping[str, object], key: str, fallback: str = "未提供") -> str:
    value = row.get(key)
    return value if isinstance(value, str) and value else fallback


def _optional_text(row: Mapping[str, object], key: str) -> str | None:
    value = row.get(key)
    return value if isinstance(value, str) and value else None


def _priority(value: object, fallback: str = "normal") -> str:
    return value if isinstance(value, str) and value in {"low", "normal", "high", "urgent"} else fallback


def _crm_items(body: Mapping[str, object]) -> Iterable[WorkItem]:
    for row in _page_items(body):
        state = _text(row, "state")
        opportunity_id = _optional_text(row, "opportunity_id")
        kind = _text(row, "worklist")
        actions = row.get("allowed_actions")
        summary_only = kind == "company_pool" and (
            not isinstance(actions, list) or "set_next_action" not in actions
        )
        if summary_only:
            open_path = "/crm/worklists"
        elif opportunity_id:
            open_path = f"/crm/opportunities/{opportunity_id}"
        elif kind == "company_pool":
            open_path = "/ownership/pool"
        else:
            open_path = "/crm/worklists"
        reasons = row.get("reason_codes")
        reason = "、".join(value for value in reasons if isinstance(value, str)) if isinstance(reasons, list) else "待辦規則"
        action = _text(row, "action_type")
        title = "公司名單摘要（唯讀）" if summary_only else f"CRM 待辦：{action}"
        next_step = "僅供查閱，後續由獲授權的業務人員處理" if summary_only else action
        status = "completed" if state in {"completed", "cancelled"} else "in_progress"
        # M10 scheduling permission does not authorize outreach. Necessary service remains available.
        if state == "suppressed" or row.get("suppression_applied") is True:
            reason = "目前限制主動聯絡"
            if action != "resolve_issue":
                title = "公司名單摘要（唯讀）" if summary_only else "CRM 聯絡受限"
                next_step = "停止主動聯絡，待來源確認限制解除後再依權限處理"
                if status != "completed":
                    status = "blocked"
        yield WorkItem(
            tenant_id=_text(row, "tenant_id"), work_item_id=f"crm:{_text(row, 'id')}",
            workspace="業務機會與績效", work_type=kind,
            title=title,
            source=f"CRM {_text(row, 'suggestion_origin', '工作清單')}",
            subject=f"客戶：{_text(row, 'customer_id')}", reason=reason,
            assigned_actor_id=_optional_text(row, "owner_id"),
            assignee=_text(row, "owner_id", "尚未指派"), due_at=_optional_text(row, "due_at"),
            priority="high" if state in {"open", "assigned"} else "normal",
            status=status, next_step=next_step,
            open_path=open_path,
            pool_customer_id=_text(row, "customer_id") if open_path == "/ownership/pool" else None,
        )


def _service_case_items(body: Mapping[str, object]) -> Iterable[WorkItem]:
    for row in _page_items(body):
        state = _text(row, "state")
        yield WorkItem(
            tenant_id=_text(row, "tenant_id"), work_item_id=f"support:{_text(row, 'id')}",
            workspace="服務與客服", work_type=_text(row, "category"),
            title=_text(row, "subject"), source=f"{_text(row, 'intake_channel')} 客服收件",
            subject=f"案件：{_text(row, 'id')}", reason=f"案件狀態：{state}",
            assigned_actor_id=_optional_text(row, "assignee_id"),
            assignee=_text(row, "assignee_id", "待主管指派"), due_at=_optional_text(row, "first_response_due_at"),
            priority=_priority(row.get("priority")),
            status="completed" if state in {"resolved", "closed"} else "waiting_person" if state.startswith("waiting_") else "in_progress",
            next_step="開啟案件並查看交接脈絡", open_path=f"/support/{_text(row, 'id')}",
        )


def _finance_reconciliation_items(body: Mapping[str, object]) -> Iterable[WorkItem]:
    for row in _page_items(body):
        state = _text(row, "state", _text(row, "status"))
        yield WorkItem(
            tenant_id=_text(row, "tenant_id"), work_item_id=f"finance-reconciliation:{_text(row, 'id')}",
            workspace="財會與獎金", work_type="對帳差異",
            title=f"處理 {_text(row, 'difference_type')} 對帳差異",
            source=f"結算：{_text(row, 'settlement_id')}", subject=_text(row, "payment_id", "未配對結算項目"),
            reason=f"差異狀態：{state}", assigned_actor_id=_optional_text(row, "owner_id"),
            assignee=_text(row, "owner_id", "待財務處理"),
            due_at=None, priority="high" if state in {"open", "escalated"} else "normal",
            status="completed" if state == "resolved" else "blocked" if state == "escalated" else "in_progress",
            next_step="開啟對帳工作台並依授權處理",
            open_path="/finance/reconciliation?" + urlencode({"item": _text(row, "id")}),
        )


def _aml_items(body: Mapping[str, object]) -> Iterable[WorkItem]:
    # This mapper receives rows only after M04's own restricted-case policy has
    # authorized the request. Do not duplicate sensitive source or reason text
    # in the shared projection.
    for row in _page_items(body):
        state = _text(row, "state")
        actions = row.get("allowed_actions")
        if state in {"closed", "cleared", "rejected"}:
            status, step = "completed", "查看結案紀錄"
        elif isinstance(actions, list) and "decide_aml_case" in actions:
            status, step = "ready_for_decision", "覆核並核決受限案件"
        elif isinstance(actions, list) and "add_aml_case_action" in actions:
            status, step = "in_progress", "調查受限案件"
        else:
            status, step = "waiting_person", "唯讀查閱受限案件"
        yield WorkItem(
            tenant_id=_text(row, "tenant_id"), work_item_id=f"aml:{_text(row, 'id')}",
            workspace="法遵與AML", work_type="受限例外", title="AML 受限案件",
            source="AML/CFT 篩檢", subject=f"受限案件：{_text(row, 'id')}",
            reason="需要授權專責人員檢視", assigned_actor_id=_optional_text(row, "assignee_id"),
            assignee=_text(row, "assignee_id", "AML 授權工作區"),
            due_at=_optional_text(row, "next_review_due_at"), priority="urgent",
            status=status, next_step=step, open_path=f"/aml/cases/{_text(row, 'id')}",
        )


def _research_candidate_items(body: Mapping[str, object]) -> Iterable[WorkItem]:
    for row in _page_items(body):
        state = _text(row, "state", _text(row, "status"))
        if state in {"superseded", "rejected", "cancelled"}:
            continue
        yield WorkItem(
            tenant_id=_text(row, "tenant_id"), work_item_id=f"research:{_text(row, 'id')}",
            workspace="研究與決策", work_type="研究候選",
            title="確認研究候選與來源版本", source="Pantheon adapter",
            subject=f"候選：{_text(row, 'id')}", reason=f"候選狀態：{state}",
            assignee="待研究指派", due_at=_optional_text(row, "due_at"), priority="high",
            status="ready_for_decision" if state in {"ready", "received"} else "in_progress",
            next_step="開啟研究候選佇列並確認下一步", open_path=f"/research/candidates/{_text(row, 'id')}",
        )


def _delivery_items(body: Mapping[str, object]) -> Iterable[WorkItem]:
    for row in _page_items(body):
        state = _text(row, "state", _text(row, "status"))
        if state not in {"queued", "failed", "unknown"}:
            continue
        unknown = state == "unknown"
        delivery_id = _text(row, "id")
        actions = row.get("allowed_actions")
        can_reconcile = isinstance(actions, list) and "reconcile_delivery" in actions
        yield WorkItem(
            tenant_id=_text(row, "tenant_id"), work_item_id=f"delivery:{delivery_id}",
            workspace="發布與交付", work_type="交付回執",
            title="確認訊號交付結果", source="LegendFlow delivery receipt",
            subject=f"交付：{delivery_id}", reason=f"交付狀態：{state}",
            assignee="交付作業員", due_at=_optional_text(row, "expires_at"), priority="urgent" if unknown else "high",
            status="unknown_external_result" if unknown else "waiting_external" if state == "queued" else "blocked",
            next_step="查詢原交付，確認後再決定是否安全重試" if unknown else "開啟交付工作台確認結果",
            open_path=f"/deliveries?delivery={delivery_id}",
            correlation_reference=_text(row, "provider_message_ref", delivery_id) if unknown or state == "queued" else None,
            sent_at=_optional_text(row, "sent_at"),
            last_query_at=_optional_text(row, "last_query_at"),
            safe_recovery=("查詢原交付" if can_reconcile else "轉交有權限的交付人員查詢原筆") if unknown else None,
        )


DEFAULT_SOURCES = {
    "M10": WorkItemSource("crm", "/api/v1/crm/worklists", _crm_items),
    "M13": WorkItemSource("service_cases", "/api/v1/service-cases", _service_case_items),
    "M14": WorkItemSource("finance_reconciliation", "/api/v1/finance/reconciliation-items", _finance_reconciliation_items),
    "M04": WorkItemSource("aml", "/api/v1/aml/cases", _aml_items),
    "M05": WorkItemSource("research_candidates", "/api/v1/research-candidates", _research_candidate_items),
    "M09": WorkItemSource("deliveries", "/api/v1/deliveries", _delivery_items),
}

_MAX_SOURCE_PAGES = 40


async def _read_source_pages(
    client: httpx.AsyncClient, source: WorkItemSource, headers: dict[str, str],
) -> Iterable[WorkItem]:
    params: dict[str, str] = {}
    items: list[WorkItem] = []
    seen_cursors: set[str] = set()
    for page_number in range(_MAX_SOURCE_PAGES):
        response = await client.get(source.endpoint, headers=headers, params=params or None)
        # Source-owned ACLs decide eligibility. A revoked permission during a
        # multi-page scan makes the whole source unavailable to this request.
        if response.status_code == 403:
            return ()
        if not response.is_success:
            raise PlatformError(503, "WORK_ITEM_SOURCE_UNAVAILABLE", "有工作清單來源暫時無法取得，請重新載入。", retryable=True)
        try:
            page = response.json()
            if not isinstance(page, dict):
                raise ValueError("source response was not an object")
            items.extend(source.project(page))
            cursor = page.get("next_cursor")
            if cursor is None:
                return items
            as_of = page.get("as_of")
            if (
                not isinstance(cursor, str) or not cursor or cursor in seen_cursors
                or not isinstance(as_of, str) or not as_of
                or (page_number > 0 and as_of != params["as_of"])
            ):
                raise ValueError("source pagination did not advance within one snapshot")
        except (TypeError, ValueError) as exc:
            raise PlatformError(503, "WORK_ITEM_SOURCE_INVALID", "有工作清單來源回傳格式無效，請重新載入。", retryable=True) from exc
        seen_cursors.add(cursor)
        params = {"cursor": cursor, "as_of": as_of}
    raise PlatformError(
        503, "WORK_ITEM_SOURCE_LIMIT", "待辦超過工作台掃描上限，請開啟對應工作區的分頁清單。",
    )


async def list_work_items(
    runtime: RuntimeWithWorkItemSources,
    app: Any,
    principal: Principal,
    authorization: str | None,
) -> dict[str, object]:
    """Collect permitted module work through their normal, authenticated APIs."""

    if not principal.enabled or principal.actor_type != "human" or principal.roles.isdisjoint(STAFF_ROLES):
        raise PlatformError(403, "WORKSPACE_ACCESS_DENIED", "此身分沒有內部工作台存取權。")

    headers = {"Accept": "application/json"}
    if authorization:
        headers["Authorization"] = authorization
    by_id: dict[str, WorkItem] = {}
    tenant_id = str(principal.tenant_id)
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://longhao.internal") as client:
        for source in runtime.work_item_sources:
            for item in await _read_source_pages(client, source, headers):
                if item.tenant_id == tenant_id:
                    by_id.setdefault(item.work_item_id, item)

    items = sorted(by_id.values(), key=lambda item: (item.due_at is None, item.due_at or "", item.work_item_id))
    result: dict[str, object] = {"items": [item.public_view(str(principal.actor_id)) for item in items]}
    if principal.roles & SUMMARY_ROLES:
        result["team_summary"] = {
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "scope": "本次載入、目前身分可見的工作",
            "open_count": sum(item.status != "completed" for item in items),
            "unknown_external_count": sum(item.status == "unknown_external_result" for item in items),
        }
    return result
