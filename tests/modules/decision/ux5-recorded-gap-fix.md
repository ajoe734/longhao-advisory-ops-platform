# UX5-DECISION-DEV-11　已記錄子流程缺口修正（G6 缺證識別）

接回母卡 `UX5-DECISION`（[UX5-DECISION 工作包](../../../project/ux-v5-workpackets/UX5-DECISION.md)），接回位置為第 4 節 **UC-05-C 步驟 1（來源缺證、過期或撤銷）**／W04。母卡 `UX5-DECISION` 的狀態、候選、相依（`UX5-FOUNDATION`）與正式外部驗收均保留不變。

本報告只使用合成測資；未修改 `research` 模組、`apps/admin`、共用契約產生檔、`api/openapi.yaml`、`registry.json` 或 `.github/workflows/ci.yml`。

## 基底與前置確認

- 分支：`antigravity2/ux5-decision-dev-11`
- 基底 SHA（`origin/dev`）：`4c109891752d83eaeb8863582cbfb30fe0306e1a`
- 含 DEV-10 確認：`git merge-base --is-ancestor c3cb2dff8b680fa9101b3ccb78324819f8a9c9e2 HEAD` → `ANCESTOR_OK`
- `c3cb2dff` 之後的提交檢查：`4c109891` 僅包含 `#510`（`UX5-RESEARCH-DEV-16`，涉及 `apps/admin/src/features/report_signature/**`、`apps/admin/src/screens/research.tsx` 及簽署畫面測試），未觸及 `apps/api/src/modules/decision` 或 `apps/api/src/modules/pantheon_intake`。
- 因此無任何後續交付修掉 DEV-10 的 G1 至 G11。

## G1 至 G11 在最新主線 `4c109891` 的重現結果與選題理由

全數執行方式：自 [ux5-subflow-behavior.md](ux5-subflow-behavior.md) 末段取出 `test_g1`～`test_g11`，於本機 `.venv` Python 3.12.3 執行：

```bash
PY=/home/hsinping_hung_cctech_support_com/workspace/longhao-advisory-ops-platform/.venv/bin/python
awk '/^```python$/{p=1;next}/^```$/{p=0}p' tests/modules/decision/ux5-subflow-behavior.md > /tmp/ux5_decision_gaps_dev11.py
PYTHONPATH=.:apps/api/src PYTHONDONTWRITEBYTECODE=1 "$PY" -m pytest -q --tb=short -p no:cacheprovider --rootdir=. /tmp/ux5_decision_gaps_dev11.py
```

結果：**退出碼 1，`11 failed, 2 warnings in 170.84s (0:02:50)`**，G1 至 G11 全部仍可重現。

依派工優先序：**UC-05-B 相同編號內容衝突 → UC-05-C 來源過期或撤銷／缺證 → UC-05-A 收件責任 → 其他（UC-05-D）**，逐項核對可否在核准範圍（`decision/{http,intake,repository,service,source_authority}.py`、`pantheon_intake/{http,repository,service}.py`）內完整修正且不破壞契約與 DEV-10 既有通過斷言：

| 編號 | 子流程 / 優先序 | `4c109891` 重現結果 | 實際失敗輸出摘要 | 處置 | 不能選用／選用理由 |
| --- | --- | --- | --- | --- | --- |
| G3 | UC-05-B / 1 | 仍可重現（FAIL） | `AssertionError: ['retain_original']` / `assert (1, 1) == (2, 2)` | 略過 | 需在封閉的 `api/openapi.yaml` 新增 `DecisionActionCode`、`DecisionTimelineEntry.action` 及 `DecisionCase` 版本保留欄位（`additionalProperties: false`），違反規則 4（不得改共用契約）。 |
| G4 | UC-05-B / 1 | 仍可重現（FAIL） | `422 DECISION_SCHEMA_INVALID`（`action`） | 略過 | 需在 `api/openapi.yaml` 新增 `query_source` 操作列舉值與時間軸列舉值，且維運角色對應尚未核定，違反規則 4。 |
| G11 | UC-05-B / 1 | 仍可重現（FAIL） | `repeated["received_at"] == accepted["received_at"]` 且案件快照不變 | 略過 | `DecisionIntakeReceipt` 與 `DecisionCase` 為封閉 schema（`additionalProperties: false`），`postgres_repository.py` 不在 `write_scopes`，且既有通過測試（`qa/test_ux_v4_decision.py`、`test_ux5_source_recovery.py`、`test_ux5_subflow_behavior.py` 的 `a_e01`/`b_n01`/`c_n01`）嚴格斷言 `repeated.json() == {**accepted.json(), "status": "duplicate"}` 與案件不變；改動會違反規則 4 與驗收第 6 項。 |
| G1 | UC-05-C / 2 | 仍可重現（FAIL） | `delivered=[('suppressed', None)]`, `case['state']='handed_off'`, `published=[('published', 1)]` | 略過 | 模型決策交接後的簽署與發布經由 `apps/api/src/modules/research/http.py`（`SyntheticDecisionReadPort.get_case_for_review`）與 `apps/api/src/modules/publication/audience.py`（`resolve_signed_audience`），兩者均未對模型決策呼叫 `decision/intake.py`；規則 4 禁止修改 `research` 模組，且 `publication` 不在 `write_scopes`。 |
| G2 | UC-05-C / 2 | 仍可重現（FAIL） | `assert publication.id in closed.text` 失敗 | 略過 | 需在封閉的 `api/openapi.yaml` `DecisionCase` 新增受影響發布件／受眾欄位、修改 `decision/research.py` 與 `decision/composition.py`（均不在 `write_scopes`）及 `apps/admin`，違反規則 4。 |
| G7 | UC-05-C / 2 | 仍可重現（FAIL） | `vague=200`, `precise=422 DECISION_SCHEMA_INVALID` | 略過 | 需在封閉的 `api/openapi.yaml` `DecisionInboxAction` 新增 `items`／`due_at`、改動 `apps/admin`，且期限規則待核定，違反規則 4。 |
| **G6** | **UC-05-C / 2** | **仍可重現（FAIL）** | `AssertionError: ('證據重複、不存在、雜湊不符或超出 Portfolio 範圍。', 1, 'received')` | **選定修正** | 可在 `apps/api/src/modules/decision/intake.py`（`DecisionIntake.verify_evidence`）與 `apps/api/src/modules/decision/service.py`（`DecisionInbox.act` 傳入 `decision_case_id`）內完整修正，不需改動 `api/openapi.yaml`、`research`、`publication`、`apps/admin`、`registry.json` 或 `ci.yml`，並保持與 DEV-10 既有通過案例完全相容。 |
| G5 | UC-05-A / 3 | 仍可重現（FAIL） | `AssertionError: no audit, no quarantine` | 略過 | `DECISION_SOURCE_SCOPE` 不在 `api/openapi.yaml` 的 `DecisionSourceQuarantine.reason_code` 列舉內；且新增稽核紀錄會破壞 DEV-10 已通過的 `test_a_e01_a_refused_source_creates_no_work_and_the_same_event_returns_once`（`model_*` 斷言 `isolated = {}`）。 |
| G10 | UC-05-A / 3 | 仍可重現（FAIL） | `{'owner_actor_id', 'due_at'}` 缺漏 | 略過 | 需在封閉的 `api/openapi.yaml` `DecisionCaseSummary` 新增欄位，且自動分派與 SLA 期限規則待核定，違反規則 4。 |
| G8 | UC-05-D / 4 | 仍可重現（FAIL） | 缺 `{'assumptions', 'direction', 'risks', 'valid_until'}` | 略過 | 需改動封閉的 `api/openapi.yaml` `DecisionFormalResearch` 與 `apps/api/src/modules/decision/research.py`（不在 `write_scopes`）。 |
| G9 | UC-05-D / 4 | 仍可重現（FAIL） | `formal_research=[]` 且拒絕訊息通用 | 略過 | 需改動封閉的 `api/openapi.yaml`、`apps/api/src/modules/decision/research.py`（不在 `write_scopes`）及 `apps/admin`。 |

## 選定缺口：G6 的契約邊界說明

- `UC-05-C 步驟 1` 規格要求：「顯示缺少哪份資料、來源時間及引用決策」。
- `api/openapi.yaml` 中 `DecisionSourceBlock.reason_code` 未包含 `DECISION_EVIDENCE_INVALID`，且 DEV-10 已通過的 `test_c_n01_the_source_supplements_and_the_same_case_reaches_research` 明確斷言缺證時 `take` 以 `refuse(..., "take", 422, "DECISION_EVIDENCE_INVALID")` 拒絕（零寫入、`source_block` 維持為 `None`）。
- 因此本修正保留 `422 DECISION_EVIDENCE_INVALID` 與零寫入語意（不擅自修改封閉的 OpenAPI schema 或破壞 `c_n01`），在單一權威入口 `DecisionIntake.verify_evidence` 產生具體錯誤明細（指出缺少／重複／無效的 `asset_id` 清單、來源時間 `data_at`／`decided_at`，以及引用決策 `decision_case_id`、`event_id`、`event_version`、`portfolio_ref`），並由 `DecisionInbox.act` 傳入 `decision_case_id=case.id`。若未來須把缺證持久化為案件上的 `source_block` 狀態，應另開含 `api/openapi.yaml` 與 `apps/admin` 範圍的契約變更卡協調。

## 修正前最小重現（正式 HTTP 入口）

命令：

```bash
PY=/home/hsinping_hung_cctech_support_com/workspace/longhao-advisory-ops-platform/.venv/bin/python
awk '/^```python$/{p=1;next}/^```$/{p=0}p' tests/modules/decision/ux5-subflow-behavior.md > /tmp/ux5_decision_gaps_dev11.py
PYTHONPATH=.:apps/api/src PYTHONDONTWRITEBYTECODE=1 "$PY" -m pytest -q --tb=short -p no:cacheprovider --rootdir=. /tmp/ux5_decision_gaps_dev11.py -k test_g6
```

退出碼：`1`

輸出：

```text
F                                                                        [100%]
=================================== FAILURES ===================================
_______________ test_g6_the_case_shows_which_evidence_is_missing _______________
/tmp/ux5_decision_gaps_dev11.py:88: in test_g6_the_case_shows_which_evidence_is_missing
    assert asset_id in refused.text or after["source_block"], (refused.json()["detail"], after["version"], after["state"])
E   AssertionError: ('證據重複、不存在、雜湊不符或超出 Portfolio 範圍。', 1, 'received')
E   assert ('8f7125fc-bc7b-5f2c-a8d8-f4e891a4c462' in '{"type":"https://example.invalid/problems/decision_evidence_invalid","title":"DECISION_EVIDENCE_INVALID","status":422...","detail":"證據重複、不存在、雜湊不符或超出 Portfolio 範圍。","correlation_id":"80ee8926-eeb1-46d9-9941-7bc04708a515","retryable":false}' or None)
E    +  where '{"type":"https://example.invalid/problems/decision_evidence_invalid","title":"DECISION_EVIDENCE_INVALID","status":422...","detail":"證據重複、不存在、雜湊不符或超出 Portfolio 範圍。","correlation_id":"80ee8926-eeb1-46d9-9941-7bc04708a515","retryable":false}' = <Response [422 Unprocessable Entity]>.text
1 failed, 10 deselected, 2 warnings in 32.16s
```

## 修正計畫與驗證狀態

- 待執行：修正 `apps/api/src/modules/decision/intake.py` 與 `apps/api/src/modules/decision/service.py`，刪除舊的通用錯誤字串，確認無殘留引用。
- 待執行：新增 `tests/modules/decision/test_ux5_recorded_gap_fix.py` 覆蓋正向恢復、多證據精準列舉、交接前缺證、收件重複／雜湊不符、越權／過期版本拒絕（零洩漏且零寫入）、命令重送冪等不重複建資料、暫時性查詢失敗保持 503，以及會員 `authorize_research` 缺證識別。
- 待執行：分段執行 `test_g6` 重現確認、`covers_all_storage`、`tests/modules/decision` 全套、`tests/modules/pantheon_intake` 全套與 `qa/test_ux_v4_decision.py`。
