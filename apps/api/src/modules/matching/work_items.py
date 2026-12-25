"""UC-03 handoffs in the shared staff workbench. The matching case stays the only record."""
from collections.abc import Iterable, Mapping
from typing import Any

from longhao_platform.work_items import WorkItem, WorkItemSource

PATH = "/portfolio-matching/work-items"
_HANDLINGS = {"continue": "續行原服務", "restrict_new_advice": "限縮新建議", "contract_adjustment": "建議契約調整"}


def _correction(row: Mapping[str, Any]) -> dict[str, Any]:
    customer = row["customer_id"]
    if not row["verified"]:
        step = "先到本戶收件確認是否已有更正要求"
    elif row["other_requests"]:
        # M01 accepts one correction per receipt, so asking again there would be refused.
        step = "本戶已有其他更正要求，請先查原要求，再選可更正的收件"
    else:
        step = "到本戶收件對「問卷版本」提出更正要求"
    return {
        "work_item_id": f"matching-correction:{customer}", "work_type": "適合度更正", "title": "請客戶在網站更正投資屬性",
        "subject": f"客戶 {customer}", "reason": f"第 {row['evaluation_version']} 次評估・{row['reason']}",
        "assignee": "客戶作業員", "next_step": step, "open_path": f"/customers/{customer}?registrations",
    }


def _reply(row: Mapping[str, Any]) -> dict[str, Any]:
    customer = row["customer_id"]
    return {
        "work_item_id": f"matching-reply:{customer}", "work_type": "適合度重評", "title": "客戶已在網站回覆更正",
        "subject": f"客戶 {customer}", "reason": f"第 {row['evaluation_version']} 次評估尚未使用新答案",
        "assignee": "適合度授權人員", "next_step": "核對新版答案並建立適合度評估，系統會自動重評",
        # A customer without any assessment has no assessment page yet.
        "open_path": f"/suitability/assessments/{row['assessment_ref']}" if row["assessment_ref"]
        else f"/customers/{customer}?registrations",
    }


def _service_handling(row: Mapping[str, Any]) -> dict[str, Any]:
    contract, basis = row["contract_id"], f"第 {row['evaluation_version']} 次評估"
    return {
        "work_item_id": f"matching-handling:{contract}", "work_type": "既有服務處理建議",
        "title": f"契約處理建議・{_HANDLINGS[row['handling']]}",
        "subject": f"客戶 {row['customer_id']}・契約 {contract}",
        "reason": f"{basis}{'（已有較新評估）' if row['superseded'] else ''}・{row['reason']}",
        "assignee": "契約作業員", "next_step": "依契約條件核定是否處理，建議本身不改契約",
        "open_path": f"/contracts/{contract}",
    }


_KINDS = {"correction": _correction, "reply": _reply, "service_handling": _service_handling}


def _project(page: Mapping[str, Any]) -> Iterable[WorkItem]:
    for row in page["items"]:
        yield WorkItem(
            tenant_id=page["tenant_id"], workspace="客戶與申辦", source="適合度釐清", due_at=None, priority="normal",
            status="waiting_person", **_KINDS[row["kind"]](row),
        )


MATCHING_SOURCE = WorkItemSource("portfolio_matching", "/api/v1" + PATH, _project)
