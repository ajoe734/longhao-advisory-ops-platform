"""Shared, role-filtered work-item projection for the admin home.

This is intentionally a read model.  It does not take ownership of module
commands; module workspaces can provide an ``open_path`` and later replace a
synthetic item with their own projection without changing the shell contract.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass

from longhao_platform.types import PlatformError, Principal


STAFF_ROLES = frozenset({
    "platform_admin", "internal_auditor", "cms_operator", "cms_supervisor",
    "contract_operator", "contract_supervisor", "company_acceptor", "kyc_reviewer",
    "suitability_reviewer", "suitability_authorizer", "aml_officer", "aml_supervisor",
    "analyst", "analyst_reviewer", "analyst_signer", "research_supervisor",
    "compliance_reviewer", "compliance_supervisor", "delivery_operator", "delivery_supervisor",
    "sales", "sales_supervisor", "marketing", "hr_operator", "commission_operator",
    "commission_approver", "payroll_operator", "finance_operator", "finance_checker",
    "service_agent", "service_supervisor",
})


@dataclass(frozen=True, slots=True)
class WorkItem:
    """The minimum common task information required by UX v4 UI-01."""

    work_item_id: str
    workspace: str
    work_type: str
    title: str
    source: str
    subject: str
    reason: str
    assignee: str
    due_at: str
    priority: str
    status: str
    next_step: str
    open_path: str
    allowed_roles: frozenset[str]
    correlation_reference: str | None = None
    safe_recovery: str | None = None

    def public_view(self) -> dict[str, object]:
        row = asdict(self)
        row.pop("allowed_roles")
        return row


# Synthetic records demonstrate all shared list states while keeping each
# module's command handler as the authority for any state transition.
WORK_ITEMS: tuple[WorkItem, ...] = (
    WorkItem("wrk-profile-001", "客戶與申辦", "資料核對", "確認合成客戶甲的投資屬性", "LegendFlow 註冊事件", "客戶：合成客戶甲", "問卷版本與附件完整性待授權審查", "KYC 審查員", "2026-12-15T10:00:00+08:00", "high", "ready_for_decision", "開啟客戶工作台並核對資料", "/customers", frozenset({"cms_operator", "kyc_reviewer", "suitability_reviewer"})),
    WorkItem("wrk-portfolio-001", "投資組合與訂閱", "來源核對", "確認模型 Portfolio 的來源快照", "Pantheon adapter", "Portfolio：合成策略 Alpha", "風險資料時點需由產品／研究確認", "研究主管", "2026-12-16T14:00:00+08:00", "normal", "in_progress", "開啟公司 Pool 與來源記錄", "/ownership/pool", frozenset({"research_supervisor", "analyst", "compliance_reviewer"})),
    WorkItem("wrk-research-001", "研究與決策", "研究覆核", "Decision Event 等待研究關聯", "Pantheon Decision Event", "事件：DE-SYNTH-001", "尚未確認可重用的正式研究版本", "分析師甲", "2026-12-14T16:00:00+08:00", "high", "ready_for_decision", "開啟研究候選佇列", "/research/candidates", frozenset({"analyst", "analyst_reviewer", "research_supervisor"})),
    WorkItem("wrk-delivery-001", "發布與交付", "外部結果查詢", "交付回執尚未確認", "LegendFlow delivery receipt", "交付：DLV-SYNTH-001", "provider 逾時，結果未知；不可直接重送", "交付作業員", "2026-12-13T12:00:00+08:00", "urgent", "unknown_external_result", "查詢原交付，確認後再決定是否安全重試", "/deliveries", frozenset({"delivery_operator", "delivery_supervisor"}), "corr-delivery-synth-001", "查詢原交付"),
    WorkItem("wrk-sales-001", "業務機會與績效", "客戶聯繫", "記錄續約機會的下一步", "S05 續約規則", "客戶：合成客戶乙", "客戶同意聯繫且進入續約窗口", "業務甲", "2026-12-18T09:30:00+08:00", "normal", "in_progress", "開啟 CRM 工作清單並記錄聯繫結果", "/crm/worklists", frozenset({"sales", "sales_supervisor"})),
    WorkItem("wrk-service-001", "服務與客服", "案件分流", "確認客戶專業問題的交接", "客服對話", "案件：SC-SYNTH-001", "需轉由合資格顧問處理，保留同一案件脈絡", "客服人員甲", "2026-12-14T11:00:00+08:00", "high", "waiting_person", "開啟客服案件並交接", "/support", frozenset({"service_agent", "service_supervisor"})),
    WorkItem("wrk-finance-001", "財會與獎金", "對帳差異", "確認合成收款的銀行對帳差異", "PSP 回執", "交易：PAY-SYNTH-001", "收款與銀行入帳尚未配對", "財務作業員（maker）", "2026-12-17T15:00:00+08:00", "normal", "blocked", "開啟財務對帳並建立差異處理", "/finance/reconciliation", frozenset({"finance_operator", "finance_checker"})),
    WorkItem("wrk-aml-001", "法遵與AML", "受限例外", "處理受限檢核例外", "AML adapter", "受限案件：AML-SYNTH-001", "命中資料需由授權專責人員檢視", "AML 專員甲", "2026-12-13T17:00:00+08:00", "urgent", "ready_for_decision", "開啟 AML 受限工作區", "/aml/cases", frozenset({"aml_officer", "aml_supervisor"})),
    WorkItem("wrk-audit-001", "稽核", "獨立複查", "複查改善證據", "內部稽核計畫", "發現：AUD-SYNTH-001", "被查單位已提交改善，等待獨立複查", "內部稽核", "2026-12-20T10:00:00+08:00", "normal", "waiting_person", "開啟稽核證據索引", "/audit/evidence", frozenset({"internal_auditor"})),
    WorkItem("wrk-people-001", "人員與權限", "資格複核", "確認人員資格即將到期", "人員資格排程", "人員：合成從業人員", "資格到期前須完成複核；未完成時限制敏感操作", "人資作業員", "2026-12-19T13:00:00+08:00", "high", "in_progress", "開啟存取管理並檢視資格", "/admin/access", frozenset({"hr_operator", "platform_admin"})),
    WorkItem("wrk-operations-001", "系統與資安", "安全恢復", "確認 provider 工作結果", "作業監控", "作業：JOB-SYNTH-001", "外部 provider 回應未知，需查原請求並保留稽核線索", "平台管理員", "2026-12-13T08:30:00+08:00", "urgent", "unknown_external_result", "開啟作業與事件並查詢原請求", "/operations/jobs", frozenset({"platform_admin"}), "corr-job-synth-001", "查詢原請求"),
    WorkItem("wrk-kpi-001", "經營分析", "資料完整性", "確認來源別 KPI 的分母完整性", "CRM 規則版本", "Cohort：S05／vTBD", "尚未核定門檻以 TBD 顯示，須先確認完整性再比較", "業務主管", "2026-12-21T09:00:00+08:00", "low", "in_progress", "開啟漏斗分析並下鑽來源資料", "/crm/funnel", frozenset({"sales_supervisor", "finance_checker", "internal_auditor"})),
)


def list_work_items(principal: Principal) -> dict[str, object]:
    """Return only staff work that the authenticated actor may view.

    Customer and service identities never receive an empty staff list as an
    authorization disguise: they receive a normal 403 boundary instead.
    """

    if principal.actor_type != "human" or principal.roles.isdisjoint(STAFF_ROLES):
        raise PlatformError(403, "WORKSPACE_ACCESS_DENIED", "此身分沒有內部工作台存取權。")
    privileged = "platform_admin" in principal.roles
    items = [
        item.public_view() for item in WORK_ITEMS
        if privileged or not principal.roles.isdisjoint(item.allowed_roles)
    ]
    body: dict[str, object] = {"items": items}
    if not principal.roles.isdisjoint({"platform_admin", "internal_auditor", "sales_supervisor", "finance_checker"}):
        body["team_summary"] = {
            "generated_at": "2026-12-12T09:00:00+08:00",
            "scope": "合成資料／僅供開發驗收",
            "open_count": len(items),
            "unknown_external_count": sum(item["status"] == "unknown_external_result" for item in items),
        }
    return body
