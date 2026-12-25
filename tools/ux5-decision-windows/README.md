# UX5 Decision 代管 Windows Edge 逐項收證（S05.1 與 S05.2）

任務 `UX5-DECISION-DEV-12`，成果接回原卡 `UX5-DECISION`。**完成本卡不代表原卡 `UX5-DECISION` 驗收通過**；合併後由 `UX5-DECISION` 負責人 Claude 核對收據是否對應目前固定受測版本 `5af322fbb05a061fa95d67bbf01f0302f9c6b218`，再決定可登錄的驗收項目。

## 版本與改版依據

| 項目 | 值 |
| --- | --- |
| 固定受測產品版本 (`PRODUCT_SHA`) | `5af322fbb05a061fa95d67bbf01f0302f9c6b218`（PR #587 合併版，已在 `origin/dev`） |
| 工具版本 (`TOOL_SHA`) | 本卡 PR #584 head（與產品版本分開 checkout、分別核對完整 40 碼 SHA 並寫入收據） |
| 收據格式 | `UX5-Decision-Windows/1` |
| 執行環境 | GitHub 代管 `windows-latest`、有畫面 Microsoft Edge Stable、`1440×900`、`zh-TW`、`Asia/Taipei`，僅用合成身分與 `127.0.0.1` |
| Workflow 安全 | 權限僅 `contents: read`、限同庫 PR、所有 actions 固定完整 40 碼 SHA、不使用 secrets |
| 機密處理 | `SYNTHETIC_PANTHEON_KEY_ID` 與 `SYNTHETIC_PANTHEON_SECRET` 於執行時自固定產品 checkout 讀取並經由 stdin 傳遞，不硬編碼、不寫入收據或日誌 |

- **改版依據（歷史 `5c92bb0d` → 目前 `5af322fb`）**：原驗收第一條記載 `5c92bb0dbfc2e2fd26f251af58ea3d458e212257`。依 Claude2 於 `UX5-DECISION` 的 reopen 裁定（request `648c511b03a44b3f97178a7198ffe9e1`），PR #587 修正期限格式（F3）並合併至 `origin/dev` 為 `5af322fbb05a061fa95d67bbf01f0302f9c6b218` 後，受測版本改固定為該合併版，且 11 項於同一輪、同一合成環境全部重跑，不拼接第一段收據。執行前仍逐一核對產品與工具完整 40 碼 SHA 並分開記錄；舊版 SHA（`5c92bb0dbfc2e2fd26f251af58ea3d458e212257`）在 JS 與 Python 驗證器中皆會被拒絕。

## 範圍與驗證重點

- **第二段（目前）**：於單一合成環境內依序重跑全部 11 項（`scope=full`），`S05.2.source_withdrawn` 維持排在最後。
- **`S05.2.awaiting_source`（加強核對，不放寬斷言）**：
  - 由正式畫面送出「要求來源補齊」並取得 HTTP `200`（`If-Match="2"` → `ETag="3"`、`state="needs_evidence"`）。
  - 核對實際請求 body 的 `due_at` 必須為 `Z` 結尾 UTC 格式（不含 `+08:00`），且時間點與畫面輸入的台北時間相符。
  - 核對伺服器回傳的 `due_at` 時間點相符，且畫面 `退回補正` 面板與 `補充要求（1 次）` 區段皆顯示正確的 `Asia/Taipei` 時間文字。
  - 離線驗證器（JS／Python）同步拒絕缺少 `POST /actions 200` 或未留存 UTC `Z` `due_at` API 斷言的 `passed` 紀錄。
- **`S05.2.source_withdrawn`（合成來源觸發，排最後執行）**：僅在工具自己的 `run_decision.py _serve` 程序內透過臨時控制檔對 `SyntheticSourceAuthority.conditions` 寫入單筆 `SourceCondition(state="withdrawn", version=2, source_time<=now)`；不改案件、資料庫、權限或受測版檔案，亦不替產品新增 HTTP 路由。結案由正式畫面操作「接手並檢視研究」（`take` → HTTP `409 DECISION_SOURCE_WITHDRAWN`）觸發，收據以 `synthetic_source_trigger.mechanism = "tool_serve_source_condition"` 明示為合成來源觸發，並由驗證器拒絕以人工「不採用並結案」（`declined`）代替。

## 歷史對照（修正前，不作為新版通過證據）

以下紀錄對應 PR #587 合併前的舊受測版 `5c92bb0dbfc2e2fd26f251af58ea3d458e212257`，僅作修正前對照保留，**不得作為 `5af322fb` 的通過證據，亦不得與第二段結果拼接**。

### 歷史 Run `51828649142` attempt `1`（第一段基線：工具 `a552bbbe` 對舊產品 `5c92bb0d`）

- `receipt_sha256`：`a348f7a587cce07fd54f3afe80691d84636da0b111c30d5d72ea670df2b17c0b`（33/33 PNG 驗證通過）
- 結果：`total=11`、`passed=10`、`failed=1`、`not_run=0`
  - **Passed（10 項）**：`S05.1.reviewable`、`S05.1.no_todo`、`S05.1.load_failed`、`S05.1.event_updated`、`S05.intake_quarantine_recovery`、`S05.quarantine_rbac`、`S05.1.source_conflict`、`S05.2.source_not_found`、`S05.2.conflict_resolved`、`S05.2.source_withdrawn`
  - **Failed（1 項，舊版產品缺陷 F3）**：`S05.2.awaiting_source`（`POST 422 DECISION_SCHEMA_INVALID`，`sent_due_at=2026-12-27T02:54:00+08:00`）。

### 歷史 Run `51804431103`（早期紀錄：工具 `32fb3f48` 對舊產品 `5c92bb0d`）

- `receipt_sha256`：`88134220b79937e28c3aef713566feb18cb0b60db3bcd7b34d4ebe2bc623cc93`（29 張 PNG 驗證通過）
- 結果：`total=11`、`passed=9`、`failed=1`（`S05.2.awaiting_source` POST 422）、`not_run=1`（當時 `_serve` 尚未補齊 `S05.2.source_withdrawn` 合成觸發）。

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
