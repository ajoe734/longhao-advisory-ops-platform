"""Shared, authorized work-item projection for the admin home.

The shell deliberately does not own a shadow task database. It reads each
module's normal list endpoint using the already authenticated request identity,
so the module remains authoritative for its tenant, role, and row-level policy.
Feature modules may add a ``WorkItemSource`` to ``PlatformRuntime`` without
changing the shell response contract.
"""
from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from dataclasses import asdict, dataclass, replace
from datetime import datetime, timezone
from typing import Any, Protocol, TypeVar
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
class WorkAssignment:
    """Which existing module command, if any, can change who is responsible.

    ``offers`` repeats what the owning module currently allows this viewer to
    attempt. It is never a grant: the shell re-reads the original object before
    showing a button and the module command authorizes, versions and records the
    change. ``condition`` always explains why an action may be missing.
    """

    condition: str
    operation: str | None = None
    object_id: str | None = None
    offers: tuple[str, ...] = ()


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
    review_case_id: str | None = None
    assignment: WorkAssignment | None = None

    def public_view(self, viewer_id: str | None = None) -> dict[str, object]:
        row = asdict(self)
        row.pop("tenant_id")
        if self.pool_customer_id is None:
            row.pop("pool_customer_id")
        if self.review_case_id is None:
            row.pop("review_case_id")
        if self.assignment is None:
            row.pop("assignment")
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


_REVIEW_LINK_STATES = {"accepted", "quarantined", "rejected"}


def _research_candidate_items(
    body: Mapping[str, object], reviews: Iterable[Mapping[str, object]] = (),
) -> Iterable[WorkItem]:
    # Neither a candidate reference alone nor a case for the same candidate
    # proves the current relationship. Require both directions and tenant.
    cases = {
        (case["tenant_id"], case["candidate_id"], case["id"]): case
        for case in reviews if all(_optional_text(case, key) for key in ("tenant_id", "candidate_id", "id"))
    }
    for row in _page_items(body):
        state = _text(row, "state")
        if state in {"superseded", "cancelled"}:
            continue
        tenant, candidate = _text(row, "tenant_id"), _text(row, "id")
        linked = _optional_text(row, "review_case_id")
        case = cases.get((tenant, candidate, linked)) if state in _REVIEW_LINK_STATES else None
        owner = review_id = None
        reason = {"rejected": "候選已拒絕", "quarantined": "候選已隔離"}.get(state, f"候選狀態：{state}")
        label = "覆核資訊未提供" if linked else "未提供承辦人"
        status = "waiting_person"
        step = "查看候選證據"
        if case:
            stage = _text(case, "state")
            reason += f"・覆核狀態：{stage}"
            if stage in {"signed", "rejected"}:
                status, label = "completed", "覆核已結束"
            elif stage in {"queued", "assigned", "under_review", "revision_requested", "ready_to_sign", "stale"}:
                review_id = linked
                owner = _optional_text(case, "assignee_id")
                label = owner or "待研究指派"
                actions = case.get("allowed_actions")
                if (owner and stage in {"assigned", "under_review", "revision_requested"}
                        and isinstance(actions, list) and "open_servant_conversation" in actions):
                    status, step = "in_progress", "開啟研究覆核"
                else:
                    step = "查看研究覆核狀態"
        # Rejection ends only M05. Keep a separately authorized, active M06 case.
        if state == "rejected" and not review_id:
            continue
        actions = row.get("allowed_actions")
        if (status == "waiting_person" and state in {"received", "validating", "accepted", "quarantined"}
                and isinstance(actions, list) and "reject_research_candidate" in actions):
            status, step = "ready_for_decision", "查看候選證據並決定是否拒絕"
        yield WorkItem(
            tenant_id=tenant, work_item_id=f"research:{candidate}",
            workspace="研究與決策", work_type="研究候選",
            title="確認研究候選與來源版本", source="Pantheon adapter",
            subject=f"候選：{candidate}", reason=reason, assignee=label, assigned_actor_id=owner,
            due_at=_optional_text(row, "due_at"), priority="high", status=status, next_step=step,
            open_path=f"/research/candidates/{candidate}", review_case_id=review_id,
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


TAKE_OVER, TRANSFER = "take_over", "transfer"


def _allows(row: Mapping[str, object], action: str) -> bool:
    actions = row.get("allowed_actions")
    return isinstance(actions, list) and action in actions


def _offers(**offered: bool) -> tuple[str, ...]:
    return tuple(name for name in (TAKE_OVER, TRANSFER) if offered.get(name))


def _service_case_assignment(row: Mapping[str, object], viewer: Principal) -> WorkAssignment:
    if not _allows(row, "assign_service_case"):
        return WorkAssignment("客服案件只能由客服主管指派，已關閉或已結案的專責案件不可指派")
    unassigned, case_id = not row.get("assignee_id"), _text(row, "id")
    investment = row.get("category") == "research_question" or row.get("service_origin") == "annual_review"
    if not investment and row.get("category") != "complaint":
        # M13 checks a handler's qualification only for specialist cases.
        no_transfer = "一般客服案件的指派命令不核驗接手人資格，未提供轉派"
        if not unassigned:
            return WorkAssignment("此案件已有承辦人，不可接手；" + no_transfer)
        if "service_agent" not in viewer.roles:
            return WorkAssignment("接手人須具客服人員職權；" + no_transfer)
        return WorkAssignment(no_transfer, "assign_service_case", case_id, (TAKE_OVER,))
    if row.get("handoff_queue") not in ({"analyst"} if investment else {"service_supervisor", "compliance"}):
        return WorkAssignment("專責案件須先在原案件交接至對應佇列，才可指派承辦人")
    if not investment:
        # M13 always leaves the viewer out of a complaint's eligible handlers, although
        # its command may accept them. The shell cannot confirm a viewer's own eligibility.
        return WorkAssignment(
            "投訴案件未提供接手，原案件的合資格名單不列入查看者本人，無法先核對本人資格；轉派對象須在名單內",
            "assign_service_case", case_id, (TRANSFER,),
        )
    # Only the original case carries M13's eligible handlers. The shell reads
    # that case, and shows a button only for a person on the list.
    return WorkAssignment(
        "接手人須在原案件的合資格名單內", "assign_service_case", case_id,
        _offers(take_over=unassigned, transfer=True),
    )


def _review_case_assignment(row: Mapping[str, object], viewer: Principal) -> WorkAssignment:
    no_transfer = "研究覆核的指派命令不核驗接手人資格，未提供轉派"
    if not _allows(row, "assign_review_case"):
        return WorkAssignment("研究覆核只能由研究主管指派；" + no_transfer)
    if row.get("assignee_id"):
        return WorkAssignment("此覆核已有承辦人，不可接手；" + no_transfer)
    if "analyst" not in viewer.roles:
        return WorkAssignment("接手人須具分析師職權；" + no_transfer)
    return WorkAssignment(no_transfer, "assign_review_case", _text(row, "id"), (TAKE_OVER,))


def _signing_assignment(row: Mapping[str, object], viewer: Principal) -> WorkAssignment:
    if not _allows(row, "assign"):
        return WorkAssignment("研究簽署只能由研究主管在待簽階段改派")
    eligible = row.get("eligible_assignees")
    staff = {person.get("staff_id") for person in eligible if isinstance(person, dict)} if isinstance(eligible, list) else set()
    if not staff:
        return WorkAssignment("目前沒有符合資格、訓練與利益衝突條件的接手人")
    return WorkAssignment(
        "接手人須在本版合資格名單內，並須附理由與證據", "change_people_work_item", _text(row, "report_version_id"),
        _offers(take_over=not row.get("assignee_id") and str(viewer.actor_id) in staff, transfer=True),
    )


_POOL_NO_TRANSFER = "公司名單沒有轉派命令，主管改派請至維護歸屬"
_POOL_NOT_CLAIMABLE = WorkAssignment("公司名單只有業務本人可認領，暫停聯絡的客戶不可認領；" + _POOL_NO_TRANSFER)


def _pool_assignment(entry: Mapping[str, object] | None) -> WorkAssignment:
    no_transfer = _POOL_NO_TRANSFER
    if entry is None:
        return WorkAssignment("公司名單查無此客戶的可認領項目；" + no_transfer)
    if entry.get("claimed_by"):
        return WorkAssignment("此客戶已有人認領，不可重複接手；" + no_transfer)
    if not _allows(entry, "claim_pool_customer"):
        return _POOL_NOT_CLAIMABLE
    return WorkAssignment(no_transfer, "claim_pool_customer", _text(entry, "id"), (TAKE_OVER,))


# Sources whose module publishes a responsibility command for the listed object.
_ASSIGNMENT_RULES: dict[str, tuple[str, str, Callable[[Mapping[str, object], Principal], WorkAssignment]]] = {
    "service_cases": ("support", "id", _service_case_assignment),
    "people-signing": ("people-signing", "report_version_id", _signing_assignment),
}

# Every other source, with the reason the shell cannot offer either action.
_UNSUPPORTED_ASSIGNMENTS = {
    "crm": "業務待辦沒有接手命令；排定下一步不核驗接手人資格，未提供轉派",
    "finance_reconciliation": "對帳差異只有處理結果命令，沒有接手或轉派命令",
    "aml": "AML 受限案件依專責授權處理，沒有接手或轉派命令",
    "research_candidates": "此候選沒有進行中的研究覆核可指派",
    "deliveries": "交付回執沒有個人承辦欄位，也沒有接手或轉派命令",
    "legendflow_registrations": "網站註冊收件沒有接手或轉派命令",
    "portfolio_matching": "適合度交接由匹配案件即時算出並交給對應角色，沒有個人承辦欄位，也沒有接手或轉派命令",
}
_FINISHED = WorkAssignment("工作已結束，不再接手或轉派")


def _assign(source: WorkItemSource, viewer: Principal) -> ProjectRows:
    """Add the assignment view to a source's own projection."""

    def project(page: Mapping[str, object]) -> Iterable[WorkItem]:
        items = source.project(page)
        rule = _ASSIGNMENT_RULES.get(source.name)
        if rule is None:
            missing = WorkAssignment(_UNSUPPORTED_ASSIGNMENTS.get(source.name, "此工作來源沒有提供接手或轉派命令"))
            for item in items:
                yield replace(item, assignment=_FINISHED if item.status == "completed" else missing)
            return
        prefix, key, decide = rule
        rows = {f"{prefix}:{_text(row, key)}": row for row in _page_items(page)}
        for item in items:
            yield replace(item, assignment=_FINISHED if item.status == "completed"
                          else decide(rows[item.work_item_id], viewer))

    return project


def _with_review_assignments(
    items: Iterable[WorkItem], reviews: Iterable[Mapping[str, object]], viewer: Principal,
) -> list[WorkItem]:
    cases = {case.get("id"): case for case in reviews if case.get("tenant_id") == str(viewer.tenant_id)}
    missing = WorkAssignment(_UNSUPPORTED_ASSIGNMENTS["research_candidates"])
    return [replace(item, assignment=_FINISHED if item.status == "completed"
                    else _review_case_assignment(cases[item.review_case_id], viewer)
                    if item.review_case_id in cases else missing) for item in items]


def _with_pool_claims(
    items: Iterable[WorkItem], customers: Mapping[str, str], entries: Iterable[Mapping[str, object]] | None, tenant_id: str,
) -> list[WorkItem]:
    """Show M11's current holder, including before M10 has consumed the claim event."""

    current: dict[object, Mapping[str, object]] = {}
    for entry in sorted(entries or (), key=lambda row: _text(row, "entered_at", "")):
        if entry.get("tenant_id") == tenant_id:
            current[entry.get("customer_id")] = entry
    result = []
    for item in items:
        if item.work_item_id in customers:
            entry = current.get(customers[item.work_item_id])
            holder = _optional_text(entry, "claimed_by") if entry else None
            if holder:
                item = replace(item, assignee=holder, assigned_actor_id=holder)
            if item.status != "completed":
                item = replace(item, assignment=_pool_assignment(entry) if entries is not None
                               else WorkAssignment("公司名單暫時無法核對，請更新清單後再接手"))
        result.append(item)
    return result


DEFAULT_SOURCES = {
    "M10": WorkItemSource("crm", "/api/v1/crm/worklists", _crm_items),
    "M13": WorkItemSource("service_cases", "/api/v1/service-cases", _service_case_items),
    "M14": WorkItemSource("finance_reconciliation", "/api/v1/finance/reconciliation-items", _finance_reconciliation_items),
    "M04": WorkItemSource("aml", "/api/v1/aml/cases", _aml_items),
    "M05": WorkItemSource("research_candidates", "/api/v1/research-candidates", _research_candidate_items),
    "M09": WorkItemSource("deliveries", "/api/v1/deliveries", _delivery_items),
}

_MAX_SOURCE_PAGES = 40


_Row = TypeVar("_Row")


async def _read_source_pages(
    client: httpx.AsyncClient, endpoint: str, headers: dict[str, str],
    project: Callable[[Mapping[str, object]], Iterable[_Row]], *, optional: bool = False,
) -> list[_Row]:
    params: dict[str, str] = {}
    items: list[_Row] = []
    seen_cursors: set[str] = set()
    for page_number in range(_MAX_SOURCE_PAGES):
        response = await client.get(endpoint, headers=headers, params=params or None)
        # Source-owned ACLs decide eligibility. A revoked permission during a
        # multi-page scan makes the whole source unavailable to this request.
        if response.status_code == 403 or (optional and response.status_code == 404):
            return []
        if not response.is_success:
            raise PlatformError(503, "WORK_ITEM_SOURCE_UNAVAILABLE", "有工作清單來源暫時無法取得，請重新載入。", retryable=True)
        try:
            page = response.json()
            if not isinstance(page, dict):
                raise ValueError("source response was not an object")
            items.extend(project(page))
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


async def _read_pool_claims(
    client: httpx.AsyncClient, headers: dict[str, str], items: list[WorkItem], principal: Principal,
) -> list[WorkItem]:
    customers = {item.work_item_id: item.subject.removeprefix("客戶：") for item in items if item.work_type == "company_pool"}
    if not customers:
        return items
    if principal.roles.isdisjoint({"sales", "sales_supervisor"}):
        # M11 is closed to this viewer, so only the claim rule can be stated.
        return [replace(item, assignment=_POOL_NOT_CLAIMABLE)
                if item.work_item_id in customers and item.status != "completed" else item for item in items]
    try:
        entries = await _read_source_pages(client, "/api/v1/ownership/company-pool", headers, _page_items, optional=True)
    except PlatformError:
        # The claim is an extra. M11 being unavailable must not hide M10's work.
        entries = None
    return _with_pool_claims(items, customers, entries, str(principal.tenant_id))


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
            if source is DEFAULT_SOURCES["M05"]:
                candidates = await _read_source_pages(client, source.endpoint, headers, _page_items)
                reviews = []
                if any(row.get("tenant_id") == tenant_id and row.get("state") in _REVIEW_LINK_STATES
                       and _optional_text(row, "review_case_id") for row in candidates):
                    reviews = await _read_source_pages(client, "/api/v1/review-cases", headers, _page_items, optional=True)
                projected = _with_review_assignments(
                    _research_candidate_items({"items": candidates}, reviews), reviews, principal)
            else:
                projected = await _read_source_pages(client, source.endpoint, headers, _assign(source, principal))
                if source is DEFAULT_SOURCES["M10"]:
                    projected = await _read_pool_claims(client, headers, projected, principal)
            for item in projected:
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
