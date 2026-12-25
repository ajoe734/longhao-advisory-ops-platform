"""M01 projection for the shared staff workbench. No independent task store."""
from collections.abc import Callable, Iterable, Mapping
from typing import Any
from urllib.parse import urlencode

from fastapi import APIRouter, Request

from longhao_platform.types import PlatformError
from longhao_platform.work_items import WorkItem, WorkItemSource

from .domain import ActorContext
from .http import M01Controller

_PATH = "/legendflow/registration-work-items"
_PAGE_LIMIT = 40  # Same scan bound as the shell.
_STATES = {
    "unsubmitted": ("等待網站提交", "waiting_person", "查看網站提交狀態"),
    "sync_failed": ("網站同步失敗", "blocked", "查來源證據與同步狀態"),
    "attachment_unreadable": ("文件不可讀", "blocked", "查來源證據與文件版本"),
    "data_inconsistent": ("資料不一致", "waiting_person", "核對原件與差異"),
    "validated": ("已自動檢核，仍須人工核對", "waiting_person", "查看收件原件"),
}


def _project(page: Mapping[str, Any]) -> Iterable[WorkItem]:
    for row in page["items"]:
        registration, customer, version = row["id"], row["customer_id"], row["version"]
        reason, status, step = _STATES[row["state"]]
        if row["has_source_conflict"]:
            reason, status, step = "來源同版內容衝突", "blocked", "查衝突原件並等待來源釐清"
        elif row["has_open_investigation"]:
            reason, status, step = reason + "・已轉同步調查", "blocked", "查調查結果與原檔重新驗證"
        elif row["review_state"] == "checked" and not row.get("has_open_correction"):
            if not row["identity_review_pending"]:
                continue  # Concluded by a person. The queue still lists it as completed.
            reason, step = "資料已核對", "查身分覆核案件"
        elif row["review_state"] == "recheck_required":
            reason, step = reason + "・須重新核對", "與前次核對內容比較後重新核對"
        elif row["review_state"] == "doubt_unresolved":
            reason, step = reason + "・申辦已取消但疑點未釐清", "寫明依據重新核對，或提出更正要求"
        elif row["review_state"] == "not_accepted":
            reason, step = reason + "・本版不接受", "依不接受項目提出更正"
        if row.get("has_open_correction"):
            reason += "・已有未結更正要求"
            step = "查原更正要求與通知回執"
        if row["identity_review_pending"]:
            reason += "・身分待釐清"
        query = urlencode({"registration": registration, "version": version})
        yield WorkItem(
            tenant_id=page["tenant_id"], work_item_id=f"registration:{registration}",
            workspace="客戶與申辦", work_type="資料核對", title=f"網站註冊收件・第 {version} 版",
            source="LegendFlow", subject=f"客戶 {customer}・收件 {registration}",
            reason=reason, assignee="未提供", due_at=None, priority="normal", status=status,
            next_step=step, open_path=f"/customers/{customer}?{query}",
        )


REGISTRATION_SOURCE = WorkItemSource("legendflow_registrations", "/api/v1" + _PATH, _project)


def mount_work_items(router: APIRouter, controller: M01Controller, resolve: Callable[[Request], ActorContext]) -> None:
    # The shell appends as_of to continuations. Only the signed cursor is valid
    # for M01. Give the shell one bounded snapshot, never a mix of two scans.
    @router.get(_PATH, include_in_schema=False)
    async def registration_work_items(request: Request):
        if request.query_params:
            raise PlatformError(422, "UNSUPPORTED_WORK_ITEM_QUERY")
        viewer = resolve(request)
        headers = {"x-correlation-id": request.state.correlation_id}
        for attempt in range(2):
            items = []
            seen = set()
            query = {"limit": "200"}
            for page in range(_PAGE_LIMIT):
                if (attempt or page) and resolve(request) != viewer:
                    raise PlatformError(403, "REGISTRATION_ACCESS_CHANGED")
                result = controller.handle("list_legendflow_registrations", viewer, query=query, headers=headers)
                if result.status == 409 and result.body["code"] == "registration_list_changed" and not attempt:
                    break
                if result.status != 200:
                    raise PlatformError(result.status, result.body["code"], retryable=result.body["retryable"])
                body = result.body
                if not page:
                    snapshot = body["as_of"]
                if not snapshot or body["as_of"] != snapshot:
                    raise PlatformError(503, "REGISTRATION_SNAPSHOT_CHANGED", retryable=True)
                for row in body["items"]:
                    items.append({key: row[key] for key in (
                        "id", "customer_id", "version", "state", "has_open_correction", "review_state",
                        "has_source_conflict", "has_open_investigation", "identity_review_pending",
                    ) if key in row})
                cursor = body["next_cursor"]
                if cursor is None:
                    return {"tenant_id": viewer.tenant_id, "items": items, "as_of": snapshot}
                if not cursor or cursor in seen:
                    raise PlatformError(503, "REGISTRATION_CURSOR_INVALID", retryable=True)
                seen.add(cursor)
                query["cursor"] = cursor
            else:
                raise PlatformError(503, "REGISTRATION_SCAN_LIMIT")
