# UC-06-C｜分析師不採用時同步停止決策案（M05 介面提案）

接回 UX5-RESEARCH W06、UC-06-C 步驟 5。此檔是提案。`apps/api/src/modules/decision/service.py` 不在 UX5-RESEARCH 的 `write_scopes`，本卡沒有修改該檔。

## 目前行為

- `DecisionInbox._actions` 規定案件交給研究後（`handed_off`），只有研究主管可以執行 `decline`。
- 研究主管在研究頁不採用時，研究案與決策案同時結束。
- 分析師在研究頁不採用時，研究案立即結束，M07 拒絕再建立版本、覆核、凍結或簽署，也不會發布。決策案仍是 `handed_off`，研究頁顯示「關聯決策待研究主管結案」並連到原決策。

設計要求分析師不採用後決策案同步停止，所以分析師路徑只滿足一半。

## 提案

在 `DecisionInbox` 新增一個方法，由研究案的正式結案觸發。HTTP 動作、角色矩陣與既有 `decline` 規則不變。

```python
def close_from_research(self, tenant: str, review_case_id: str, actor: str, reason: str, correlation_id: str) -> bool:
    """End the decision whose research its assigned analyst did not adopt. False when it had already ended."""
    def transaction(store: DecisionStore) -> bool:
        case = next((row for row in store.cases.values()
                     if row.source.tenant_id == tenant and row.review_case_id == review_case_id), None)
        if case is None or case.assigned_analyst_id != actor:
            raise PlatformError(404, "DECISION_CASE_NOT_FOUND", "找不到決策案件。")
        if case.terminal:
            return False
        now = self._clock()
        for entry in case.conflicts.values():
            if entry["resolved_at"] is None:
                self._settle(entry, "declined", reason, actor, now)
        for request in case.evidence_requests:
            request["resolved_at"] = request["resolved_at"] or wire_time(now)
        case.state = STAGES["decline"]
        case.version += 1
        case.updated_at = now
        self._record_change(store, case, "decline", actor, "analyst", None, reason, now, correlation_id)
        return True

    return self.repository.atomic(transaction)
```

- **唯一呼叫端**：`ResearchWorkbench._stop_decision`。分析師身分與指派已由研究案核對，本方法再核一次 `assigned_analyst_id`。
- **順序與重試**：先結束研究案，再停決策。第二步失敗時，研究頁顯示決策待結案，由研究主管在原決策結案。方法遇到已結案的決策回傳 `False`，不重複記錄。
- **事件**：沿用 `decision.case_changed` 的 `decline` 與 `analyst` 角色，事件 schema 不變。
- **待 M05 確認**：會員案件的 `assigned_analyst_id` 與研究案 `assignee_id` 在改派後是否同步。不同步時應改以研究案目前的承辦人核對。

## 接受後的驗收

1. 分析師在研究頁不採用一次，決策案為 `declined`，時間軸只有一筆 `decline`，研究案為 `rejected`。
2. 同一冪等鍵重送，兩案版本不變。
3. 非承辦分析師得到 404，兩案不變。
