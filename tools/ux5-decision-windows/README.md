# UX5 Decision 代管 Windows Edge 逐項收證（S05.1 與 S05.2）

任務 `UX5-DECISION-DEV-12`，成果接回原卡 `UX5-DECISION`。**完成本卡不代表原卡 `UX5-DECISION` 驗收通過**；合併後由 `UX5-DECISION` 負責人 Claude 核對收據是否對應固定受測版本 `5c92bb0dbfc2e2fd26f251af58ea3d458e212257`，再決定可登錄的驗收項目。

## 版本與安全邊界

| 項目 | 值 |
| --- | --- |
| 固定受測產品版本 (`PRODUCT_SHA`) | `5c92bb0dbfc2e2fd26f251af58ea3d458e212257` |
| 工具版本 (`TOOL_SHA`) | 本卡 PR head（與產品版本分開 checkout、分別核對完整 SHA 並寫入收據） |
| 收據格式 | `UX5-Decision-Windows/1` |
| 執行環境 | GitHub 代管 `windows-latest`、有畫面 Microsoft Edge Stable、`1440×900`、`zh-TW`、`Asia/Taipei`，僅用合成身分與 `127.0.0.1` |
| Workflow 安全 | 權限僅 `contents: read`、限同庫 PR、所有 actions 固定完整 40 碼 SHA、不使用 secrets |
| 機密處理 | `SYNTHETIC_PANTHEON_KEY_ID` 與 `SYNTHETIC_PANTHEON_SECRET` 於執行時自固定產品 checkout 讀取並經由 stdin 傳遞，不硬編碼、不寫入收據或日誌 |

## 範圍與階段

- **Stage A（已完成）**：`S05.1.reviewable`（`scope=s05-1-reviewable`）首次代管 Windows Edge 執行已完成。
- **Stage B（目前）**：涵蓋全部 11 項（`scope=full`），於單一合成環境內依序執行，並將 `S05.2.source_withdrawn` 排在最後。

## Run `51804431103`（`32fb3f48` 對 `5c92bb0d`）收據摘要

- `receipt_sha256`：`88134220b79937e28c3aef713566feb18cb0b60db3bcd7b34d4ebe2bc623cc93`（29 張 PNG 驗證通過）
- 結果：`total=11`、`passed=9`、`failed=1`、`not_run=1`
  - **Passed（9 項）**：`S05.1.reviewable`、`S05.1.no_todo`、`S05.1.load_failed`、`S05.1.event_updated`、`S05.intake_quarantine_recovery`、`S05.quarantine_rbac`、`S05.1.source_conflict`、`S05.2.source_not_found`、`S05.2.conflict_resolved`
  - **Failed（1 項，產品缺陷）**：`S05.2.awaiting_source`（`POST 422 DECISION_SCHEMA_INVALID`，`sent_due_at=2026-12-26T23:29:00+08:00`）。第一個失敗斷言：`request_evidence UI submit rejected (If-Match="2" -> 422/DECISION_SCHEMA_INVALID (請核對必填欄位與格式。due_at); ...)`。本卡不放寬斷言，並在 `http_responses` 與 `receipt.json` 保存 `POST 422`。
  - **Not run（1 項，工具缺件，已於第一段補齊合成觸發）**：`S05.2.source_withdrawn`（run `51804431103` 時尚未於 `_serve` 注入 `withdrawn` `SourceCondition`）。

## 固定受測版 `5c92bb0d` 已觀察到的產品缺陷與合成來源撤銷機制

- **`S05.2.awaiting_source`（產品缺陷，待 `UX5-DECISION` 修正合併）**：前端 `apps/admin/src/features/decision/DecisionDetails.tsx` 的 `dueTime` 以 `+08:00` 送出 `due_at`，但 `apps/api/src/modules/decision/http.py` 依 `api/openapi.yaml` `DecisionInboxAction.due_at`（僅接受 UTC `Z` 格式）驗證並回傳 HTTP `422 DECISION_SCHEMA_INVALID`（`請核對必填欄位與格式。due_at`）。依 Claude2 裁定（2026-12-25T14:59:03Z），由 Claude 於 `UX5-DECISION` 修正產品；本卡不改產品、不放寬斷言。
- **`S05.2.source_withdrawn`（合成來源觸發，排最後執行）**：僅在工具自己的 `run_decision.py _serve` 程序內透過臨時控制檔對 `SyntheticSourceAuthority.conditions` 寫入單筆 `SourceCondition(state="withdrawn", version=2, source_time<=now)`；不改案件、資料庫、權限或受測版檔案，亦不替產品新增 HTTP 路由。結案由正式畫面操作「接手並檢視研究」（`take` → HTTP `409 DECISION_SOURCE_WITHDRAWN`）觸發，收據以 `synthetic_source_trigger.mechanism = "tool_serve_source_condition"` 明示為合成來源觸發，並由驗證器拒絕以人工「不採用並結案」（`declined`）代替。
- **階段管制**：
  - **第一段（目前）**：產品修正尚未合併至 `origin/dev`，代管 Edge 對 `5c92bb0d` 失敗屬預期；不重跑代管 Edge、不交審、不改斷言變綠。
  - **第二段**：待 `UX5-DECISION` 修正合併後，以一般 merge 同步最新 `origin/dev`，將受測版換成該修正的完整合併 SHA（與工具版本分開記錄，保留 `5c92bb0d` 失敗收據供 Claude2 核對），於同一輪重跑全部 11 項且不拼接舊收據；同版 CI 與代管 Edge 皆通過後再交 Claude2 獨審。

## 後續另案（本卡不修改）

- `apps/api/src/modules/decision/service.py` 的 `list_cases` 目前只回最新 50 筆隔離列且不分是否解除，未解除列可能被擠出畫面。本卡只收證、不修改產品，交付後由 Supervisor 以 `after_delivery` 續派。

## 本機離線檢查

```bash
node --check tools/ux5-decision-windows/decision.mjs
node --test tools/ux5-decision-windows/test_decision.mjs
python3 -B -c "import py_compile; py_compile.compile('tools/ux5-decision-windows/run_decision.py', doraise=True)"
python3 -B -c "import yaml; yaml.safe_load(open('.github/workflows/ux5-decision-windows.yml', encoding='utf-8'))"
git diff --check
python3 -B scripts/check_public_repository.py
```
