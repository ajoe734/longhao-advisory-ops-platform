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

## 固定受測版 `5c92bb0d` 已觀察到的產品缺口與未跑項目（本卡不修改產品、不放寬斷言）

- **`S05.2.awaiting_source`（`failed`、`defect_classification: "product"`）**：前端 `apps/admin/src/features/decision/DecisionDetails.tsx` 的 `dueTime` 以 `+08:00` 送出 `due_at`，但 `apps/api/src/modules/decision/http.py` 依 `api/openapi.yaml` `DecisionInboxAction.due_at`（`*id013`，僅接受 UTC `Z` 格式）驗證並回傳 HTTP `422 DECISION_SCHEMA_INVALID`（`請核對必填欄位與格式。due_at`）。依驗收規定保留 `failed`、工作回傳失敗，但仍完成收據驗證並上傳全部原件，交 `UX5-DECISION` 承接。
- **`S05.2.source_withdrawn`（`not_run`）**：固定受測版 `5c92bb0d` 無正式 HTTP/webhook 入口可寫入來源撤銷通知或撤銷預置會員綁定，正式畫面僅提供人工「不採用並結案」（`declined`），與來源撤銷終態不同，不得混充通過。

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
